from pathlib import Path
import subprocess
import tempfile
import unittest

import branches


class BranchesTest(unittest.TestCase):
    def test_merge_edits_must_be_reachable_before_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            def git(*args, message=None):
                return subprocess.run(["git", "-C", directory, *args], input=message, check=True,
                                      capture_output=True, text=True).stdout.strip()

            git("init", "-q", "-b", "main")
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.invalid")
            path = Path(directory) / "file"
            path.write_text("base\n")
            git("add", "file")
            git("commit", "-qm", "base")
            git("switch", "-qc", "side")
            (Path(directory) / "side").touch()
            git("add", "side")
            git("commit", "-qm", "side")
            side = git("rev-parse", "HEAD")
            git("switch", "-q", "main")
            git("commit", "--allow-empty", "-qm", "main work")
            parent = git("rev-parse", "HEAD")
            git("merge", "--no-ff", "side", "-m", "join side")
            path.write_text("unique merge edit\n")
            git("add", "file")
            tree = git("write-tree")
            draft = git("commit-tree", tree, "-p", parent, "-p", side, message="draft merge\n")

            empty_subject = git("commit-tree", tree, "-p", parent, "-p", side, message="")
            self.assertEqual(branches.unlanded(directory, empty_subject, ["main"]), {empty_subject: ""})
            self.assertEqual(branches.unlanded(directory, draft, ["main"]), {draft: "draft merge"})
            git("branch", "other-upstream", draft)
            self.assertEqual(branches.unlanded(directory, draft, ["main", "other-upstream"]), {})
