#!/usr/bin/env python3
"""Сторож шагов workflow: условие шага (`if`) не читает `steps.X` шага, который ещё не выполнялся.

    python3 -I ci/guard-step-self-ref.py [каталог репозитория]

Проблема, которую он ловит: шаг публикации тестовой сборки (`qa-release` в client.yml) скачивал
собранный в этом же прогоне APK условием `steps.qa-artifact.outcome == 'success'`, но `id: qa-artifact`
носил сам этот шаг. GitHub вычисляет `steps.<id>` только для уже выполненных шагов, поэтому своё
же условие всегда было ложным: артефакт не скачивался, публикация тестовой сборки и выкат теста
пропускались, а прогон оставался зелёным (шаг «No new test build in this run» печатал, что APK
не собран). Тест-стенд оставался на старой сборке, и выпуск клиента не проходил ворота «голова
клиента на живом тесте».

Красное: условие шага читает `steps.X...`, а шага с `id: X` в этой же задаче нет или он стоит
позже (шаг с `id` выполняется после шага, который читает его значение, - значение пустое).
"""
import os
import re
import sys

import yaml

REFERENCE = re.compile(r"steps\.([A-Za-z0-9_-]+)(?![A-Za-z0-9_-])")
WORKFLOWS = os.path.join(".github", "workflows")


def steps_of(job):
    steps = job.get("steps") or []
    return [step for step in steps if isinstance(step, dict)]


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
        document = yaml.safe_load(open(os.path.join(folder, name), encoding="utf-8"))
        for job_name, job in (document.get("jobs") or {}).items():
            if not isinstance(job, dict):
                continue
            steps = steps_of(job)
            checked += 1
            for index, step in enumerate(steps):
                condition = step.get("if")
                if not isinstance(condition, str):
                    continue
                for reference in REFERENCE.finditer(condition):
                    step_id = reference.group(1)
                    earlier = [
                        other.get("id")
                        for other in steps[:index]
                        if isinstance(other.get("id"), str)
                    ]
                    if step.get("id") == step_id:
                        problems.append(
                            f"{name}: job `{job_name}`, step `{step.get('name', step_id)}` "
                            f"reads `steps.{step_id}` of its own id: the value is empty, the step never runs"
                        )
                    elif step_id not in earlier:
                        problems.append(
                            f"{name}: job `{job_name}`, step `{step.get('name', step_id)}` "
                            f"reads `steps.{step_id}`, but no earlier step of this job has `id: {step_id}` "
                            f"(the value is empty and the workflow stays green)"
                        )
    for problem in problems:
        print(f"::error::{problem}")
    if problems:
        sys.exit(1)
    print(f"step order guard: green ({checked} job(s): every condition reads only the steps that already ran)")


if __name__ == "__main__":
    main()
