#!/usr/bin/env python3
"""Отчёты CI серверу о каналах выкладки клиента (ChannelStatusReport, POST admin/release/channels) и доводка выкладки Play до 100%.

    python3 ci/store-status.py all                  - раз в 6 часов и после выкладки выпуска (maintenance.yml, задача store-status): DIRECT по последнему релизу exile-ci, PLAY и RUSTORE
                                                      по состоянию магазинов; канал без ключей пропускается, как будто его нет;
    python3 ci/store-status.py direct <update.json> - сразу после публикации релиза (client.yml): прямой канал, долей 1.0; сервер ещё
                                                      может не знать маршрута (его выкатывает следующий деплой) - тогда лишь
                                                      предупреждение, отчёт повторит почасовой запуск.

Окружение: SERVER_URL и RELEASE_STATUS_TOKEN (нет любого - отчётов нет, прогон зелёный), PLAY_SERVICE_ACCOUNT_JSON, RUSTORE_KEY_ID,
RUSTORE_PRIVATE_KEY, EXILEFORGE_TOKEN, REPORTS_API_URL и REPORTS_WORK_TOKEN (очередь отчётов сервера - источник падений), GITHUB_TOKEN, GITHUB_REPOSITORY, APP_ID. Вывод перехватывает ci/quiet.sh.
Выкладка Play: сборка на 20% не меньше суток, открытых боевых падений `crash`+`auto` с её выхода не больше CRASH_LIMIT - выкладка идёт на 100%;
очередь не прочиталась - доводка не идёт (падения не считаются «нет падений»), и это не notice в зелёном job: предупреждение в журнале и строка в сводке прогона.
Отчёт PLAY - по худшей из дорожек production и PLAY_TRACK (меньшая доля, при равной - старшая сборка); в отчёте у сборки форма контента
(`contentSchema`) и обязательность (`mandatory`) из update.json релиза.
"""
import os
import sys
import time

from report_queue import open_reports
from store_common import Catalog, build_entry, load_update, post_report, say, server_ready

PROMOTE_AFTER_MS = 24 * 3600 * 1000
CRASH_LIMIT = 3


def entry_build(update, availability, published_at=None):
    return build_entry(update["versionCode"], update["versionName"], update["apiRevision"], availability,
                       update.get("publishedAt", 0) if published_at is None else published_at, update.get("rules", 0),
                       update.get("contentSchema"), update.get("mandatory"))


def report_direct(update, attempts=1):
    post_report("DIRECT", True, entry_build(update, 1.0), attempts=attempts)
    say(f"DIRECT: {update['versionName']} reported at 100%")


def crash_count(since_ms):
    """Открытые боевые падения из очереди отчётов сервера - тот же источник, что и номера отчётов в трейлерах коммитов
    (GitHub Issues - только история). Возвращает (число, "") или (None, причина): состояние, которое не прочиталось,
    не превращается ни в «падений нет», ни в «все открыты» - выкладку тогда не доводим."""
    base = os.environ.get("REPORTS_API_URL", "").strip()
    token = os.environ.get("REPORTS_WORK_TOKEN", "").strip()
    if not base or not token:
        return None, "REPORTS_API_URL or REPORTS_WORK_TOKEN is missing"
    try:
        reports = open_reports(base, token, labels="crash,auto", withoutLabels="test,stand:test", since=since_ms)
        return sum(1 for report in reports if report["openedAt"] >= since_ms), ""
    except (OSError, ValueError, KeyError, TypeError) as error:
        return None, f"the report queue cannot be read ({type(error).__name__})"


def say_summary(line):
    """Строка в сводку прогона (публична, как журнал): зелёный job не должен прятать непрочитанную очередь."""
    path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not path:
        return
    with open(path, "a", encoding="utf-8") as file:
        file.write(f"- {line}\n")


def settle_rollout(play, track, release, update, availability):
    """Выкладка production на долях: через сутки и без лишних падений - доводка до 100%. Возвращает долю после неё."""
    if release.get("status") != "inProgress" or availability >= 1.0:
        return availability
    age = int(time.time() * 1000) - update["publishedAt"]
    if age < PROMOTE_AFTER_MS:
        say(f"PLAY: {update['versionName']} at {availability:.0%}, {age // 3600000} h since the release, waiting for 24 h")
        return availability
    crashes, reason = crash_count(update["publishedAt"])
    if crashes is None:
        say(f"::warning::PLAY: promotion held: {reason}, crashes cannot be checked")
        say_summary(f"PLAY: the promotion to 100% is held ({track}): {reason}, the crashes cannot be checked")
    elif crashes > CRASH_LIMIT:
        say(f"::warning::PLAY: promotion to 100% halted: {crashes} open crash reports since the release (limit {CRASH_LIMIT})")
    else:
        play.promote(release, track)
        say(f"PLAY: {update['versionName']} promoted to 100% ({crashes} open crash reports)")
        return 1.0
    return availability


