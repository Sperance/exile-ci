#!/usr/bin/env python3
"""Сторож шагов workflow: значение `steps.X.outputs.Y` берётся только из шага с `id: X` своей же задачи.

    python3 -I ci/guard-step-outputs.py [каталог репозитория]

Проблема, которую он ловит: задача боевого выката (`deploy` в server.yml) отдавала серверу ключ релея отчётов
`REPORTS_RELAY_TOKEN: ${{ steps.relay.outputs.relay }}`, а шага с `id: relay` в этой задаче не было - значение пустое,
сервер оставался без ключа, релей отчётов на бое отвечал `RQ_001`, и отчёт, поданный с тест-стенда, до боевой очереди
не доходил (в игре - «отчёт не принят»). Пустое значение `steps.X.outputs.Y` GitHub не считает ошибкой: workflow зелёный.

Красное: в задаче есть ссылка `steps.X.outputs.Y`, а шага с `id: X` в этой же задаче нет.
"""
import os
import re
import sys

import yaml

REFERENCE = re.compile(r"steps\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_-]+)")
WORKFLOWS = os.path.join(".github", "workflows")


def main():
    root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
    folder = os.path.join(root, WORKFLOWS)
    if not os.path.isdir(folder):
        print(f"::notice::{WORKFLOWS} is not here: the step guard is skipped")
        return
    problems = []
    checked = 0
    for name in sorted(os.listdir(folder)):
        if not name.endswith((".yml", ".yaml")):
            continue
        path = os.path.join(folder, name)
        text = open(path, encoding="utf-8").read()
        document = yaml.safe_load(text)
        for job_name, job in (document.get("jobs") or {}).items():
            if not isinstance(job, dict):
                continue
            steps = job.get("steps") or []
            ids = {str(step.get("id")) for step in steps if isinstance(step, dict) and step.get("id")}
            checked += 1
            for reference in REFERENCE.finditer(yaml.dump(job, allow_unicode=True)):
                step_id, output = reference.group(1), reference.group(2)
                if step_id not in ids:
                    problems.append(
                        f"{name}: job `{job_name}` reads `steps.{step_id}.outputs.{output}`, "
                        f"but it has no step with `id: {step_id}` (the value is empty and the workflow stays green)"
                    )
    for problem in problems:
        print(f"::error::{problem}")
    if problems:
        sys.exit(1)
    print(f"step guard: green ({checked} job(s): every steps.*.outputs.* comes from a step of its own job)")


if __name__ == "__main__":
    main()
