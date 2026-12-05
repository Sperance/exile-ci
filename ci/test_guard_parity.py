import os
import subprocess
import sys
import tempfile
import unittest

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-parity.py")

WORKFLOW = """
name: {name}
on:
  workflow_dispatch:
jobs:
  build:
    runs-on: ubuntu-24.04
    steps:
      - name: Build
        run: echo build
"""

MAP = """
server/build => ci-only: the step is not repeated locally
server/build/Build => ci-only: the step is not repeated locally
client/build => ci-only: the step is not repeated locally
client/build/Build => ci-only: the step is not repeated locally
check-wip/build => ci-only: the step is not repeated locally
check-wip/build/Build => ci-only: the step is not repeated locally
"""

PRECHECK = """#!/usr/bin/env bash
echo "== notes"
"""

PRECHECK_WITHOUT_THE_STEP = """#!/usr/bin/env bash
echo "the step was removed"
"""


class ParityGuardTest(unittest.TestCase):
    def run_guard(self, map_lines="", precheck=PRECHECK):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, ".github", "workflows")
            os.makedirs(folder)
            for name in ("server", "client", "check-wip"):
                with open(os.path.join(folder, f"{name}.yml"), "w", encoding="utf-8") as out:
                    out.write(WORKFLOW.format(name=name))
            os.makedirs(os.path.join(root, "ci"))
            with open(os.path.join(root, "ci", "precheck-map.txt"), "w", encoding="utf-8") as out:
                out.write(MAP + map_lines)
            path = os.path.join(root, "client-precheck.sh")
            with open(path, "w", encoding="utf-8") as out:
                out.write(precheck)
            done = subprocess.run([sys.executable, "-I", GUARD, "--client-precheck", path, root],
                                  capture_output=True, text=True, encoding="utf-8")
            return done.returncode, done.stdout + done.stderr

    def test_a_local_only_rule_of_an_existing_step_is_green(self):
        code, output = self.run_guard("precheck/client/notes => local-only: the step stays local only\n")
        self.assertEqual(code, 0, output)

    def test_a_stale_local_only_rule_is_red(self):
        # Шаг precheck удалили, а правило осталось: оно молча ничего не закрывает - сторож это видит.
        code, output = self.run_guard("precheck/client/notes => local-only: the step stays local only\n",
                                      precheck=PRECHECK_WITHOUT_THE_STEP)
        self.assertEqual(code, 1, output)
        self.assertIn("the client scripts/precheck.sh has no step `notes`", output)


if __name__ == "__main__":
    unittest.main()
