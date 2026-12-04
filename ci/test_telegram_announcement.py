import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent / "telegram"))
import announcement as a
import post


TAG = "v0.27.0"
PIN = "a" * 40
CHAT = "@exileforge"
TOPIC = 3
CHAT_ID = -10042
PAGE = b'<script src="/cabinet/updates/updates.js"></script><p id="archive-unavailable"></p>'
ROW = {"id": TAG, "kind": "game", "date": "2026-12-01T00:00:00Z", "body": "Заметки"}
INTENT = {"name": a.INTENT_ASSET, "browser_download_url": "https://release.example/telegram-announcement.json"}
VERIFIED_MESSAGE = {"message_id": 64, "message_thread_id": TOPIC, "chat": {"id": CHAT_ID, "username": "exileforge"}}


def bot_refusal(code, envelope=None):
    reply = {"ok": False, "error_code": code, "parameters": {"retry_after": 1}} if envelope is None else envelope
    return urllib.error.HTTPError("https://bot.example", code, "", {}, BytesIO(json.dumps(reply).encode()))


def version(code=500, name=TAG[1:], status="ACTIVE", version_id=80):
    return {"versionId": version_id, "versionName": name, "versionCode": code, "versionStatus": status}


class AnnouncementTests(unittest.TestCase):
    def test_short_and_long_posts_keep_the_same_footer(self):
        url = a.SITE + "#" + TAG
        for count in (1, 100):
            notes = "### Новое\n" + "\n".join(f"- Пункт {index} 🎮: <игра> " + "я" * 100 for index in range(count))
            body = post.compose("Обновление 0.27.0", notes, url)
            self.assertTrue(body.endswith(f'\n\n<a href="{url}">Все изменения</a>'))
            self.assertEqual(body.count("Все изменения"), 1)
            self.assertIn("Пункт 0", body)
            self.assertNotIn("Пункт 99", body)
            self.assertLessEqual(post.text_length(body), 4096)
        self.assertEqual([row["text"] for row in post.keyboard()["inline_keyboard"][0]], ["RuStore", "Google Play"])
        self.assertEqual(len(post.keyboard()["inline_keyboard"]), 1)

    def test_exact_rustore_release_and_console_version(self):
        self.assertEqual(a.rustore_match([version(), version(501)], TAG[1:], 500, None), (80, "ACTIVE"))
        self.assertEqual(a.rustore_match([version(501)], TAG[1:], 500, None), (None, None))
        self.assertEqual(a.rustore_match([version(-1)], TAG[1:], 500, None), (80, "ACTIVE"))
        self.assertEqual(a.rustore_match([version(-1, None)], TAG[1:], 500, 80), (80, "ACTIVE"))
        self.assertEqual(a.rustore_match([version(-1, None)], TAG[1:], 500, None), (None, None))
        self.assertEqual(a.rustore_match([version(-1, version_id=81)], TAG[1:], 500, 80), (None, None))
        self.assertEqual(a.rustore_match([version(-1), version(-1, version_id=81)], TAG[1:], 500, None), (None, None))
        self.assertEqual(a.rustore_match([version(status="PREVIOUS_ACTIVE")], TAG[1:], 500, None), (None, None))

    def test_important_news_requires_both_deploy_marks_and_publication(self):
        release = {"tag_name": TAG, "assets": [INTENT]}
        deploy_refs = (a.DEPLOY_PREFIX + TAG, f"refs/tags/server-deployed/{PIN}")
        ledger = Mock()
        ledger.read.return_value = None, {}
        versions = Mock(return_value=[version(status="MODERATION")])
        with patch.object(a, "release_metadata", return_value=release), \
                patch.object(a, "enrolled_releases", return_value=[release]), \
                patch.object(a.net, "get_json", return_value=a.intent(TAG, PIN)), \
                patch.object(a, "confirmed_release", return_value=(90, "Заметки", TAG[1:], 500)), \
                patch.object(a, "website_has", return_value=True) as website:
            ledger.refs.return_value = {deploy_refs[0]: PIN}
            with self.assertRaisesRegex(a.Hold, "deployment"):
                a.important_ready(ledger, versions, TAG, PIN)
            versions.assert_not_called()
            ledger.refs.return_value = dict.fromkeys(deploy_refs, PIN)
            for tag in (TAG, ""):
                with self.assertRaisesRegex(a.Hold, "not ACTIVE"):
                    a.important_ready(ledger, versions, tag, PIN)
            website.assert_not_called()
            versions.return_value = [version()]
            website.return_value = False
            with self.assertRaisesRegex(a.Hold, "public update history"):
                a.important_ready(ledger, versions, TAG, PIN)
            website.return_value = True
            a.important_ready(ledger, versions, TAG, PIN)

    def test_only_a_site_entry_of_the_exact_allowed_release_passes(self):
        with patch.object(a.net, "fetch", return_value=SimpleNamespace(status=200, body=PAGE)):
            with patch.object(a.net, "get_json", side_effect=[OSError(), [ROW]]):
                self.assertTrue(a.website_has(TAG))
            for row in (dict(ROW, id="v0.27.1"), dict(ROW, kind="site"), dict(ROW, date="2024-01-01T00:00:00Z")):
                with patch.object(a.net, "get_json", return_value=[row]):
                    self.assertFalse(a.website_has(TAG))
        with patch.object(a.net, "fetch", return_value=SimpleNamespace(status=200, body=b"Old site")), patch.object(a.net, "get_json") as json:
            self.assertFalse(a.website_has(TAG))
            json.assert_not_called()

    def test_topic_links_and_conflicting_number(self):
        for link in ("https://t.me/exileforge/3/64", "https://t.me/exileforge/64?thread=3"):
            self.assertEqual(a.message_number("64", link, CHAT, TOPIC), 64)
            with self.assertRaises(a.Hold):
                a.message_number("65", link, CHAT, TOPIC)
        for link in ("https://t.me.example/exileforge/3/64", "https://t.me/exileforge/28/64", "https://t.me/other/3/64"):
            with self.assertRaises(a.Hold):
                a.message_number("", link, CHAT, TOPIC)

    def test_old_tag_and_legacy_auto_do_not_open_the_store(self):
        old = "v4.9.2"
        release = {"tag_name": old, "draft": False, "prerelease": False, "published_at": "2025-01-01T00:00:00Z"}
        with self.assertRaisesRegex(a.Hold, "outside"):
            a.confirmed_release(release, old)
        ledger = Mock()
        ledger.read.return_value = None, {}
        versions = Mock()
        with patch.object(a, "release_metadata", return_value=release):
            self.assertIsNone(a.ready(ledger, versions, old, "auto", None, CHAT, TOPIC))
        versions.assert_not_called()
        ledger.replace.assert_not_called()

    def test_legacy_dispatch_without_mode_is_a_no_op(self):
        with patch.dict(os.environ, {"TAG": TAG, "ANNOUNCEMENT_MODE": ""}), patch.object(a, "release_metadata") as release, \
                patch.object(a, "Ledger") as ledger, patch.object(a, "report") as report:
            self.assertIsNone(a.main("select"))
            report.assert_called_once()
            self.assertIn("without an explicit", report.call_args.args[0])
            release.assert_not_called()
            ledger.return_value.read.assert_not_called()

    def test_release_step_continues_after_enrollment_preparation_failure(self):
        workflow = yaml.safe_load(Path(".github/workflows/client.yml").read_text())
        publish = next(step["run"] for step in workflow["jobs"]["release"]["steps"] if step.get("name") == "Publish release")
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "ci").mkdir()
            (root / "ci/retry.sh").write_text('printf "%s\n" "$@" > released.txt\n')
            python = root / "python3"
            python.write_text("#!/bin/sh\nexit 7\n")
            python.chmod(0o755)
            git = root / "git"
            git.write_text(f"#!/bin/sh\nprintf '160000 commit {PIN}\\tbackend\\n'\n")
            git.chmod(0o755)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", TAG=TAG, SHA=PIN, APK="game.apk",
                       GITHUB_REPOSITORY="fixture/repo", GITHUB_SHA=PIN)
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", publish], cwd=root, env=env, check=True, capture_output=True, text=True)
            self.assertIn("Telegram enrollment could not be prepared", result.stdout)
            args = (root / "released.txt").read_text().splitlines()
            self.assertEqual(args[:6], ["once", "gh", "release", "create", TAG, "game.apk"])
            self.assertNotIn(a.INTENT_ASSET, args)

    def test_a_proxy_error_does_not_prove_the_send_was_refused(self):
        with patch.object(post.net, "fetch", side_effect=bot_refusal(403, {"error": "proxy"})):
            with self.assertRaises(post.TelegramError) as failure:
                post.Bot("fixture").call("sendMessage")
        self.assertNotIsInstance(failure.exception, post.TelegramRefused)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        local = Path(scratch.name) / "local"
        remote = Path(scratch.name) / "remote.git"
        subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
        subprocess.run(["git", "init", "--quiet", str(local)], check=True)
        os.chdir(local)
        self.ledger = a.Ledger(str(remote))
        self.pending = {"tag": TAG, "server": PIN, "state": "pending", "release": 90}
        self.assertIsNotNone(self.ledger.replace(TAG, None, self.pending))

    def mark_deployed(self):
        refs = (a.DEPLOY_PREFIX + TAG, f"refs/tags/server-deployed/{PIN}")
        for ref in refs:
            self.ledger.git("update-ref", ref, self.ledger.read(TAG)[0])
        a.net.run(a.net.ONCE, ["git", "push", self.ledger.remote, *refs], capture_output=True, check=True)

    def test_compare_and_swap_lets_only_one_concurrent_claim_through(self):
        oid, pending = self.ledger.read(TAG)

        def claim(attempt):
            self.ledger.protect(TAG, oid)
            return self.ledger.replace(TAG, oid, dict(pending, state="sending", attempt=attempt))

        with ThreadPoolExecutor(2) as competing:
            claims = list(competing.map(claim, ("first", "second")))
        self.assertEqual(sum(value is not None for value in claims), 1)
        self.assertEqual(self.ledger.read(TAG)[1]["state"], "sending")
        self.assertEqual(self.ledger.refs(a.ATTEMPT_PREFIX + TAG), {a.ATTEMPT_PREFIX + TAG: oid})

    def test_lost_git_response_is_reconciled(self):
        oid, pending = self.ledger.read(TAG)
        run = a.net.run

        def lost_reply(mode, args, **kwargs):
            result = run(mode, args, **kwargs)
            return SimpleNamespace(returncode=1) if args[1] == "push" else result

        with patch.object(a.net, "run", side_effect=lost_reply):
            commit = self.ledger.replace(TAG, oid, dict(pending, state="sending", attempt="recorded"))
        self.assertEqual(self.ledger.read(TAG)[0], commit)

    def test_dry_workflow_checks_both_gates_and_sends_one_post(self):
        self.mark_deployed()
        state_ref = a.STATE_PREFIX + TAG
        a.net.run(a.net.ONCE, ["git", "push", self.ledger.remote, f":{state_ref}"], capture_output=True, check=True)
        update = "https://release.example/update.json"
        banner = "https://banner.example/img"
        release = {"tag_name": TAG, "draft": False, "prerelease": False, "published_at": ROW["date"],
                   "id": 90, "body": "### Новое\n- Заметки", "assets": [INTENT, {"name": "update.json", "browser_download_url": update}]}
        data = {"https://api.github.com/repos/test/fixture/releases/tags/" + TAG: release, a.SITE + "archive.json": [],
                "https://api.github.com/repos/test/fixture/releases?per_page=100&page=1": [release],
                INTENT["browser_download_url"]: a.intent(TAG, PIN),
                a.SITE + "feed.json": [ROW], update: {"versionCode": 500, "versionName": TAG[1:]}}
        content_type = Mock()
        content_type.get_content_type.return_value = "image/png"
        responses = {a.SITE: SimpleNamespace(status=200, body=PAGE), banner: SimpleNamespace(headers=content_type)}
        env = {"GITHUB_REPOSITORY": "test/fixture", "GITHUB_OUTPUT": "output.txt", "GITHUB_STEP_SUMMARY": "summary.txt",
               "ANNOUNCEMENT_MODE": "auto", "TAG": "", "TELEGRAM_CHAT": CHAT, "TELEGRAM_TOPIC": str(TOPIC),
               "MESSAGE_ID": "", "MESSAGE_URL": "", "BANNER_URL": banner, "TELEGRAM_BOT_TOKEN": "fixture",
               "RUSTORE_KEY_ID": "fixture", "RUSTORE_PRIVATE_KEY": "fixture"}
        with patch.dict(os.environ, env), patch.object(a, "Ledger", return_value=self.ledger), \
                patch.object(a.net, "get_json", side_effect=lambda url, *args, **kwargs: data[url]), \
                patch.object(a.net, "fetch", side_effect=lambda url, **kwargs: responses[url]), \
                patch.object(a, "RuStore") as store, patch.object(post, "Bot") as bot:
            store.return_value.versions.return_value = [version()]
            bot.return_value.call.return_value = VERIFIED_MESSAGE
            self.assertEqual(a.main("queued"), 0)
            self.assertIsNone(a.main("select"))
            self.assertEqual(Path("output.txt").read_text(), f"tag={TAG}\nserver={PIN}\n")
            self.assertEqual(self.ledger.read(TAG)[1]["state"], "pending")
            with patch.dict(os.environ, {"TAG": TAG}):
                self.assertIsNone(a.main("post"))
                self.assertIsNone(a.main("post"))
            store.assert_called_with("fixture", "fixture", post.PACKAGE)
            bot.return_value.call.assert_called_once()
            sent = bot.return_value.call.call_args
            self.assertEqual(sent.args[0], "sendMessage")
            self.assertEqual(sent.kwargs["message_thread_id"], TOPIC)
            self.assertIn(a.SITE + "#" + TAG, sent.kwargs["text"])
            self.assertIn(f"{TAG} · Telegram #64", Path("summary.txt").read_text())
            with patch.dict(os.environ, {"TAG": TAG, "ANNOUNCEMENT_MODE": "edit", "MESSAGE_URL": "https://t.me/exileforge/3/64"}):
                self.assertIsNone(a.main("post"))
            edited = bot.return_value.call.call_args
            self.assertEqual(edited.args[0], "editMessageText")
            self.assertEqual(edited.kwargs["chat_id"], CHAT_ID)
        self.assertEqual(self.ledger.read(TAG)[1]["state"], "sent")

    def test_lost_bot_response_and_lost_state_fail_closed(self):
        versions = Mock(return_value=[version(-1)])
        bot, report = Mock(), Mock()
        release = {"assets": [INTENT]}
        with patch.object(a, "release_metadata", return_value=release), patch.object(a.net, "get_json", return_value=a.intent(TAG, PIN)), \
                patch.object(a, "confirmed_release", return_value=(90, "- Заметки", TAG[1:], 500)), patch.object(a, "website_has", return_value=True):
            with self.assertRaisesRegex(a.Hold, "deployment"):
                a.ready(self.ledger, versions, TAG, "auto", None, CHAT, TOPIC)
            versions.assert_not_called()
            self.mark_deployed()

            versions.return_value = [version(-1, status="MODERATION")]
            with self.assertRaisesRegex(a.Hold, "not ACTIVE"):
                a.ready(self.ledger, versions, TAG, "auto", None, CHAT, TOPIC)
            self.assertEqual(self.ledger.read(TAG)[1]["rustore"], 80)
            versions.return_value = [version(-1, name=None)]
            candidate = a.ready(self.ledger, versions, TAG, "auto", None, CHAT, TOPIC)
            bot.call.side_effect = TimeoutError("successful send response lost")
            with self.assertRaisesRegex(a.Hold, "uncertain"):
                a.deliver(self.ledger, bot, candidate, "auto", TAG, CHAT, TOPIC, "https://banner.example/img", report)
            record = self.ledger.read(TAG)[1]
            self.assertEqual(record["state"], "sending")
            with self.assertRaisesRegex(a.Hold, "uncertain"):
                a.ready(self.ledger, versions, TAG, "auto", None, CHAT, TOPIC)
            number = a.message_number("", "https://t.me/exileforge/3/64", CHAT, TOPIC)
            with self.assertRaisesRegex(a.Hold, "no verified message.*edit it manually in Telegram"):
                a.ready(self.ledger, versions, TAG, "edit", number, CHAT, TOPIC)
            bot.call.assert_called_once()
            a.net.run(a.net.ONCE, ["git", "push", self.ledger.remote, f":{a.STATE_PREFIX}{TAG}"], capture_output=True, check=True)
            with self.assertRaisesRegex(a.Hold, "may already have been announced"):
                a.ready(self.ledger, versions, TAG, "auto", None, CHAT, TOPIC)

    def test_manual_wrong_version_topic_or_number_cannot_edit(self):
        oid, pending = self.ledger.read(TAG)
        sent = dict(pending, state="sent", message=64, chat=CHAT, chat_id=CHAT_ID, topic=TOPIC)
        self.ledger.replace(TAG, oid, sent)
        with self.assertRaisesRegex(a.Hold, "conflicts"):
            a.ready(self.ledger, Mock(), TAG, "edit", 65, CHAT, TOPIC)
        with self.assertRaisesRegex(a.Hold, "no verified message.*edit it manually in Telegram"):
            a.ready(self.ledger, Mock(), TAG, "edit", 64, CHAT, 28)
        with patch.object(a, "confirmed_release", return_value=(91, "", TAG[1:], 500)), patch.object(a, "release_metadata"):
            with self.assertRaisesRegex(a.Hold, "identity has changed"):
                a.ready(self.ledger, Mock(), TAG, "edit", 64, CHAT, TOPIC)

    def test_explicit_bot_refusals_restore_the_same_claim_for_maintenance(self):
        for code in (403, 429):
            oid, pending = self.ledger.read(TAG)
            failures = [bot_refusal(code) for _ in range(5)]
            with patch.object(post.net, "fetch", side_effect=failures) as fetch, patch.object(post.time, "sleep"):
                with self.assertRaisesRegex(a.Hold, rf"HTTP {code}\)\. Maintenance will retry"):
                    a.deliver(self.ledger, post.Bot("fixture"), (oid, pending, "- Заметки", None), "auto", TAG, CHAT, TOPIC, "", Mock())
                self.assertEqual(fetch.call_count, 5 if code == 429 else 1)
            self.assertEqual(self.ledger.read(TAG)[1], pending)

        oid, pending = self.ledger.read(TAG)
        with patch.object(post.net, "fetch", side_effect=bot_refusal(502)):
            with self.assertRaisesRegex(a.Hold, "uncertain"):
                a.deliver(self.ledger, post.Bot("fixture"), (oid, pending, "- Заметки", None), "auto", TAG, CHAT, TOPIC, "", Mock())
        self.assertEqual(self.ledger.read(TAG)[1]["state"], "sending")


if __name__ == "__main__":
    unittest.main()
