import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "telegram"))
import important
import post
import server_notes

NOTES = "## Следующая версия\n\n### Новое\n\n- [сервер] Пункт сервера\n- Пункт игрока\n"
TOKEN = {"TELEGRAM_BOT_TOKEN": "fixture", "TELEGRAM_CHAT": "@exileforge", "TELEGRAM_TOPIC": "3",
         "TELEGRAM_IMPORTANT_TOPIC": "28"}


def refused():
    return post.TelegramRefused("sendMessage", 403, "not allowed")


def uncertain():
    return post.TelegramError("sendMessage: delivery unconfirmed")


class ImportantPostTests(unittest.TestCase):
    def test_a_refused_post_is_safe_to_repeat_and_an_uncertain_one_is_not(self):
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / "IMPORTANT.md"
            source.write_text("### Тема\n\n- Пункт\n", encoding="utf-8")
            with patch.dict(os.environ, TOKEN):
                with patch.object(post.Bot, "call", side_effect=refused()):
                    self.assertEqual(important.main(str(source)), 1)
                with patch.object(post.Bot, "call", side_effect=uncertain()):
                    self.assertEqual(important.main(str(source)), 2)
                with patch.object(post.Bot, "call", return_value={"message_id": 1}):
                    self.assertEqual(important.main(str(source)), 0)

    def test_a_text_that_does_not_fit_is_not_posted_and_is_safe_to_repeat(self):
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / "IMPORTANT.md"
            source.write_text("### Тема\n\n- " + "я" * 5000 + "\n", encoding="utf-8")
            with patch.dict(os.environ, TOKEN):
                with patch.object(post.Bot, "call") as bot:
                    self.assertEqual(important.main(str(source)), 1)
            bot.assert_not_called()


class ServerNotesPostTests(unittest.TestCase):
    def files(self, scratch, posted="", attempted=""):
        notes = Path(scratch) / "RELEASE_NOTES.md"
        notes.write_text(NOTES, encoding="utf-8")
        done = Path(scratch) / "posted.txt"
        done.write_text(posted, encoding="utf-8")
        tried = Path(scratch) / "attempted.txt"
        tried.write_text(attempted, encoding="utf-8")
        out = Path(scratch) / "new-tags.txt"
        return str(notes), str(done), str(tried), str(out)

    def test_the_plan_names_the_items_before_the_post(self):
        with tempfile.TemporaryDirectory() as scratch:
            notes, posted, attempted, out = self.files(scratch)
            with patch.object(post.Bot, "call") as bot:
                self.assertEqual(server_notes.main("plan", notes, posted, attempted, out), 0)
            bot.assert_not_called()
            tags = Path(out).read_text(encoding="utf-8").split()
            self.assertEqual(tags, [server_notes.tag_of("[сервер] Пункт сервера")])

    def test_an_item_with_an_intent_record_is_not_posted_again(self):
        with tempfile.TemporaryDirectory() as scratch:
            tag = server_notes.tag_of("[сервер] Пункт сервера")
            notes, posted, attempted, out = self.files(scratch, attempted=f"refs/tags/telegram-attempted/{tag}\n")
            with patch.object(post.Bot, "call") as bot:
                self.assertEqual(server_notes.main("plan", notes, posted, attempted, out), 0)
                self.assertEqual(server_notes.main("post", notes, posted, attempted, out), 0)
            bot.assert_not_called()
            self.assertEqual(Path(out).read_text(encoding="utf-8").strip(), "")

    def test_a_refused_post_is_safe_to_repeat_and_an_uncertain_one_is_not(self):
        with tempfile.TemporaryDirectory() as scratch:
            notes, posted, attempted, out = self.files(scratch)
            with patch.dict(os.environ, TOKEN):
                with patch.object(post.Bot, "call", side_effect=refused()):
                    self.assertEqual(server_notes.main("post", notes, posted, attempted, out), 1)
                with patch.object(post.Bot, "call", side_effect=uncertain()):
                    self.assertEqual(server_notes.main("post", notes, posted, attempted, out), 2)
                with patch.object(post.Bot, "call", return_value={"message_id": 1}):
                    self.assertEqual(server_notes.main("post", notes, posted, attempted, out), 0)
            self.assertEqual(Path(out).read_text(encoding="utf-8").split(), [server_notes.tag_of("[сервер] Пункт сервера")])
