import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "telegram"))
import announcement as a
import post


TAG = "v0.27.0"
PIN = "a" * 40
CHAT = "@exileforge"
TOPIC = 3
PAGE = b'<script src="/cabinet/updates/updates.js"></script><p id="archive-unavailable"></p>'
ROW = {"id": TAG, "kind": "game", "date": "2026-12-01T00:00:00Z", "body": "Заметки"}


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
        with patch.object(a, "release_metadata", return_value={"tag_name": old, "draft": False, "prerelease": False,
                                                              "published_at": "2025-01-01T00:00:00Z"}):
            with self.assertRaisesRegex(a.Hold, "outside"):
                a.confirmed_release(old)
        ledger = Mock()
        ledger.read.return_value = None, {}
        versions = Mock()
        self.assertIsNone(a.ready(ledger, versions, old, "auto", None))
        versions.assert_not_called()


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
        self.pending = {"tag": TAG, "server": PIN, "state": "pending"}
        with patch.object(a, "release_metadata", return_value=None):
            a.enroll(self.ledger, TAG, PIN)
        self.assertEqual(self.ledger.tags(), [TAG])

    def test_compare_and_swap_lets_only_one_concurrent_claim_through(self):
        oid, pending = self.ledger.read(TAG)

        def claim(attempt):
            return self.ledger.replace(TAG, oid, dict(pending, state="sending", attempt=attempt))

        with ThreadPoolExecutor(2) as competing:
            claims = list(competing.map(claim, ("first", "second")))
        self.assertEqual(sum(value is not None for value in claims), 1)
        self.assertEqual(self.ledger.read(TAG)[1]["state"], "sending")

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
        self.ledger.git("update-ref", a.DEPLOY_PREFIX + TAG, self.ledger.read(TAG)[0])
        a.net.run(a.net.ONCE, ["git", "push", self.ledger.remote, a.DEPLOY_PREFIX + TAG], capture_output=True, check=True)
        update = "https://release.example/update.json"
        banner = "https://banner.example/img"
        release = {"tag_name": TAG, "draft": False, "prerelease": False, "published_at": ROW["date"],
                   "id": 90, "body": "### Новое\n- Заметки", "assets": [{"name": "update.json", "browser_download_url": update}]}
        data = {"https://api.github.com/repos/test/fixture/releases/tags/" + TAG: release, a.SITE + "archive.json": [],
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
            bot.return_value.call.return_value = {"message_id": 64}
            self.assertIsNone(a.main("select"))
            self.assertEqual(Path("output.txt").read_text(), f"tag={TAG}\n")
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
        self.assertEqual(self.ledger.read(TAG)[1]["state"], "sent")

    def test_lost_bot_response_can_only_be_recovered_by_edit(self):
        versions = Mock(return_value=[version(-1)])
        bot, report = Mock(), Mock()
        with patch.object(a, "confirmed_release", return_value=(9, "- Заметки", TAG[1:], 500)), patch.object(a, "website_has", return_value=True):
            with self.assertRaisesRegex(a.Hold, "deployment"):
                a.ready(self.ledger, versions, TAG, "auto", None)
            versions.assert_not_called()
            self.ledger.git("update-ref", a.DEPLOY_PREFIX + TAG, self.ledger.read(TAG)[0])
            a.net.run(a.net.ONCE, ["git", "push", self.ledger.remote, a.DEPLOY_PREFIX + TAG], capture_output=True, check=True)

            versions.return_value = [version(-1, status="MODERATION")]
            with self.assertRaisesRegex(a.Hold, "not ACTIVE"):
                a.ready(self.ledger, versions, TAG, "auto", None)
            self.assertEqual(self.ledger.read(TAG)[1]["rustore"], 80)
            versions.return_value = [version(-1, name=None)]
            candidate = a.ready(self.ledger, versions, TAG, "auto", None)
            bot.call.side_effect = TimeoutError("successful send response lost")
            with self.assertRaisesRegex(a.Hold, "uncertain"):
                a.deliver(self.ledger, bot, candidate, "auto", TAG, CHAT, TOPIC, "https://banner.example/img", report)
            record = self.ledger.read(TAG)[1]
            self.assertEqual(record["state"], "sending")
            with self.assertRaisesRegex(a.Hold, "uncertain"):
                a.ready(self.ledger, versions, TAG, "auto", None)
            with self.assertRaisesRegex(a.Hold, "provide"):
                a.ready(self.ledger, versions, TAG, "edit", None)

            number = a.message_number("", "https://t.me/exileforge/3/64", CHAT, TOPIC)
            candidate = a.ready(self.ledger, versions, TAG, "edit", number)
            bot.call.side_effect = post.TelegramError("message to edit not found")
            with self.assertRaisesRegex(a.Hold, "edit failed"):
                a.deliver(self.ledger, bot, candidate, "edit", TAG, CHAT, TOPIC, "https://banner.example/img", report)
            self.assertEqual(self.ledger.read(TAG)[1], record)

            bot.call.side_effect = None
            a.deliver(self.ledger, bot, candidate, "edit", TAG, CHAT, TOPIC, "https://banner.example/img", report)
            self.assertIn("Telegram #64", report.call_args.args[0])
            self.assertEqual([call.args[0] for call in bot.call.call_args_list], ["sendMessage", "editMessageText", "editMessageText"])
            self.assertEqual(self.ledger.read(TAG)[1]["message"], 64)
            self.assertIsNone(a.ready(self.ledger, versions, TAG, "auto", None))


if __name__ == "__main__":
    unittest.main()
