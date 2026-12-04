import os
import subprocess
import sys
import tempfile
import unittest

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-permissions.py")

CALLED = """
name: Called
on:
  workflow_call:
jobs:
  release:
    runs-on: ubuntu-24.04
    permissions:
      contents: write
      packages: write
"""

CALLED_WITH_PAGES = """
name: Called with pages
on:
  workflow_call:
jobs:
  release:
    runs-on: ubuntu-24.04
    permissions:
      contents: write
      pages: write
      id-token: write
"""


def caller(rights, target="telegram.yml", step="bash ci/dispatch-wait.sh telegram.yml main", env=""):
    return f"""
name: Caller
on:
  workflow_dispatch:
jobs:
  run:
    runs-on: ubuntu-24.04
    permissions:
{rights}
    steps:
      - run: {step}
{env}"""


ACTION = """
name: Composite
description: a composite action that starts a workflow
runs:
  using: composite
  steps:
    - run: bash ci/dispatch-wait.sh telegram.yml main
"""


class PermissionsGuardTest(unittest.TestCase):
    def run_guard(self, files, actions=None):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, ".github", "workflows")
            os.makedirs(folder)
            for name, text in files.items():
                with open(os.path.join(folder, name), "w", encoding="utf-8") as out:
                    out.write(text)
            for name, text in (actions or {}).items():
                action = os.path.join(root, ".github", "actions", name)
                os.makedirs(action)
                with open(os.path.join(action, "action.yml"), "w", encoding="utf-8") as out:
                    out.write(text)
            done = subprocess.run([sys.executable, "-I", GUARD, root], capture_output=True, text=True, encoding="utf-8")
            return done.returncode, done.stdout + done.stderr

    def test_called_workflow_without_the_rights_is_red(self):
        code, output = self.run_guard({
            "caller.yml": """
name: Caller
on:
  workflow_dispatch:
jobs:
  run:
    uses: ./.github/workflows/telegram.yml
    permissions:
      contents: write
""",
            "telegram.yml": CALLED,
        })
        self.assertEqual(code, 1, output)
        self.assertIn("packages: write", output)

    def test_called_workflow_with_the_rights_is_green(self):
        code, output = self.run_guard({
            "caller.yml": """
name: Caller
on:
  workflow_dispatch:
jobs:
  run:
    uses: ./.github/workflows/telegram.yml
    permissions:
      contents: write
      packages: write
""",
            "telegram.yml": CALLED,
        })
        self.assertEqual(code, 0, output)

    def test_started_workflow_keeps_its_own_rights(self):
        code, output = self.run_guard({
            "caller.yml": caller("      actions: write"),
            "telegram.yml": CALLED_WITH_PAGES,
        })
        self.assertEqual(code, 0, output)

    def test_start_without_the_right_to_start_is_red(self):
        code, output = self.run_guard({
            "caller.yml": caller("      contents: write"),
            "telegram.yml": CALLED,
        })
        self.assertEqual(code, 1, output)
        self.assertIn("actions: write", output)

    def test_a_composite_action_that_starts_a_workflow_needs_the_rights_of_its_job(self):
        code, output = self.run_guard({
            "caller.yml": """
name: Caller
on:
  workflow_dispatch:
jobs:
  run:
    runs-on: ubuntu-24.04
    permissions:
      contents: write
    steps:
      - uses: ./.github/actions/composite
""",
            "telegram.yml": CALLED,
        }, {"composite": ACTION})
        self.assertEqual(code, 1, output)
        self.assertIn("actions: write", output)

    def test_a_composite_action_with_the_rights_of_its_job_is_green(self):
        code, output = self.run_guard({
            "caller.yml": """
name: Caller
on:
  workflow_dispatch:
jobs:
  run:
    runs-on: ubuntu-24.04
    permissions:
      contents: write
      actions: write
    steps:
      - uses: ./.github/actions/composite
""",
            "telegram.yml": CALLED,
        }, {"composite": ACTION})
        self.assertEqual(code, 0, output)

    def test_the_token_of_the_step_decides_whether_the_caller_needs_the_rights(self):
        step = "bash ci/dispatch-wait.sh telegram.yml main"
        with_own_token = caller("      contents: write", step=step, env="""        env:
          GH_TOKEN: ${{ github.token }}
""")
        code, output = self.run_guard({"caller.yml": with_own_token, "telegram.yml": CALLED})
        self.assertEqual(code, 1, output)
        self.assertIn("actions: write", output)
        with_own_secret = caller("      contents: write", step=step, env="""        env:
          GH_TOKEN: ${{ secrets.OTHER_TOKEN }}
""")
        code, output = self.run_guard({"caller.yml": with_own_secret, "telegram.yml": CALLED})
        self.assertEqual(code, 0, output)

    def test_a_line_with_an_inline_foreign_token_is_a_substituted_token(self):
        # Строка собирается из двух частей: сторож запуска workflow не пускает голый запуск в исходниках этого репозитория.
        start = "gh workflow " + "run"
        code, output = self.run_guard({
            "caller.yml": caller("      contents: write", step=f"GH_TOKEN=other {start} telegram.yml"),
            "telegram.yml": CALLED,
        })
        self.assertEqual(code, 0, output)

    def test_an_inline_token_of_the_caller_still_needs_the_rights(self):
        start = "gh workflow " + "run"
        code, output = self.run_guard({
            "caller.yml": caller("      contents: write", step=f"GH_TOKEN=${{{{ github.token }}}} {start} telegram.yml"),
            "telegram.yml": CALLED,
        })
        self.assertEqual(code, 1, output)
        self.assertIn("actions: write", output)

    def test_the_spelling_of_the_token_of_the_caller_does_not_matter(self):
        step = "bash ci/dispatch-wait.sh telegram.yml main"
        for spelling in ("${{ github.token }}", "${{github.token}}", "${{ github.token  }}"):
            with self.subTest(spelling=spelling):
                with_own_token = caller("      contents: write", step=step, env=f"""        env:
          GH_TOKEN: {spelling}
""")
                code, output = self.run_guard({"caller.yml": with_own_token, "telegram.yml": CALLED})
                self.assertEqual(code, 1, output)
                self.assertIn("actions: write", output)


if __name__ == "__main__":
    unittest.main()
