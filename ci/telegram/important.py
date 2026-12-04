"""Пост в тему «Важное» группы Telegram из IMPORTANT.md сервера: вайп, обязательное обновление, потери игроков.

Файл накопительный: заголовка в нём нет, работы добавляют темы `### <тема>` (дальше абзацы, строки «- » - пункты). Заголовок поста ставит
CI: «Важное в обновлении <версия> · <дата>» при выпуске клиента, «Важное · <дата>» при Release → server без клиента. Прежний вид -
первая строка `# заголовок` - читается как первая тема. Текст и решение публиковать согласует владелец (CLAUDE.md, telegram.md сервера).
Один текст - один пост: workflow сначала записывает намерение отправить (ref telegram-attempted/<тег>), потом ставит тег вышедшего текста.
Код 0 - пост вышел; 1 - пост точно не вышел (Telegram отказал, нет ключа или текст не влез): повтор безопасен; 2 - исход доставки неизвестен:
текст повторно не постится, по теме проверяют вручную.
Окружение: TELEGRAM_BOT_TOKEN (секрет), TELEGRAM_CHAT (@группа), TELEGRAM_IMPORTANT_TOPIC (номер темы).
Использование: python3 important.py <файл> [версия выпуска клиента]
"""
import html
import os
import sys

from post import LIMIT, Bot, TelegramError, TelegramRefused, russian_date, text_length


def heading(version=""):
    return f"Важное в обновлении {version} · {russian_date()}" if version else f"Важное · {russian_date()}"


def compose(source, version=""):
    paragraphs = []
    for raw in source.strip().splitlines():
        line = raw.strip()
        if line.startswith("#"):
            paragraphs.append(f"<b>{html.escape(line.lstrip('#').strip())}</b>")
        elif line.startswith("- "):
            paragraphs.append(f"▸ {html.escape(line[2:].strip())}")
        elif line:
            paragraphs.append(html.escape(line))
    text = "\n\n".join([f"❗ <b>{html.escape(heading(version))}</b>"] + paragraphs)
    if text_length(text) > LIMIT:
        raise TelegramError(f"the text is longer than {LIMIT} characters")
    return text


def main(path, version=""):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("::warning::TELEGRAM_BOT_TOKEN is not set: no Telegram post")
        return 1
    with open(path, encoding="utf-8") as f:
        source = f.read()
    try:
        text = compose(source, version)
    except TelegramError as e:
        print(f"::warning::the important text is not ready: {e}")
        return 1
    try:
        Bot(token).call("sendMessage", chat_id=os.environ["TELEGRAM_CHAT"],
                        message_thread_id=int(os.environ["TELEGRAM_IMPORTANT_TOPIC"]), text=text, parse_mode="HTML",
                        link_preview_options={"is_disabled": True})
    except TelegramRefused as e:
        print(f"::warning::the important post was refused: {e}. Repeat: Release → important")
        return 1
    except TelegramError as e:
        print(f"::warning::the important post failed: {e}. The delivery is uncertain, the text is not posted again. "
              "If the post exists, edit it manually in Telegram")
        return 2
    print("telegram: important posted")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
