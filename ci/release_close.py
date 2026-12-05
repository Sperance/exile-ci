#!/usr/bin/env python3
"""Отбор отчётов, которые выпуск закрывает: состояние карточки очереди для release-close (ci/issues-lib.sh).

    python3 -I ci/release_close.py state <test> <number> <label>   - карточка (JSON) на stdin, ответ - строка состояния

Состояния (строка ответа):
  `done`                        - отчёт уже закрыт этой меткой;
  `kept`                        - отчёт закрыт, но с другой меткой;
  `waiting`                     - работа или ответ автора ещё ждут;
  `no-build`                    - боевая карточка «исправлено на тесте» без сборки в метке: закрыть нельзя;
  `<ревизия> <сборка> <источник>` - карточка готова к закрытию. Источник `ready` - сборка карточки (её сверяет выпуск с QA-сборкой),
  `qa` - сборка из метки `fixed-in-qa:<сборка>` (её сверяет сервер с меткой карточки: назвать сборку обязательно).
Метки боевой карточки, исправленной на тесте: `fixed-on-test` и сборка в метке `fixed-in-qa:<сборка>`. Сервер читает сборку
только вместе с `fixed-on-test` (ReportLabels.fixedOnTestBuild), так что и CI ждёт обе метки.
"""
import json
import sys

FIXED_ON_TEST = "fixed-on-test"
FIXED_IN_QA = "fixed-in-qa:"


def qa_build(labels):
    """Сборка QA из метки `fixed-in-qa:<сборка>`: как её читает сервер (ReportLabels.fixedOnTestBuild)."""
    builds = []
    for label in labels:
        if not label.startswith(FIXED_IN_QA):
            continue
        try:
            value = int(label[len(FIXED_IN_QA):])
        except ValueError:
            continue
        if value > 0:
            builds.append(value)
    return max(builds) if builds else 0


def fixed_on_test(labels):
    """Метка правки, проверенной на тесте: `fixed-on-test` - как её читает сервер (ReportLabels.fixedOnTestBuild).

    Сборку сервер читает только вместе с этой меткой, поэтому карточка с одной меткой `fixed-in-qa:<сборка>` ждёт."""
    return FIXED_ON_TEST in labels


def state(detail, test, number, label):
    """Состояние карточки: (состояние, данные) - состояние `close` несёт (ревизия, сборка, источник сборки)."""
    summary = detail["summary"]
    if summary.get("test", False) != test or summary["number"] != number:
        return ("mismatch", None)
    open_state = summary.get("state", "open")
    labels = set(summary.get("labels", []))
    if open_state == "closed" and summary.get("stateReason") == "completed" and label in labels:
        return ("done", None)
    if open_state == "closed":
        return ("kept", None)
    if open_state != "open":
        return ("mismatch", None)
    if labels & {"disputed", "in-progress"} or summary.get("workId") or detail.get("authorReplyAfterVerificationAt", 0) > 0:
        return ("waiting", None)
    if not test and fixed_on_test(labels):
        build = qa_build(labels)
        if build <= 0:
            return ("no-build", None)
        return ("close", (int(summary["revision"]), build, "qa"))
    if "ready" not in labels and "verified" not in labels:
        return ("waiting", None)
    return ("close", (int(summary["revision"]), int(summary.get("readyBuild", 0)), "ready"))


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "state"
    if command != "state":
        sys.exit("usage: release_close.py state <test> <number> <label>")
    test = sys.argv[2] == "true"
    number = int(sys.argv[3])
    label = sys.argv[4]
    detail = json.load(sys.stdin)["data"]
    result, data = state(detail, test, number, label)
    if result == "mismatch":
        sys.exit(1)
    if result == "close":
        print(*data)
        return
    print(result)


if __name__ == "__main__":
    main()
