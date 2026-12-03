import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
PIN = runpy.run_path(str(ROOT / "ci/pin-image-base.py"))["pin"]
BASE = "mirror.gcr.io/library/eclipse-temurin:21-jre"
DIGEST = "sha256:" + "a" * 64


class VerifiedReuseTests(unittest.TestCase):
    def test_dockerfile_uses_exact_resolved_base(self):
        text = "# Server\nFROM " + BASE + "\nCOPY app /app\n"
        pinned = BASE + "@" + DIGEST
        self.assertEqual(PIN(text, pinned), text.replace(BASE, pinned))
        for unsupported in (text.replace(BASE, "other"), text + "FROM other\n"):
            self.assertIsNone(PIN(unsupported, pinned))
        self.assertIsNone(PIN(text, BASE + "@latest"))

    def test_key_covers_tools_runner_arch_and_git_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)

            def git(*args):
                subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

            def commit(name):
                path = repo / name
                path.parent.mkdir(exist_ok=True, parents=True)
                with path.open("a") as f:
                    f.write("change\n")
                git("add", name)
                git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "change")

            def key(sha="1" * 40, tools="jdk-17", runner="20261202", arch="X64"):
                return subprocess.check_output(["bash", ROOT / "ci/reuse-key.sh", "app", sha, tools], cwd=repo,
                                               env=dict(os.environ, ImageVersion=runner, RUNNER_ARCH=arch))
            git("init", "-q")
            commit(".github/workflows/client.yml")
            original = key()
            commit(".github/workflows/telegram.yml")
            self.assertEqual(key(), original)
            for other in (key(sha="2" * 40), key(tools="jdk-21"), key(runner="20261203"), key(arch="ARM64")):
                self.assertNotEqual(original, other)
            for name in ("ci/build-tasks.env", ".github/actions/source/action.yml", ".github/workflows/client.yml"):
                previous = key()
                commit(name)
                self.assertNotEqual(previous, key())

    def test_only_matching_checked_digest_reused(self):
        job = yaml.safe_load((ROOT / ".github/workflows/server.yml").read_text())["jobs"]["image"]
        script = next(step["run"] for step in job["steps"] if step.get("id") == "existing")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docker = root / "docker"
            docker.write_text('#!/bin/bash\ncase "$4" in *@sha256:*) echo "$LABEL";; *) echo "$DIGEST";; esac\n')
            docker.chmod(0o700)
            output = root / "out"
            for mode, full, key, label, expected in (
                ("check-wip", "false", "match", "match", True),
                ("check-wip", "false", "new", "old", False),
                ("check-wip", "false", "", "", False),
                ("check-wip", "true", "match", "match", False),
                ("rebuild", "false", "match", "match", False),
                ("push", "", "", "", True),
            ):
                output.write_text("")
                env = dict(os.environ, PATH=directory + ":" + os.environ["PATH"], GITHUB_OUTPUT=str(output),
                           IMAGE="image", SHA="1" * 40, MODE=mode, FULL=full, KEY=key, LABEL=label, DIGEST=DIGEST)
                subprocess.run(["bash", "-e", "-c", script], env=env, check=True, capture_output=True)
                self.assertEqual(output.read_text(), f"digest={DIGEST}\n" if expected else "", (mode, full, key))
