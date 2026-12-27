#!/usr/bin/env python3
"""Часовой присмотр за VPS: строки «OK|FAIL <проверка>» от update.sh health -> Issue в ExileForge.

Есть провал - один открытый Issue «[VPS] Сервер требует внимания» со списком проверок (без адресов, чисел и журнала: подробности
только в зашифрованном журнале прогона); тело меняется, лишь когда сменился набор провалов, чтобы не слать письма каждый час.
Всё в порядке - открытый Issue закрывается. Сам скрипт на сервере ничего не чинит (rules-md/server/vps-maintenance.md сервера).

    python3 ci/vps_health.py <вывод health> <код ssh>

Окружение: EXILEFORGE_TOKEN (Issues ExileForge), RUN_URL. Значения не печатаются.
"""
import os
import re
import sys

import net

REPO = "Sperance/ExileForge"
API = "https://api.github.com"
TITLE = "[VPS] Сервер требует внимания"
NAMES = {
    "game": "контейнер игры не здоров",
    "https": "игра не отвечает снаружи",
    "disk": "мало места на диске",
    "memory": "мало свободной памяти",
    "mongo": "база не отвечает",
    "backup": "нет свежей суточной копии базы",
    "cert": "сертификат скоро истекает или не читается",
    "updates": "автообновления безопасности не запускались",
    "ssh": "нет связи с VPS по SSH",
    "route": "адрес боя отдаёт тестовый стенд",
    "google": "стенд не отдаёт Google-клиента (вход через Google выключен)",
}


def failures(path, code):
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            lines = file.read().splitlines()
    except OSError:
        lines = []
    seen = {m.group(2): m.group(1) for m in (re.match(r"^(OK|FAIL)\s+([a-z]+)", line) for line in lines) if m}
    if code != 0 or not seen:
        return ["ssh"]
    return sorted(name for name, state in seen.items() if state == "FAIL")


def daily_stamp(output):
    match = re.search(r"^OK\s+backup \d+h daily=(\d{10})$", output, re.MULTILINE)
    return int(match[1]) if match else 0


def reconcile(issue, failed, daily=0, incident=0):
    """The marker records when CI saw the second failure. Server metrics stay in the sealed log."""
    prior = (issue or {}).get("body") or ""
    mark = re.search(r"<!-- vps-daily (\d{10}) -->", prior)
    cutoff = int(mark[1]) if mark else 0
    if incident:
        previous = re.search(r"<!-- vps-health ([a-z,]+) -->", prior)
        if previous:
            failed = [*failed, *previous[1].split(",")]
        cutoff = max(cutoff, incident)
    elif daily > cutoff:
        cutoff = 0
    checks = sorted(set(failed) | ({"backup"} if cutoff else set()))
    return checks, cutoff


def report(failed, daily=0, incident=0):
    timeout = 12 if incident else 60
    token = os.environ["EXILEFORGE_TOKEN"].strip()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    response = net.send(None, "GET", f"{API}/repos/{REPO}/issues", params={"state": "open", "labels": "vps", "per_page": 50}, headers=headers, timeout=timeout)
    response.raise_for_status()
    issue = next((i for i in response.json() if i["title"] == TITLE and "pull_request" not in i), None)
    failed, cutoff = reconcile(issue, failed, daily, incident)
    if not failed:
        if issue:
            net.send(None, "PATCH", f"{API}/repos/{REPO}/issues/{issue['number']}", json={"state": "closed", "state_reason": "completed"},
                           headers=headers, timeout=timeout).raise_for_status()
            print("vps health: all checks pass, issue closed")
        else:
            print("vps health: all checks pass")
        return
    mark = "<!-- vps-health " + ",".join(failed) + " -->"
    if cutoff:
        mark += f"\n<!-- vps-daily {cutoff} -->"
    items = "\n".join(f"- {NAMES.get(name, name)}" for name in failed)
    body = (f"Проверка VPS обнаружила проблему\n\n{items}\n\nСам присмотр ничего не чинит. Подробности - в зашифрованном журнале "
            f"прогона: {os.environ.get('RUN_URL', '')}\n\nIssue закроется сам, когда все проверки пройдут.\n\n{mark}")
    if issue is None:
        net.send(None, "POST", f"{API}/repos/{REPO}/issues", json={"title": TITLE, "body": body, "labels": ["bug", "vps"]},
                      headers=headers, timeout=timeout).raise_for_status()
        print(f"::warning::vps health: {len(failed)} failing check(s), issue opened")
    elif mark not in (issue.get("body") or "") or (not cutoff and "<!-- vps-daily " in (issue.get("body") or "")):
        net.send(None, "PATCH", f"{API}/repos/{REPO}/issues/{issue['number']}", json={"body": body}, headers=headers, timeout=timeout).raise_for_status()
        print(f"::warning::vps health: {len(failed)} failing check(s), issue updated")
    else:
        print(f"::warning::vps health: {len(failed)} failing check(s), issue already open")


def main():
    path, code = sys.argv[1], int(sys.argv[2])
    failed = failures(path, code)
    daily = 0
    if code == 0 and "ssh" not in failed:
        with open(path, encoding="utf-8", errors="replace") as file:
            daily = daily_stamp(file.read())
    report(failed, daily)


if __name__ == "__main__":
    main()
