import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("report-relay.sh")
CURL = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if args[-1].endswith("/static/index.json"):
    print(json.dumps({"commit": os.environ["MANIFEST_SHA"]}))
    sys.exit(0)
payload = json.loads(args[args.index("--data") + 1])
stand = "test" if args[-1].startswith("https://test.example/") else "prod"
role = payload.get("moderation", {}).get("role", payload["op"])
key = "verify-local-queue" if os.environ.get("RELAY_MODE") == "local" else "fixture-key"
assert "Authorization: Bearer " + key in args
if role == "CHANGED":
    assert payload == {"op": "CHANGED", "label": "test", "since": "2999-01-01T00:00:00Z"}
shared = payload.get("moderation", {}).get("checkQueue") is True
if shared:
    assert set(payload["moderation"]) == {"actor", "role", "checkQueue"}
    assert payload["op"] == "MODERATE" and len(payload["moderation"]["actor"]) == 24
elif role != "CHANGED":
    query = payload["moderation"]["query"]
    assert query["limit"] == 0 and query["counts"] and len(query["author"]) == 24
    assert payload["op"] == "MODERATE" and "change" not in payload["moderation"]
data = {"flag": True} if shared else {"queue": {"counts": {}}}
if role == "USER":
    data = {"refusal": "AUTH_003"}
if shared:
    role = "shared/" + role
with open(os.environ["CALLS"], "a") as out:
    print(stand, role, file=out)
status, body = json.loads(os.environ["REPLIES"]).get(stand + "/" + role, [200, {"success": True, "data": data}])
if status == 0:
    sys.exit(28)
