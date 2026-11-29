#!/usr/bin/env python3
"""Контракт текста статуса «check-wip»: текст пишет job record (ci/status-description.sh), его читает хук pre-push приватных
репозиториев (.githooks/pre-push). Сторож сверяет обе стороны: workflow берёт текст из общего источника, текст CI подходит под шаблон хука, равен строке, которую хук
ждёт от второго репозитория, и не подходит под шаблон успеха при неудаче (красный прогон не должен проходить ворота пуша).
Расхождение - код 1: после правки любой из сторон контракт проверяется, а не разъезжается.

    python3 -I ci/guard-status-contract.py --hook <путь к .githooks/pre-push>
"""
import argparse
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DESCRIPTION = re.compile(r"\[\[\s*\$description\s*=~\s*(.+?)\s*\]\]")
PEER = re.compile(r"\[\[\s*\$peer\s*==\s*(.+?)\s*\]\]")
QUOTED = re.compile(r'"([^"]*)"')
CLIENT_SHA = "1" * 40
SERVER_SHA = "2" * 40
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "check-wip.yml")
errors = []


def fail(message):
    errors.append(message)


def workflow_uses_the_source():
    """Статус пишет job record: строки с ci/check-wip-status.sh обязаны брать текст из ci/status-description.sh."""
    try:
        text = open(WORKFLOW, encoding="utf-8").read()
    except OSError as error:
        fail(f"the workflow is not readable: {error}")
        return
    lines = [line for line in text.splitlines() if "check-wip-status.sh" in line and not line.strip().startswith("#")]
    if not lines:
        fail("the workflow writes no status")
        return
    for line in lines:
        if "status-description.sh" not in line:
            fail(f"the workflow writes the description on its own: {line.strip()}")


def description(state, counterpart, sha):
    """Текст описания ровно тот, что пишет CI (ci/status-description.sh)."""
    script = os.path.join(ROOT, "ci", "status-description.sh")
    done = subprocess.run(["bash", script, state, counterpart, sha], capture_output=True, text=True, cwd=ROOT)
    if done.returncode != 0:
        fail(f"ci/status-description.sh {state} {counterpart} {sha[:12]} failed: {done.stderr.strip()}")
        return ""
    return done.stdout.strip()


def matches(pattern, counterpart, text):
    """Совпадает ли текст с шаблоном хука (шаблон - регулярное выражение bash, в нём переменная $counterpart)."""
    pattern = pattern.replace("$counterpart", counterpart)
    unresolved = re.search(r"(?<!\\)\$[A-Za-z_]", pattern)
    if unresolved:
        fail(f"the hook template has an unresolved variable: {pattern}")
        return False
    done = subprocess.run(["bash", "-c", "[[ $1 =~ $2 ]]", "_", text, pattern], capture_output=True, text=True)
    return done.returncode == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hook", required=True, help="путь к .githooks/pre-push приватного репозитория")
    args = parser.parse_args()

    hook = open(args.hook, encoding="utf-8").read()
    workflow_uses_the_source()
    found = DESCRIPTION.search(hook)
    if not found:
        print("::error::the hook reads no status description template")
        return 1
    pattern = found.group(1)
    peer = PEER.search(hook)
    if not peer:
        print("::error::the hook reads no peer status template")
        return 1
    quoted = QUOTED.search(peer.group(1))
    if not quoted:
        print("::error::the hook peer template has no quoted text")
        return 1
    peer_template = quoted.group(1)

    on_client = description("success", "server", SERVER_SHA)
    on_server = description("success", "client", CLIENT_SHA)
    if not on_client or not on_server:
        for message in errors:
            print(f"::error::{message}")
        return 1

    if not matches(pattern, "server", on_client):
        fail(f"the description on the client does not fit the hook template: {on_client}")
    if not matches(pattern, "client", on_server):
        fail(f"the description on the server does not fit the hook template: {on_server}")
    if peer_template.replace("$kind", "client").replace("$sha", CLIENT_SHA) != on_server:
        fail(f"the hook expects another text on the server: {peer_template}")
    if peer_template.replace("$kind", "server").replace("$sha", SERVER_SHA) != on_client:
        fail(f"the hook expects another text on the client: {peer_template}")
    if matches(pattern, "server", description("failure", "server", SERVER_SHA)):
        fail("the description of a failed run fits the template of a successful one")
    if matches(pattern, "client", description("failure", "client", CLIENT_SHA)):
        fail("the description of a failed run fits the template of a successful one")

    for message in errors:
        print(f"::error::the check-wip status contract differs: {message}")
    if errors:
        return 1
    print("the check-wip status contract agrees: the description of the CI fits the template of the hook")
    return 0


if __name__ == "__main__":
    sys.exit(main())
