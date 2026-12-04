#!/usr/bin/env python3
"""Сторож расписания: задача не должна зависеть от одного тика расписания.

    python3 -I ci/guard-schedule.py [каталог репозитория]

Проблема, которую он ловит: задача `store-status` (опрос магазинов и повтор выкладки) была привязана к
cron-строке в условии запуска. Планировщик GitHub сдвигает и пропускает тики расписания, и такая привязка
теряла задачу молча: версия, ждавшая модерации прошлой, так и не уходила в магазин (часы, а не минуты).
Поэтому условие задачи магазинов - любое событие расписания, без сверки cron-строки.

Сторож смотрит все задачи расписания workflow'а, а не одну:
- задача должна быть достижима: условие пускает её по расписанию, вручную или по пушу; задача без условия идёт на любом
  событии, её достижимость не проверяется;
- задача магазинов идёт на любом тике расписания (cron-строки в её условии нет);
- остальные задачи могут называть в условии только недельные cron-строки (день недели задан): ежедневная и
  часовая работа повторяема и идёт на любом тике, а недельная ждёт своего дня - за её пропуск платит неделя;
- каждая cron-строка расписания должна запускать хоть одну задачу: задача без привязки идёт на любом тике, задача с
  привязкой - на своём.

Красное: условие задачи фильтрует по ежедневной или часовой cron-строке, задача недостижима, либо в расписании
workflow'а есть cron, которому не отвечает ни одна задача.
"""
import os
import re
import sys

import yaml

WORKFLOW = os.path.join(".github", "workflows", "maintenance.yml")
STORE_JOB = "store-status"
TRIGGERS = ("github.event_name == 'schedule'", "github.event_name == 'workflow_dispatch'", "github.event_name == 'push'")
SCHEDULE_TIE = re.compile(r"github\.event\.schedule\s*==\s*'([^']+)'")


def crons(text):
    return re.findall(r"-\s*cron:\s*'([^']+)'", text) or re.findall(r"-\s*cron:\s*\"([^\"]+)\"", text)


def weekly(cron):
    """Недельная строка: день недели задан (пятое поле)."""
    fields = cron.split()
    return len(fields) == 5 and fields[4] != "*"


def starts_cron(cron, condition):
    """Запускает ли условие задачи этот тик: без привязки - на любом, с привязкой - на своей cron-строке."""
    ties = SCHEDULE_TIE.findall(condition)
    return not ties or cron in ties


def main():
    root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
    path = os.path.join(root, WORKFLOW)
    if not os.path.exists(path):
        print(f"::notice::{WORKFLOW} is not here: the schedule guard is skipped")
        return
    text = open(path, encoding="utf-8").read()
    document = yaml.safe_load(text)
    schedule = (document.get(True) or document.get("on") or {}).get("schedule") or []
    problems = []
    jobs = document.get("jobs") or {}
    known = {str((job.get("if") or "")) for job in jobs.values()}
    for name, body in jobs.items():
        condition = str((body or {}).get("if") or "")
        if condition and not any(trigger in condition for trigger in TRIGGERS):
            problems.append(f"the `{name}` job is not started by any trigger: {condition}")
        if "github.event_name == 'schedule'" not in condition:
            continue
        ties = SCHEDULE_TIE.findall(condition)
        if name == STORE_JOB:
            if ties:
                problems.append(f"the `{STORE_JOB}` job is tied to one cron string: {condition}")
        else:
            for cron in ties:
                if not weekly(cron):
                    problems.append(f"the `{name}` job depends on the tick `{cron}`: a daily or hourly task runs on every tick, "
                                    "only a weekly one may wait for its day")
    scheduled = [condition for condition in known if "github.event_name == 'schedule'" in condition]
    for entry in schedule:
        cron = entry.get("cron") if isinstance(entry, dict) else entry
        if not cron:
            continue
        if not any(starts_cron(cron, condition) for condition in scheduled):
            problems.append(f"the cron `{cron}` starts no task of this workflow")
    for problem in problems:
        print(f"::error::{problem}")
    if problems:
        sys.exit(1)
    print(f"schedule guard: green ({len(schedule)} cron(s), the store status runs on every tick, no daily task depends on a tick)")


if __name__ == "__main__":
    main()
