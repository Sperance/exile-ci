import os
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("dispatch-wait.sh").resolve()
MOCK = """#!/bin/bash
set -eu
case "$1 $2" in
    'workflow run')
        printf 'dispatch\\n' >> "$CALLS"
        if [[ $MODE == url ]]; then
            echo 'https://github.com/example/project/actions/runs/123'
        fi
        ;;
    *)
        case "$2" in
            repos/example/project/actions/workflows/*)
                printf 'lookup\\n' >> "$CALLS"
                echo 456
                ;;
            repos/example/project/actions/runs/*)
                printf 'wait %s\\n' "${2##*/}" >> "$CALLS"
                if [[ $MODE == delayed && ! -e $CALLS.seen ]]; then
                    touch "$CALLS.seen"
                    echo 'HTTP 404: Not Found' >&2
                    exit 1
                fi
                echo success
                ;;
            *) exit 1 ;;
        esac
        ;;
esac
"""


class DispatchWaitTest(unittest.TestCase):
    def calls(self, mode):
        with tempfile.TemporaryDirectory() as directory:
            mock = Path(directory) / "gh"
            mock.write_text(MOCK, encoding="utf-8")
            mock.chmod(0o700)
            sleep = Path(directory) / "sleep"
            sleep.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            sleep.chmod(0o700)
            calls = Path(directory) / "calls"
            env = dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}", MODE=mode, CALLS=str(calls),
                       GITHUB_SERVER_URL="https://github.com", GITHUB_REPOSITORY="example/project", GITHUB_RUN_ID="99",
                       GITHUB_STEP_SUMMARY="")
            result = subprocess.run(["bash", str(SCRIPT), "client.yml", "main"], capture_output=True,
                                    text=True, timeout=10, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return calls.read_text(encoding="utf-8").splitlines()

    def test_waits_for_the_returned_run_without_listing(self):
        self.assertEqual(self.calls("url"), ["dispatch", "wait 123"])

    def test_finds_the_run_after_a_dispatch_with_no_response(self):
        self.assertEqual(self.calls("empty"), ["dispatch", "lookup", "wait 456"])

    def test_waits_after_a_transient_run_not_found(self):
        self.assertEqual(self.calls("delayed"), ["dispatch", "lookup", "wait 456", "wait 456"])
