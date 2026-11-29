import os
import subprocess
import sys
import tempfile
import unittest

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-step-self-ref.py")

JOB = """
name: Test
on:
  workflow_dispatch:
jobs:
  publish:
    runs-on: ubuntu-24.04
    steps:
      - name: Head
        id: head
        run: echo "current=true" >> "$GITHUB_OUTPUT"
{download}
      - name: After the download
        if: steps.download.outcome == 'success'
        run: echo published
"""


def workflow(download):
    return JOB.replace("{download}", download)


class StepSelfReferenceGuardTest(unittest.TestCase):
    def run_guard(self, text):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, ".github", "workflows")
            os.makedirs(folder)
            with open(os.path.join(folder, "test.yml"), "w", encoding="utf-8") as out:
                out.write(text)
            done = subprocess.run([sys.executable, "-I", GUARD, root], capture_output=True, text=True, encoding="utf-8")
            return done.returncode, done.stdout + done.stderr

    def test_a_step_that_reads_its_own_id_is_red(self):
        code, output = self.run_guard(workflow(
            "      - name: Download\n"
            "        id: download\n"
            "        if: steps.download.outcome == 'success'\n"
            "        run: echo downloaded\n"
        ))
        self.assertEqual(code, 1, output)
        self.assertIn("own id", output)

    def test_a_step_that_reads_a_later_step_is_red(self):
        code, output = self.run_guard(workflow(
            "      - name: Download\n"
            "        if: steps.later.outputs.name == 'x'\n"
            "        run: echo downloaded\n"
            "      - name: Later\n"
            "        id: later\n"
            "        run: echo \"name=x\" >> \"$GITHUB_OUTPUT\"\n"
        ))
        self.assertEqual(code, 1, output)
        self.assertIn("no earlier step", output)

    def test_a_step_that_reads_an_earlier_step_is_green(self):
        code, output = self.run_guard(workflow(
            "      - name: Download\n"
            "        id: download\n"
            "        run: echo downloaded\n"
        ))
        self.assertEqual(code, 0, output)
        self.assertIn("step order guard: green", output)

    def test_the_workflows_of_the_repository_pass(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        done = subprocess.run([sys.executable, "-I", GUARD, root], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
