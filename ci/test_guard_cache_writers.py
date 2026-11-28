import os
import subprocess
import sys
import tempfile
import unittest

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-cache-writers.py")

JOB = """
name: Test
on:
  workflow_dispatch:
jobs:
  build:
    runs-on: ubuntu-24.04
    steps:
      - uses: ./.github/actions/source
        with:
          sha: abc
          token: ${{ secrets.SOURCE_TOKEN }}
{cache}
      - name: Build
        run: bash ../ci/quiet.sh build bash gradlew dockerLayers
"""


def workflow(cache):
    return JOB.replace("{cache}", cache)


class CacheWritersGuardTest(unittest.TestCase):
    def run_guard(self, text):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, ".github", "workflows")
            os.makedirs(folder)
            with open(os.path.join(folder, "test.yml"), "w", encoding="utf-8") as out:
                out.write(text)
            done = subprocess.run([sys.executable, "-I", GUARD, "--root", root], capture_output=True, text=True, encoding="utf-8")
            return done.returncode, done.stdout + done.stderr

    def test_reader_is_red(self):
        code, output = self.run_guard(workflow(""))
        self.assertEqual(code, 1, output)
        self.assertIn("no cache-writer", output)

    def test_writer_is_green(self):
        code, output = self.run_guard(workflow("          cache-writer: 'true'"))
        self.assertEqual(code, 0, output)

    def test_job_without_gradle_is_not_checked(self):
        text = workflow("").replace("bash gradlew dockerLayers", "echo nothing")
        code, output = self.run_guard(text)
        self.assertEqual(code, 0, output)

    def test_matrix_needs_a_writer_in_every_entry(self):
        text = """
name: Test
on:
  workflow_dispatch:
jobs:
  build:
    runs-on: ubuntu-24.04
    strategy:
      matrix:
        include:
          - name: one
            writer: 'true'
          - name: two
            writer: 'false'
    steps:
      - uses: ./.github/actions/source
        with:
          sha: abc
          cache-writer: ${{ matrix.writer }}
      - name: Build
        run: bash gradlew dockerLayers
"""
        code, output = self.run_guard(text)
        self.assertEqual(code, 1, output)
        self.assertIn("matrix writer", output)

    def test_matrix_with_writers_is_green(self):
        text = """
name: Test
on:
  workflow_dispatch:
jobs:
  build:
    runs-on: ubuntu-24.04
    strategy:
      matrix:
        include:
          - name: one
            writer: 'true'
          - name: two
            writer: 'true'
    steps:
      - uses: ./.github/actions/source
        with:
          sha: abc
          cache-writer: ${{ matrix.writer }}
      - name: Build
        run: bash gradlew dockerLayers
"""
        code, output = self.run_guard(text)
        self.assertEqual(code, 0, output)


if __name__ == "__main__":
    unittest.main()
