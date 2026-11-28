#!/usr/bin/env python3
"""Сторож кэша Gradle: каждая job, которая резолвит classpath сборки, должна быть писателем кэша.

    python3 -I ci/guard-cache-writers.py [--workflows .github/workflows]

Правило: в .github/workflows/*.yml любая job, в шагах которой зовётся gradlew, берёт кэш Gradle писателем
(cache-writer: 'true' у шага ./.github/actions/source, у матрицы - writer: 'true' у каждого её состава).
Джоба, которая только читает кэш, не может восстановить свою запись зависимостей после вытеснения (лимит GitHub -
10 ГБ на репозиторий) и остаётся холодной навсегда: маркеры плагинов (ktor, ktlint) лежат только на портале
Gradle, а портал под нагрузкой отвечает 404 - сборка падает с «Plugin [id: 'io.ktor.plugin', version: '3.6.1']
was not found in any of the following sources».

Красное: job с gradlew без писателя. Для проверки репозиториев: job guards в check-wip.yml (шаг «CI scripts
guards»); без файлов workflows - пропуск.
"""
import argparse
import os
import sys

import yaml

SOURCE_ACTION = "./.github/actions/source"
GRADLE_MARK = "gradlew"


def jobs_of(path):
    with open(path, encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    if not isinstance(document, dict):
        return {}
    jobs = document.get("jobs")
    return jobs if isinstance(jobs, dict) else {}


def runs_gradle(job):
    for step in job.get("steps") or []:
        if not isinstance(step, dict):
            continue
        script = step.get("run")
        if isinstance(script, str) and GRADLE_MARK in script:
            return True
    return False


def source_step(job):
    for step in job.get("steps") or []:
        if isinstance(step, dict) and str(step.get("uses", "")).startswith(SOURCE_ACTION):
            return step
    return None


def is_true(value):
    return value is True or str(value).strip().lower() == "true"


def writer_state(job):
    step = source_step(job)
    if step is None:
        return "bad", "the job takes no source action: it has no Gradle home at all"
    options = step.get("with") or {}
    if str(options.get("gradle", "true")).strip().lower() == "false":
        return "skip", ""
    if "cache-writer" not in options:
        return "bad", "no cache-writer: the job reads the cache only and stays cold after an eviction"
    value = options["cache-writer"]
    if is_true(value):
        return "ok", ""
    if "matrix." in str(value):
        include = (job.get("strategy") or {}).get("matrix", {}).get("include") or []
        writers = [entry.get("writer") for entry in include if isinstance(entry, dict)]
        if writers and all(is_true(writer) for writer in writers):
            return "ok", ""
        return "bad", f"the matrix writer {value} is not 'true' in every entry: {writers}"
    return "bad", f"cache-writer is {value}, not 'true'"


def problems_of(root, workflows):
    errors = []
    directory = os.path.join(root, workflows)
    if not os.path.isdir(directory):
        return errors
    for name in sorted(os.listdir(directory)):
        if not name.endswith((".yml", ".yaml")):
            continue
        path = os.path.join(directory, name)
        try:
            jobs = jobs_of(path)
        except Exception as error:
            errors.append(f"{path}: cannot read the workflow: {error}")
            continue
        for job_name, job in jobs.items():
            if not isinstance(job, dict) or not runs_gradle(job):
                continue
            state, text = writer_state(job)
            if state == "bad":
                errors.append(f"{path}: job {job_name}: {text}")
    return errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workflows", default=".github/workflows")
    parser.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = parser.parse_args()
    errors = problems_of(args.root, args.workflows)
    for error in errors:
        print(f"::error::{error}")
    if errors:
        print(f"cache writers guard: RED, {len(errors)} problem(s)")
        return 1
    print("cache writers guard: green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
