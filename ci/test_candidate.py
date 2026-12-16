import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import branches

CI = Path(__file__).resolve().parent
CLIENT, SERVER, IMAGE = (letter * 40 for letter in "abc")


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


class CandidateTest(TestCase):
    def setUp(self):
        self.work = TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.directory = Path(self.work.name)
        self.env = {
            **os.environ,
            "PATH": f"{self.directory}:{os.environ['PATH']}",
            "TOKEN": "test",
            "CLIENT_REPO": "Sperance/ExileForge",
            "GITHUB_OUTPUT": str(self.directory / "output"),
            "GITHUB_REPOSITORY": "Sperance/exile-ci",
            "GITHUB_WORKSPACE": str(self.directory),
            "TEST_SERVER_URL": "",
            "CLIENT": CLIENT,
            "SERVER": SERVER,
            "PIN": SERVER,
        }
        self.command("gh", """#!/bin/bash
case $* in
    *ExileForge/git/ref/heads/*) echo "$CLIENT" ;;
    *ExileForge/git/trees/*) echo "$PIN" ;;
    *ktor-bestgame/git/ref/heads/*) echo "$SERVER" ;;
    *repos/Sperance/ktor-bestgame*) echo "claude/tender-pasteur-a36kj2" ;;
    *'ExileForge/git/matching-refs/tags/qa- --jq'*) printf '%s\\n' "${PRIVATE_RAW_TAG:-}" ;;
    *'exile-ci/git/matching-refs/tags/qa- --jq'*) printf '%s\\n' "${PUBLIC_RAW_TAG:-}" ;;
    *ExileForge/git/matching-refs/tags/qa-*)
        [[ ${TAG_READ_FAIL:-} != true ]] || { echo 'HTTP 403' >&2; exit 1; }
        if [[ -f $TAG_FILE ]]; then cat "$TAG_FILE"; fi ;;
    *'POST repos/Sperance/ExileForge/git/refs'*)
        printf '.\\n' >> "$TAG_WRITES"
        if [[ ${TAG_RACE:-} == true ]]; then
            printf 'commit\\t%s\\n' "$SERVER" > "$TAG_FILE"
            echo 'HTTP 422' >&2; exit 1
        fi
        printf 'commit\\t%s\\n' "$CLIENT" > "$TAG_FILE"
        echo 'empty reply' >&2; exit 1 ;;
    *'release list '*) echo "${STAND_TAG:-v1.0.0}" ;;
    *"release download $STAND_TAG "*) cp "$QA_STAND" "${@: -2:1}" ;;
    *'release download qa-latest '*)
        if [[ $* == *"--clobber"* ]]; then cp "$QA_MANIFEST" "${@: -2:1}"; else cat "$QA_MANIFEST"; fi ;;
    *'release download qa-62 '*) cp "$QA_MANIFEST" "${@: -2:1}" ;;
    *exile-ci/releases/tags/qa-62*) printf '%s\\n' "$QA_DIGEST" ;;
    *releases*) printf '%s\\n' qa-60 qa-61 ;;
    *'release view qa-61'*) echo 'Test build 1.0.1_test (commit aaaaaaa)' ;;
    *) exit 1 ;;
esac
""")
        self.command("git", """#!/bin/bash
case $* in
    *clone*) exit 0 ;;
    *'rev-parse HEAD') echo "$CLIENT" ;;
    *'rev-list --count '*) echo 60 ;;
    *ls-tree*) printf '160000 commit %s\\tbackend\\n' "$PIN" ;;
    *) exit 1 ;;
esac
""")

    def command(self, name, source):
        path = self.directory / name
        path.write_text(source, encoding="utf-8")
        path.chmod(0o700)

    def run_script(self, script, *args):
        return subprocess.run(["bash", CI / script, *args], env=self.env, capture_output=True, text=True)

    def test_candidate_must_name_both_refs_and_both_exact_commits(self):
        run = self.run_script("candidate.sh", "resolve", "wip-a", "", CLIENT, SERVER, str(self.directory))
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("both wip-", run.stderr)

    def test_pair_must_match_gitlink_and_selected_ref_tips(self):
        def resolve():
            return self.run_script("candidate.sh", "resolve", "wip-client", "wip-server", CLIENT, SERVER, str(self.directory))

        run = resolve()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("server_ref=wip-server", (self.directory / "output").read_text())
        self.env["PIN"] = IMAGE
        run = resolve()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("gitlink", run.stderr)
        self.env["SERVER"] = IMAGE
        run = resolve()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("server ref moved", run.stderr)

    def test_working_push_preserves_documents_only_fallback(self):
        self.env["CODE_CHANGED"] = "false"
        run = self.run_script("qa-target.sh", "plan", str(self.directory), CLIENT, SERVER, "push", self.env["GITHUB_OUTPUT"])
        self.assertEqual(run.returncode, 0, run.stderr)
        expected = "build=false\nstate=skipped"
        self.assertIn(expected, (self.directory / "output").read_text())

    def test_release_ref_must_be_reachable_from_default_history(self):
        source = self.directory / "history"
        source.mkdir()
        git(source, "init", "-q")
        git(source, "symbolic-ref", "HEAD", "refs/heads/claude/tender-pasteur-a36kj2")
        git(source, "config", "user.name", "test")
        git(source, "config", "user.email", "test@example.invalid")
        git(source, "commit", "--allow-empty", "-m", "working")
        working = git(source, "rev-parse", "HEAD")
        git(source, "checkout", "--detach")
        git(source, "commit", "--allow-empty", "-m", "draft")
        draft = git(source, "rev-parse", "HEAD")
        self.env.update(REAL_GIT=shutil.which("git"), SOURCE_HISTORY=str(source))
        self.command("git", '''#!/bin/bash
args=("$@")
for index in "${!args[@]}"; do
    if [[ ${args[$index]} == https://* ]]; then
        args[$index]=$SOURCE_HISTORY
    fi
done
exec "$REAL_GIT" "${args[@]}"
''')
        released = self.run_script("candidate.sh", "working-server", working)
        self.assertEqual(released.returncode, 0, released.stderr)
        rejected = self.run_script("candidate.sh", "working-server", draft)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("outside the default working branch", rejected.stderr)

    def test_minor_catchup_only_when_qa_is_behind(self):
        manifest = self.directory / "qa-manifest.json"
        self.env["QA_MANIFEST"] = str(manifest)
        for name, expected in (("0.26.90_test", "true"), ("0.27.1_test", "false"), ("0.28.1_test", "false")):
            manifest.write_text(json.dumps({"versionName": name}), encoding="utf-8")
            result = self.run_script("qa-target.sh", "minor-behind", "v0.27.0")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), expected)
        manifest.write_text("{}", encoding="utf-8")
        self.assertNotEqual(self.run_script("qa-target.sh", "minor-behind", "v0.27.0").returncode, 0)

    def test_an_occupied_number_never_counts_as_existing_qa(self):
        used = self.run_script("qa-target.sh", "available", "qa-61")
        self.assertNotEqual(used.returncode, 0)
        self.assertIn("no longer available", used.stdout)
        self.assertEqual(self.run_script("qa-target.sh", "available", "qa-62").returncode, 0)

    def test_live_confirmation_uses_recorded_tag_when_release_list_is_stale(self):
        stand = self.directory / "stand.json"
        manifest = self.directory / "update.json"
        digest = "0" * 64
        stand.write_text(json.dumps({"client": CLIENT, "server": SERVER, "image": IMAGE, "qa": "qa-62"}), encoding="utf-8")
        manifest.write_text(json.dumps({
            "sourceCommit": CLIENT, "serverCommit": SERVER, "apk": "ExileForge-qa.apk",
            "versionCode": 62, "sha256": digest,
        }), encoding="utf-8")
        self.command("curl", f"""#!/bin/bash
printf '%s\\n' '{json.dumps({"stand": {"commit": IMAGE}})}'
""")
        self.env.update(
            STAND_TAG="stand-20261202T160000Z", QA_STAND=str(stand), QA_MANIFEST=str(manifest),
            QA_DIGEST=f"sha256:{digest}", TEST_SERVER_URL="https://test.example",
        )
        confirmed = self.run_script("qa-target.sh", "confirm", CLIENT, SERVER)
        self.assertEqual(confirmed.returncode, 0, confirmed.stderr)
        self.assertEqual(confirmed.stdout.strip(), "qa-62")
        self.env["QA_DIGEST"] = f"sha256:{'1' * 64}"
        self.assertNotEqual(self.run_script("qa-target.sh", "confirm", CLIENT, SERVER).returncode, 0)

    def test_public_raw_tag_is_already_occupied(self):
        self.env["PUBLIC_RAW_TAG"] = "qa-62"
        run = self.run_script("qa-target.sh", "available", "qa-62")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("latest is qa-62", run.stdout)
        self.assertEqual(self.run_script("qa-target.sh", "available", "qa-63").returncode, 0)

    def test_planning_advances_past_raw_tags_in_both_repositories(self):
        for public, private in ((70, 72), (75, 71)):
            with self.subTest(public=public, private=private):
                output = Path(self.env["GITHUB_OUTPUT"])
                output.unlink(missing_ok=True)
                self.env.update(PUBLIC_RAW_TAG=f"qa-{public}", PRIVATE_RAW_TAG=f"qa-{private}")
                run = self.run_script("qa-target.sh", "plan", str(self.directory), CLIENT, SERVER, "check-wip", str(output))
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn(f"code={max(public, private) + 1}\n", output.read_text())

    def test_private_tag_checks_ownership_after_lost_create_response_and_on_repeat(self):
        tag = self.directory / "private-tag"
        writes = self.directory / "tag-writes"
        self.env.update(TAG_FILE=str(tag), TAG_WRITES=str(writes))
        for _ in range(2):
            run = self.run_script("qa-target.sh", "private-tag", "qa-62", CLIENT)
            self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(writes.read_text(), ".\n")
        self.assertEqual(tag.read_text(), f"commit\t{CLIENT}\n")

    def test_private_tag_rejects_a_racing_commit_and_failed_read(self):
        tag = self.directory / "private-tag"
        writes = self.directory / "tag-writes"
        self.env.update(TAG_FILE=str(tag), TAG_WRITES=str(writes), TAG_RACE="true")
        run = self.run_script("qa-target.sh", "private-tag", "qa-62", CLIENT)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("does not point at the selected client", run.stderr)
        self.assertEqual(tag.read_text(), f"commit\t{SERVER}\n")
        self.env["TAG_READ_FAIL"] = "true"
        self.assertNotEqual(self.run_script("qa-target.sh", "private-tag", "qa-62", CLIENT).returncode, 0)
        self.assertEqual(writes.read_text(), ".\n")

    def test_old_qa_dispatch_must_keep_the_server_pinned_by_the_client(self):
        accepted = self.run_script("candidate.sh", "verify-qa", "", CLIENT, SERVER)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        rejected = self.run_script("candidate.sh", "verify-qa", "", CLIENT, IMAGE)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("gitlink does not match", rejected.stderr)
        self.env["PIN"] = ""
        self.assertNotEqual(self.run_script("candidate.sh", "verify-qa", "", CLIENT, SERVER).returncode, 0)