def report_play(catalog):
    """Канал PLAY отчитывается худшей из дорожек аудитории (AUDIENCE: production и PLAY_TRACK): меньшая доля, при равной - более старая
    сборка. Так игрок production, которому новая сборка тестовой дорожки не досталась, не остаётся за окном ревизий. Нет релиза на
    production - отчёт по PLAY_TRACK."""
    from play import AUDIENCE, Play

    play = Play(os.environ["PLAY_SERVICE_ACCOUNT_JSON"], os.environ["APP_ID"])
    candidates = []
    for track in AUDIENCE:
        release = play.newest(track)
        if release is None:
            continue
        code = max(int(c) for c in release["versionCodes"])
        update = catalog.by_code(code)
        if update is None:
            post_report("PLAY", True)
            say(f"::warning::PLAY: version code {code} on {track} has no exile-ci release, only the channel state is reported")
            return
        status = release.get("status", "")
        availability = 1.0 if status == "completed" else float(release.get("userFraction", 0.0)) if status == "inProgress" else 0.0
        candidates.append((settle_rollout(play, track, release, update, availability), code, update, track))
    if not candidates:
        post_report("PLAY", True)
        say(f"PLAY: no release on the {' or '.join(AUDIENCE)} track yet")
        return
    availability, _, update, track = min(candidates, key=lambda candidate: candidate[:2])
    post_report("PLAY", True, entry_build(update, availability))
    say(f"PLAY: {update['versionName']} on {track} reported at {availability:.0%}")


def report_rustore(catalog):
    from rustore import RuStore

    store = RuStore(os.environ["RUSTORE_KEY_ID"].strip(), os.environ["RUSTORE_PRIVATE_KEY"], os.environ["APP_ID"])
    version = store.newest()
    if version is None:
        post_report("RUSTORE", True)
        say("RUSTORE: no versions yet")
        return
    update = catalog.by_code(version["versionCode"])
    if update is None:
        post_report("RUSTORE", True)
        say(f"::warning::RUSTORE: version code {version['versionCode']} has no exile-ci release, only the channel state is reported")
        return
    availability = store.availability(version)
    post_report("RUSTORE", True, entry_build(update, availability))
    latest = catalog.latest()
    if os.environ.get("EXILEFORGE_TOKEN", "").strip():
        from rustore_manual import retry
        retry(store, latest)
    # Сторож: последний выпущенный релиз должен быть в магазине. Нет - красная строка, повтор выкладки (retry) разберётся сам
    if latest is not None:
        codes = {str(v.get("versionCode")) for v in store.versions()}
        if str(latest["versionCode"]) not in codes:
            say(f"::error::RUSTORE: the release {latest['versionName']} is not in the store yet")
    say(f"RUSTORE: {update['versionName']} status {version.get('versionStatus')}, reported at {availability:.0%}")


def run_all():
    catalog = Catalog()
    problems = 0
    channels = [("DIRECT", True, lambda: report_direct(catalog.latest()) if catalog.latest() else post_report("DIRECT", True)),
                ("PLAY", bool(os.environ.get("PLAY_SERVICE_ACCOUNT_JSON", "").strip()), lambda: report_play(catalog)),
                ("RUSTORE", bool(os.environ.get("RUSTORE_KEY_ID", "").strip() and os.environ.get("RUSTORE_PRIVATE_KEY", "").strip()),
                 lambda: report_rustore(catalog))]
    for name, enabled, action in channels:
        if not enabled:
            say(f"{name}: no store keys, channel skipped")
            continue
        try:
            action()
        except Exception as error:  # один канал не мешает остальным; подробности - в зашифрованном журнале
            problems += 1
            say(f"::error::{name}: failed ({type(error).__name__})")
            import traceback
            traceback.print_exc()
    return problems


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if not server_ready():
        say("::notice::SERVER_URL or RELEASE_STATUS_TOKEN is not set: channel reports are off")
        return
    if mode == "direct":
        try:
            update = load_update(sys.argv[2])
            update["publishedAt"] = int(time.time() * 1000)
            report_direct(update, attempts=3)
        except RuntimeError as error:
            say(f"::warning::DIRECT report not delivered ({error}); the next store-status run repeats it")
    elif mode == "all":
        sys.exit(1 if run_all() else 0)
    else:
        sys.exit("usage: store-status.py all | direct <update.json>")


if __name__ == "__main__":
    main()
