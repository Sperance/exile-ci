"""CPU-only tests of the Check wip Android gate and changed-path policy."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class AndroidUiGate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("commit", "--allow-empty", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.client = yaml.load((ROOT / ".github/workflows/client.yml").read_text(), Loader=yaml.BaseLoader)
        self.check = yaml.load((ROOT / ".github/workflows/check-wip.yml").read_text(), Loader=yaml.BaseLoader)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True).strip()

    def diff(self, base, candidate):
        return subprocess.run(["bash", str(ROOT / "ci/android-ui-diff.sh"), base, candidate],
                              cwd=self.repo, capture_output=True).returncode

    def commit(self, path):
        p = self.repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(path)
        self.git("add", ".")
        self.git("commit", "-qm", path)
        return self.git("rev-parse", "HEAD")

    def test_all_android_test_paths_and_ui_kit(self):
        for path in ("app/src/androidTest/java/com/game/NavigationTest.kt",
                     "feature/map/src/androidTest/kotlin/com/game/OtherTest.kt",
                     "platform/src/testUiTest/resources/fixture.json",
                     "app/src/testUiTest/preview.png", "ui-kit/src/main/Widget.kt",
                     "scripts/check-kit.py", "scripts/test-kit.py"):
            with self.subTest(path=path):
                before = self.git("rev-parse", "HEAD")
                self.assertNotEqual(self.diff(before, self.commit(path)), 0)

    def test_unrelated_changes_and_unknown_base(self):
        candidate = self.commit("core/src/main/Ordinary.kt")
        self.assertEqual(self.diff(self.base, candidate), 0)
        self.assertNotEqual(self.diff("1" * 40, candidate), 0)
        self.git("checkout", "--detach", self.base)
        other = self.commit("unrelated.md")
        self.assertNotEqual(self.diff(other, candidate), 0)

    def test_deleted_instrumentation_is_required(self):
        path = "app/src/androidTest/FooTest.kt"
        before = self.commit(path)
        self.git("rm", path)
        self.git("commit", "-qm", "remove")
        self.assertNotEqual(self.diff(before, self.git("rev-parse", "HEAD")), 0)

    def test_gate_actual_shell_matrix(self):
        mark = self.client["jobs"]["mark-green"]
        body = next(s["run"] for s in mark["steps"] if s.get("id") == "android-gate")
        for required in ("true", "false", ""):
            for result in ("success", "skipped", "failure", "cancelled", ""):
                with self.subTest(required=required, result=result):
                    output = self.repo / "result"
                    output.write_text("")
                    env = dict(os.environ, UI_REQUIRED=required, EMULATOR_RESULT=result, GITHUB_OUTPUT=str(output))
                    p = subprocess.run(["bash", "-e", "-c", body], env=env, capture_output=True)
                    expected = {("true", "success"): "result=pass\n", ("false", "skipped"): "result=not-required\n"}.get((required, result))
                    self.assertEqual(p.returncode == 0, expected is not None)
                    self.assertEqual(output.read_text(), expected or "")

    def test_workflow_wiring_blocks_publication(self):
        call = self.check["jobs"]["client"]["with"]
        test = self.check["jobs"]["test"]
        record = next(s for s in self.check["jobs"]["record"]["steps"] if s.get("name") == "Record check-wip on both commits")
        gate = "(needs.client.outputs.android_ui_gate == 'pass' || (!inputs.require_android_ui && !inputs.force_full && needs.client.outputs.android_ui_gate == 'not-required'))"
        self.assertIn(gate, test["if"])
        self.assertIn(gate, record["env"]["GREEN"])
        self.assertEqual(call["require_android_ui"], "${{ inputs.require_android_ui || inputs.force_full }}")
        self.assertNotIn("require_android_ui", test["with"])  # no second run by test-wip
        self.assertEqual(test["with"]["mode"], "test-wip")
        self.assertEqual(call["sha"], test["with"]["sha"])
        self.assertEqual(call["server_sha"], test["with"]["server_sha"])
        self.assertIn("steps.target.outputs.mode == 'check-wip' && inputs.require_android_ui", self.client["jobs"]["changes"]["outputs"]["ui"])
        self.assertEqual(self.client["on"]["workflow_call"]["outputs"]["android_ui_gate"]["value"], "${{ jobs.mark-green.outputs.android_ui_gate }}")
        self.assertIn("emulator", self.client["jobs"]["mark-green"]["needs"])
        self.assertIn("needs.changes.outputs.ui == 'true'", self.client["jobs"]["emulator"]["if"])


if __name__ == "__main__":
    unittest.main()