class QaIdentityTest(TestCase):
    def test_live_pair_and_archive_identity(self):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            apk = work / "ExileForge-qa.apk"
            apk.write_bytes(b"test apk bytes")
            records = {
                "stand": {"client": CLIENT, "server": SERVER, "image": IMAGE, "qa": "qa-42"},
                "live": {"commit": IMAGE},
                "update": {"sourceCommit": CLIENT, "serverCommit": SERVER, "versionCode": 42,
                           "apk": apk.name, "sha256": hashlib.sha256(apk.read_bytes()).hexdigest()},
            }

            def update():
                for name, data in records.items():
                    (work / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

            def verify(mode):
                return subprocess.run(
                    ["python3", "-I", CI / "qa-identity.py", mode, directory, CLIENT, SERVER, "qa-42"], check=False
                ).returncode

            update()
            self.assertEqual(verify("live"), 0)
            self.assertEqual(verify("archive"), 0)
            records["live"]["commit"] = SERVER
            update()
            self.assertEqual(verify("live"), 1)
            apk.write_bytes(b"another build of same number")
            self.assertEqual(verify("archive"), 1)
            records["live"]["commit"] = IMAGE
            records["update"]["sourceCommit"] = IMAGE
            update()
            self.assertEqual(verify("live"), 1)


class MaintenanceLeaseTest(TestCase):
    def test_draft_moving_after_snapshot_survives(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            remote = root / "remote"
            local = root / "local"
            remote.mkdir()
            local.mkdir()
            git(remote, "init", "--bare", "-q")
            git(local, "init", "-q")
            git(local, "config", "user.name", "test")
            git(local, "config", "user.email", "test@example.invalid")
            git(local, "commit", "--allow-empty", "-m", "observed")
            observed = git(local, "rev-parse", "HEAD")
            git(local, "push", str(remote), "HEAD:refs/heads/wip-test")
            git(local, "commit", "--allow-empty", "-m", "new work")
            current = git(local, "rev-parse", "HEAD")
            git(local, "push", str(remote), "HEAD:refs/heads/wip-test")

            def local_push(mode, token, directory, *args):
                args = [str(remote) if arg.startswith("https://github.com/") else arg for arg in args]
                return subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True)

            with patch.object(branches, "remote_git", side_effect=local_push):
                stale = branches.delete_checked("ExileForge", "token", local, "wip-test", observed)
                self.assertNotEqual(stale.returncode, 0)
                self.assertIn("stale info", stale.stdout)
                self.assertEqual(git(remote, "rev-parse", "refs/heads/wip-test"), current)
                current_lease = branches.delete_checked("ExileForge", "token", local, "wip-test", current)
                self.assertEqual(current_lease.returncode, 0, current_lease.stderr)

    def test_kept_branches_stay_out_of_the_public_summary(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            summary = root / "summary.md"
            kept_report = root / "kept" / "branches-kept.txt"

            def fake_sweep(repo, wanted, force, count, kept):
                count["kept"] = 1
                kept.append((f"wip-private-{repo.lower()}", {"a" * 40: "subject of unlanded work"}))

            previous = os.getcwd()
            os.chdir(root)
            try:
                with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}, clear=False), patch.object(
                    branches, "sweep", side_effect=fake_sweep
                ):
                    branches.main()
            finally:
                os.chdir(previous)
            public = summary.read_text(encoding="utf-8")
            self.assertNotIn("wip-private", public)
            self.assertNotIn("subject of unlanded work", public)
            self.assertIn("kept branches with unlanded work: 3", public)
            sealed = kept_report.read_text(encoding="utf-8")
            self.assertIn("wip-private-exileforge", sealed)
            self.assertIn("subject of unlanded work", sealed)