Path(args[args.index("-o") + 1]).write_text(body if isinstance(body, str) else json.dumps(body))
print(status, end="")
"""


class ReportRelayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name, stub in (("curl", CURL), ("sleep", "#!/bin/sh\nexit 0\n")):
            path = self.root / name
            path.write_text(stub)
            path.chmod(0o700)
        self.calls = self.root / "requests"
        self.checkout = self.root / "server"
        self.manifest_sha = ""

    def run_probe(self, replies=None, allow_legacy=False, token="fixture-key", mode="shared", key=False):
        self.calls.write_text("")
        command = ["bash", str(SCRIPT), "https://prod.example", "https://test.example"]
        if key:
            command = ["bash", str(SCRIPT), "qa-key"]
        elif allow_legacy:
            command.append(str(self.checkout))
        env = dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}", REPORTS_RELAY_TOKEN=token,
                   SERVER_URL="https://prod.example", GITHUB_OUTPUT=str(self.root / "output"), RELAY_MODE=mode,
                   CALLS=str(self.calls), REPLIES=json.dumps(replies or {}), MANIFEST_SHA=self.manifest_sha)
        return subprocess.run(command, env=env, capture_output=True, text=True)

    def test_each_stand_and_role(self):
        outcome = self.run_probe()
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        self.assertEqual(self.calls.read_text().splitlines(),
                         [f"{stand} {scope}{role}" for scope in ("", "shared/")
                          for stand in ("test", "prod") for role in ("MODERATOR", "ADMIN", "USER")])

    def test_require_a_queue_and_deny_players(self):
        for role, status, body in (
            ("ADMIN", 200, {"success": True, "data": {}}),
            ("ADMIN", 200, {"success": True, "data": {"refusal": "AUTH_003"}}),
            ("ADMIN", 200, {"success": True, "data": {"queue": {"counts": {}, "page": {"items": ["private"]}}}}),
            ("MODERATOR", 401, {"success": False, "error": {"errorCode": "RQ_002"}}),
            ("MODERATOR", 403, {"success": False, "error": {"errorCode": "RQ_001"}}),
            ("USER", 200, {"success": True, "data": {"queue": {"counts": {}}}}),
        ):
            with self.subTest(role=role, status=status, body=body):
                outcome = self.run_probe({"prod/" + role: [status, body]}, allow_legacy=True)
                self.assertNotEqual(outcome.returncode, 0)
                self.assertNotIn("private", outcome.stdout + outcome.stderr)
        self.assertNotEqual(self.run_probe(token="").returncode, 0)
        self.assertEqual(self.calls.read_text(), "")

    def test_both_outbound_paths_must_confirm_the_shared_queue(self):
        for stand, role, data in (
            ("prod", "ADMIN", {"queue": {"counts": {}}}),
            ("test", "MODERATOR", {"flag": False}),
            ("test", "ADMIN", {"flag": "true"}),
            ("prod", "USER", {"flag": True}),
        ):
            with self.subTest(stand=stand, role=role, data=data):
                reply = [200, {"success": True, "data": data}]
                outcome = self.run_probe({f"{stand}/shared/{role}": reply})
                self.assertNotEqual(outcome.returncode, 0)
                self.assertIn(f"Shared report queue from {stand} failed for {role}", outcome.stdout)

    def test_only_the_known_older_authenticated_prod_can_wait_for_its_release(self):
        self.checkout.mkdir()
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.checkout), *args], text=True).strip()

        git("init", "-q")
        source = self.checkout / "src/main/kotlin/ru/descend/exileforge/features"
        wire = source / "data/bugReport/RelayWire.kt"
        wire.parent.mkdir(parents=True)
        wire.touch()
        git("add", ".")
        git("-c", "user.name=Tests", "-c", "user.email=t@example.invalid", "commit", "-qm", "legacy")
        self.manifest_sha = git("rev-parse", "HEAD")
        old = {"prod/MODERATOR": [400, {"success": False, "error": {"errorCode": "SP_100"}}]}
        legacy = self.run_probe(old, allow_legacy=True)
        self.assertEqual(legacy.returncode, 0)
        self.assertIn("Only local test moderation was checked", legacy.stdout)
        self.assertNotIn("shared/", self.calls.read_text())
        self.assertNotEqual(self.run_probe(old).returncode, 0)
        denied = [401, {"success": False, "error": {"errorCode": "RQ_002"}}]
        self.assertNotEqual(self.run_probe(dict(old, **{"prod/CHANGED": denied}), allow_legacy=True).returncode, 0)

        modern = source / "logic/feedback/ReportModeration.kt"
        modern.parent.mkdir(parents=True)
        modern.touch()
        git("add", ".")
        git("-c", "user.name=Tests", "-c", "user.email=t@example.invalid", "commit", "-qm", "modern")
        self.manifest_sha = git("rev-parse", "HEAD")
        self.assertNotEqual(self.run_probe(old, allow_legacy=True).returncode, 0)

    def test_qa_probe_requires_an_authenticated_read_or_a_known_refusal(self):
        output = self.root / "output"
        for status, body, mode in (
            (200, {"success": True, "data": {}}, "shared"),
            (200, {"success": True, "data": {"issues": []}}, "shared"),
            (403, {"success": False, "error": {"errorCode": "RQ_001"}}, "local"),
            (401, {"success": False, "error": {"errorCode": "RQ_002"}}, "local"),
            (403, {"success": False, "error": {"errorCode": "RQ_002"}}, None),
            (200, {"success": True, "data": {"refusal": "BUG_004"}}, None),
            (200, {"success": True, "data": {"issues": ["private"]}}, None),
            (200, {"success": True}, None),
            (200, "private malformed response", None),
            (503, {"success": True, "data": {}}, None),
            (0, None, None),
        ):
            with self.subTest(status=status, body=body):
                output.write_text("")
                result = self.run_probe({"prod/CHANGED": [status, body]}, key=True)
                self.assertEqual(result.returncode == 0, mode is not None, result.stderr)
                self.assertEqual(output.read_text(), f"mode={mode}\n" if mode else "")
                self.assertNotIn("fixture-key", result.stdout + result.stderr)
                self.assertNotIn("private", result.stdout + result.stderr)
        self.assertNotEqual(self.run_probe(key=True, token="").returncode, 0)
        self.assertEqual(self.calls.read_text(), "")

    def test_qa_local_mode_requires_explicitly_disabled_test_relay(self):
        disabled = [403, {"success": False, "error": {"errorCode": "RQ_001"}}]
        refused = [401, {"success": False, "error": {"errorCode": "RQ_002"}}]
        self.assertEqual(self.run_probe({"test/CHANGED": disabled}, mode="local").returncode, 0)
        self.assertEqual(self.calls.read_text(), "test CHANGED\n")
        self.assertNotEqual(self.run_probe({"test/CHANGED": refused}, mode="local").returncode, 0)
        self.assertNotEqual(self.run_probe(mode="local").returncode, 0)
        self.assertNotEqual(self.run_probe(mode="").returncode, 0)

    def test_key_probe_checks_structured_success_and_refusals(self):
        curl = self.root / "curl"
        curl.write_text('#!/bin/sh\nprintf "%s" "$REPLY"\n')
        output, summary = self.root / "output", self.root / "summary"
        for reply, expected in (
            ({"success": True, "data": {"issues": [{"number": 1}]}}, "shared"),
            ({"success": True, "data": {"refusal": "BUG_004"}}, "shared"),
            ({"success": False, "error": {"errorCode": "RQ_001"}}, "shared"),
            ({"success": False, "error": {"errorCode": "RQ_002"}}, "local"),
            ({"success": True, "data": {"issues": [{"number": 2}]}}, "local"),
            ({"success": True, "data": {"refusal": "AUTH_003", "issues": [{"number": 1}]}}, "local"),
            ({"success": True, "data": {}}, "local"),
        ):
            with self.subTest(reply=reply):
                output.write_text("")
                env = dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}", REPLY=json.dumps(reply),
                           SERVER_URL="https://prod.example", REPORTS_RELAY_TOKEN="fixture-key",
                           GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary))
                result = subprocess.run(["bash", str(SCRIPT), "key"], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text(), f"mode={expected}\n")
                self.assertNotIn("fixture-key", result.stdout + result.stderr + summary.read_text())
