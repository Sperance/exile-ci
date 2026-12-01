"""Пост об обновлении в тему группы Telegram: заметки релиза (RELEASE_NOTES.md из тела релиза) с баннером крупным превью над
текстом и кнопками RuStore и Google Play. Пост не закрепляется: тема и так только для обновлений.

Текст по подразделам заметок (ci/notes.py): «Новое», «Изменения», «Исправления», блок «Уже в игре» (пункты с меткой «[сервер]»: их
сервер уже выложил) и «Техническое» последним. Не влезает в лимит - пункты уходят с конца, так что «Техническое» первым.

Готовность, отправка и повторы клиентских объявлений - ci/telegram/announcement.py.
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import net
import notes as release_notes

LIMIT = 4096
IDEMPOTENT_METHODS = {"editMessageText"}
MANDATORY = release_notes.MANDATORY
SERVER_BLOCK = "Уже в игре"
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")
LEAD = re.compile(r"^(?P<lead>[^:.!?]{2,40}):\s+(?P<rest>.+)$")
PACKAGE = "com.sperance.exileforge"


class TelegramError(Exception):
    pass


class TelegramRefused(TelegramError):
    def __init__(self, method, code, description):
        super().__init__(f"{method}: {description}")
        self.code = code


def text_length(text):
    """Длина, как её считает Telegram: видимый текст без разметки, в единицах UTF-16."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)).encode("utf-16-le")) // 2


def bullet(item):
    """Пункт: короткая шапка до двоеточия - жирным; пункт «Техническое» - курсивом целиком, это строка не для всех."""
    m = LEAD.match(item)
    if not m:
        return f"▸ {html.escape(item)}"
    if m["lead"].lower().startswith("техническ"):
        return f"<i>{html.escape(item)}</i>"
    return f"▸ <b>{html.escape(m['lead'])}</b>: {html.escape(m['rest'])}"


def russian_date(now=None):
    moment = now or datetime.now(ZoneInfo("Europe/Moscow"))
    return f"{moment.day} {MONTHS[moment.month - 1]}"


def blocks(parsed):
    """Блоки поста по порядку: (заголовок, [готовые строки]). Пункты вне подразделов (прежний вид заметок) идут без заголовка."""
    result = []
    for title in release_notes.SECTIONS[:-1]:
        shown = [bullet(i) for i in parsed.items(title) if not release_notes.is_server(i) and not MANDATORY.match(i)]
        if shown:
            result.append((title, shown))
    already = [bullet(release_notes.strip_server(i)) for i in parsed.all_items() if release_notes.is_server(i)]
    if already:
        result.append((SERVER_BLOCK, already))
    loose = [i for i in parsed.items("") if not MANDATORY.match(i)]
    plain = [bullet(i) for i in loose if not release_notes.is_staff("", i)]
    if plain:
        result.insert(0, ("", plain))
    staff = [f"<i>{html.escape(release_notes.strip_staff(i))}</i>" for i in parsed.items(release_notes.STAFF_SECTION)]
    staff += [bullet(i) for i in loose if release_notes.is_staff("", i)]
    if staff:
        result.append((release_notes.STAFF_SECTION, staff))
    return result


def units(parsed):
    """Плоский список абзацев поста: заголовок подраздела и его пункты по одному. Обрезка снимает абзацы с конца."""
    flat = []
    for title, shown in blocks(parsed):
        if title:
            flat.append(("title", f"<b>{html.escape(title)}</b>"))
        flat.extend(("item", line) for line in shown)
    return flat


def compose(header, notes_text, release_url):
    """Текст поста. Обязательность - сразу под заголовком; не влезает в лимит - абзацы с конца уходят (пустой заголовок подраздела тоже),
    последняя строка всегда ведёт на запись сайта."""
    parsed = release_notes.parse(notes_text)
    mandatory = any(MANDATORY.match(i) for i in parsed.all_items())
    head = [f"<b>{html.escape(header)}</b>"] + (["❗ <b>Обновление обязательное</b>"] if mandatory else [])
    more = f'<a href="{html.escape(release_url)}">Все изменения</a>'
    body = units(parsed)

    text = "\n\n".join(head + [t for _, t in body] + [more])
    while text_length(text) > LIMIT and body:
        body = body[:-1]
        while body and body[-1][0] == "title":
            body = body[:-1]
        text = "\n\n".join(head + [t for _, t in body] + [more])
    return text


def keyboard():
    return {"inline_keyboard": [
        [{"text": "RuStore", "url": f"https://www.rustore.ru/catalog/app/{PACKAGE}"},
         {"text": "Google Play", "url": f"https://play.google.com/store/apps/details?id={PACKAGE}"}],
    ]}


class Bot:
    def __init__(self, token):
        self._token = token

    def call(self, method, **params):
        """Вызов Bot API. sendMessage не повторяется вслепую (дубль поста): ONCE, повтор только до отправки; правка поста идемпотентна.
        429 Telegram отклонил запрос целиком - до пяти попыток с паузой, что он просит; прочий отказ - сразу."""
        data = json.dumps(params).encode()
        mode = net.IDEMPOTENT if method in IDEMPOTENT_METHODS else net.ONCE
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        for _ in range(5):
            try:
                response = net.fetch(url, method="POST", data=data, headers={"Content-Type": "application/json"}, timeout=30, mode=mode)
                reply = json.loads(response.body)
                if reply.get("ok") is True and "result" in reply:
                    return reply["result"]
                raise TelegramError(f"{method}: unconfirmed response")
            except urllib.error.HTTPError as error:
                reply = json.loads(error.read() or b"{}")
                if not (400 <= error.code < 500 and reply.get("ok") is False and reply.get("error_code") == error.code):
                    raise TelegramError(f"{method}: unconfirmed HTTP {error.code}") from None
                refused = TelegramRefused(method, error.code, reply.get("description", f"HTTP {error.code}"))
                retry_after = reply.get("parameters", {}).get("retry_after")
                if error.code != 429 or type(retry_after) is not int or not 0 < retry_after <= 30:
                    raise refused from None
                time.sleep(retry_after + 1)
            except (urllib.error.URLError, TimeoutError):
                raise TelegramError(f"{method}: delivery unconfirmed") from None
        raise TelegramRefused(method, 429, "flood control did not clear")


def wait_for_image(url, timeout=180):
    """Pages выкладывает файл не мгновенно: превью, снятое до появления картинки, Telegram запомнит пустым."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            if net.fetch(url, timeout=20, delays=()).headers.get_content_type().startswith("image/"):
                return
        except urllib.error.URLError:
            pass
        if time.monotonic() > deadline:
            raise TelegramError("the banner did not appear on GitHub Pages")
        time.sleep(10)


def edit(bot, chat, message_id, content):
    try:
        bot.call("editMessageText", chat_id=chat, message_id=message_id, **content)
        return "edited"
    except TelegramError as error:
        if "message is not modified" in str(error):
            return "unchanged"
        raise
