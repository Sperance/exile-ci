#!/usr/bin/env python3
"""Read-only status of an exact ExileForge Check wip candidate."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time

import net


HERE = Path(__file__).resolve().parent
CI = "Sperance/exile-ci"
CLIENT = "Sperance/ExileForge"
SERVER = "Sperance/ktor-bestgame"
QUEUE_URL = "https://api.exileforge.ru"
TEST_URL = QUEUE_URL + ":8443"


class Unverified(ValueError):
    pass


def sha(value):
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise argparse.ArgumentTypeError("expected a full commit SHA")
    return value


def numbers(value):
    if value == "-":
        return set()
    if not re.fullmatch(r"[1-9]\d{0,8}(,[1-9]\d{0,8})*", value):
        raise argparse.ArgumentTypeError("expected comma-separated report numbers or -")
    parsed = set(map(int, value.split(",")))
    if len(parsed) != len(value.split(",")):
        raise argparse.ArgumentTypeError("duplicate report numbers")
    return parsed


def read(command, failure, *, network=False, **kwargs):
    options = dict(capture_output=True, text=True, check=True, timeout=100, **kwargs)
    try:
        if network:
            return net.run(net.READ, command, **options).stdout.strip()
        return subprocess.run(command, **options).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise Unverified(failure) from None


def gh(args, failure):
    return read(["gh", *args], failure, network=True)


def check_status(repository, commit, run_url):
    statuses = json.loads(gh(
        ["api", f"repos/{repository}/commits/{commit}/statuses?per_page=100"],
        "commit status unavailable",
    ))
    status = next((row for row in statuses if row["context"] == "check-wip"), {})
    if status.get("state") != "success" or status.get("target_url") != run_url:
        raise Unverified(f"{repository} status does not match the requested run")


def confirm_qa(args, run_url):
    check_status(CLIENT, args.client, run_url)
    check_status(SERVER, args.server, run_url)
    qa = read(
        ["bash", str(HERE / "qa-target.sh"), "confirm", args.client, args.server],
        "published APK, checksum or live stand did not match the exact pair",
        env=dict(os.environ, GITHUB_REPOSITORY=CI, TEST_SERVER_URL=TEST_URL),
    )
    if not re.fullmatch(r"qa-[1-9]\d*", qa):
        raise Unverified("invalid QA tag")
    body = gh(["release", "view", qa, "-R", CLIENT, "--json", "body", "--jq", ".body"], "private QA release unavailable")
    issue_list = read(["bash", str(HERE / "test-build.sh"), "issues"], "invalid QA issue manifest", input=body)
    if numbers(issue_list) != args.test:
        raise Unverified("QA issue manifest differs from the expected test reports")
    return qa


def report_summaries(script, expected):
    env = dict(os.environ, REPORTS_API_URL=QUEUE_URL)
    if "EXILE_CANONICAL_READ_TOKEN" in env:
        env["REPORTS_READ_TOKEN"] = env["EXILE_CANONICAL_READ_TOKEN"]
    elif env.get("REPORTS_WORK_TOKEN"):
        env.pop("REPORTS_READ_TOKEN", None)
    summaries = {}
    ordered = sorted(expected)
    for start in range(0, len(ordered), 100):
        block = ordered[start:start + 100]
        data = json.loads(read(
            ["bash", str(script), "list", "--state", "all", "--numbers", ",".join(map(str, block)), "--limit", "100"],
            "canonical report queue unavailable",
            env=env,
        ))
        if data.get("success") is not True or data["data"].get("next"):
            raise Unverified("incomplete canonical report response")
        for item in data["data"]["items"]:
            number = item["number"]
            if number not in block or number in summaries:
                raise Unverified("unexpected canonical report number")
            summaries[number] = item
    if set(summaries) != expected:
        raise Unverified("canonical report response omitted a selected report")
    return summaries


def report_state(args, qa):
    build = int(qa.removeprefix("qa-"))
    ready, waiting, returned = [], [], []
    for number, item in sorted(report_summaries(args.reports, args.test | args.prod).items()):
        labels = set(item["labels"])
        test = number in args.test
        if ("stand:test" if test else "stand:prod") not in labels:
            raise Unverified(f"report #{number} has a different origin")
        if test:
            confirmed = item.get("readyBuild") == build and bool(labels & {"ready", "verified"})
        else:
            confirmed = {"fixed-on-test", f"fixed-in-qa:{build}"} <= labels
        if "disputed" in labels:
            returned.append(number)
        elif confirmed:
            ready.append(number)
        else:
            waiting.append(number)
    return ready, waiting, returned


def run_state(args):
    run = json.loads(gh(
        ["api", f"repos/{CI}/actions/runs/{args.run}"], "Check wip run unavailable",
    ))
    if (run["path"].split("@", 1)[0] != ".github/workflows/check-wip.yml"
            or run["head_branch"] != "main" or run["event"] != "workflow_dispatch"):
        raise Unverified("requested run is not Check wip on main")
    attempt = run["run_attempt"]
    jobs = gh(
        ["api", "--paginate", f"repos/{CI}/actions/runs/{args.run}/attempts/{attempt}/jobs?per_page=100",
         "--jq", ".jobs[] | {name,status,conclusion}"],
        "Check wip jobs unavailable",
    )
    jobs = [json.loads(line) for line in jobs.splitlines()]
    active = sorted(job["name"] for job in jobs if job["status"] == "in_progress")
    failures = sorted(job["name"] for job in jobs if job["conclusion"] in {"failure", "timed_out", "cancelled", "action_required"})
    result = dict(run=args.run, attempt=attempt, url=run["html_url"], state="running", active=active, failed=failures)
    if run["status"] != "completed":
        return result
    qa_verified = any(job["name"] == "qa-result" and job["conclusion"] == "success" for job in jobs)
    if run["conclusion"] != "success" or not qa_verified:
        return dict(result, state="failed")
    return dict(result, state="checked")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=int, required=True)
    parser.add_argument("--client", type=sha, required=True)
    parser.add_argument("--server", type=sha, required=True)
    parser.add_argument("--test", type=numbers, required=True, help="test report numbers, or -")
    parser.add_argument("--prod", type=numbers, default=set(), help="production report numbers, or -")
    parser.add_argument("--reports", type=Path, required=True, help="canonical server scripts/reports.sh")
    parser.add_argument("--watch", action="store_true", help="emit changed states until QA and queue are confirmed")
    parser.add_argument("--timeout", type=int, default=2700, help="watch limit in seconds")
    args = parser.parse_args()
    if args.run < 1 or args.timeout < 1 or args.test & args.prod or not args.reports.is_file():
        parser.error("invalid run, timeout, report origin split or report script")

    deadline = time.monotonic() + args.timeout
    previous = qa = result = None
    while True:
        try:
            if qa is None:
                result = run_state(args)
                if result["state"] == "checked":
                    qa = confirm_qa(args, result["url"])
            if qa is not None:
                ready, waiting, returned = report_state(args, qa)
                state = "author_returned" if returned else "waiting_queue" if waiting else "ready"
                if state == "ready" and previous and previous["state"] == "waiting_queue":
                    if confirm_qa(args, result["url"]) != qa:
                        raise Unverified("published QA changed while waiting for the queue")
                result = dict(result, state=state,
                              client=args.client, server=args.server, qa=qa,
                              apk=f"https://github.com/{CI}/releases/download/{qa}/ExileForge-qa.apk",
                              ready=ready, waiting=waiting, returned=returned, author_review="separate")
        except (Unverified, argparse.ArgumentTypeError, KeyError, TypeError, ValueError) as error:
            reason = str(error) if isinstance(error, (Unverified, argparse.ArgumentTypeError)) else "unexpected response format"
            result = dict(state="unverified", run=args.run, reason=reason)
        if result != previous:
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")), flush=True)
            previous = result
        state = result["state"]
        if state == "ready":
            return 0
        if state in {"failed", "unverified", "author_returned"}:
            return 1
        remaining = deadline - time.monotonic()
        if not args.watch or remaining <= 0:
            return 2
        time.sleep(min(60 if qa else 30, remaining))


if __name__ == "__main__":
    raise SystemExit(main())
