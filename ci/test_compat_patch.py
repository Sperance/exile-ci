import subprocess
import tempfile
import unittest
from pathlib import Path


class CompatibilityPatchTest(unittest.TestCase):
    def patch(self, source):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "Contract.kt"
            target.write_text(source)
            script = Path(__file__).with_name("compat-patch.sh")
            result = subprocess.run(["bash", script, target], capture_output=True)
            return result.returncode, target.read_text()

    def test_both_revision_checks_keep_the_minimum_and_the_fetch(self):
        expressions = ["manifest", "client.metadata.load(refresh = true)"]
        checks = [f"assertEquals(API_REVISION, {expr}.revision)" for expr in expressions]
        code, result = self.patch("\n".join(checks + ["assertEquals(expected, reward)"]))
        self.assertEqual(code, 0)
        for expr in expressions:
            self.assertIn(f"assertTrue({expr}.revision >= API_REVISION,", result)
        self.assertEqual(result.count("load("), 1)
        self.assertIn("assertEquals(expected, reward)", result)

    def test_one_known_check_does_not_mask_an_unknown_revision_form(self):
        code, _ = self.patch("manifest.requireWorkbench()\nassertEquals(API_REVISION, other.revision)")
        self.assertNotEqual(code, 0)
