"""Пост об обновлении сервера в тему «Обновления» (Release → server без клиента): новые пункты заметок с меткой «[сервер]».

Берутся пункты раздела `## Следующая версия` RELEASE_NOTES.md рабочей ветки клиента с меткой «[сервер]» (ci/notes.py), которых ещё не
было в постах: пункт вышел, если в этом репозитории есть тег server-note-<12 знаков sha256 пункта> (файл со списком имён тегов -
второй аргумент). Пункт, чей тег намерения есть (третий аргумент: refs telegram-attempted/server-note-*), повторно не постится: исход
прошлой доставки неопределён, и второй пост того же пункта игрокам не нужен. Кнопок магазинов нет. Выпуск клиента переименовывает
раздел, и его пункты уходят блоком «Уже в игре» поста версии. Не влезло в лимит - лишние пункты остаются на следующий раз.
Команда plan считает, что пойдёт в пост, и пишет теги в последний аргумент (поста ещё нет); команда post шлёт пост и пишет теги
вышедших пунктов в тот же файл. Один пункт - один пост: workflow сначала записывает намерение отправить (ref telegram-attempted/<тег>),
потом ставит тег вышедшего пункта.
Код 0 - пост вышел; 1 - пост точно не вышел (Telegram отказал или ключа нет): повтор безопасен; 2 - исход доставки неизвестен:
пункты повторно не постится, тему проверяют вручную.
Окружение: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT, TELEGRAM_TOPIC.
Использование: python3 server_notes.py <plan|post> <RELEASE_NOTES.md> <файл имён тегов> <файл имён намерений> <файл новых тегов>
"""
import hashlib
import html
import os
import sys

from post import LIMIT, Bot, TelegramError, TelegramRefused, bullet, russian_date, text_length, release_notes


def tag_of(item):
    return "server-note-" + hashlib.sha256(release_notes.normalize(item).encode("utf-8")).hexdigest()[:12]


def fresh(source, posted, attempted):
    """Новые пункты сервера в порядке файла: (пункт без метки, тег)."""
    body = release_notes.next_section(source)
    if body is None:
        return []
    found = {}
    for item in release_notes.parse(body).all_items():
        if release_notes.is_server(item) and tag_of(item) not in posted and tag_of(item) not in attempted:
            found.setdefault(tag_of(item), release_notes.strip_server(item))
    return [(item, tag) for tag, item in found.items()]


def compose(items):
    """Текст и теги вошедших пунктов; пункты, что не влезли, остаются без тега."""
    head = f"<b>Обновление сервера · {html.escape(russian_date())}</b>"
    lines, tags = [], []
    for item, tag in items:
        candidate = "\n\n".join([head] + lines + [bullet(item)])
        if text_length(candidate) > LIMIT:
            break
        lines.append(bullet(item))
        tags.append(tag)
    return "\n\n".join([head] + lines), tags


def read_tags(path):
    with open(path, encoding="utf-8") as f:
        return {line.strip().rsplit("/", 1)[-1] for line in f if line.strip()}


def write_tags(path, tags):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(tags) + ("\n" if tags else ""))


def main(command, source_path, posted_path, attempted_path, out_path):
    posted = read_tags(posted_path)
    attempted = read_tags(attempted_path)
    with open(source_path, encoding="utf-8") as f:
        items = fresh(f.read(), posted, attempted)
    if not items:
        print("telegram: no new server notes")
        write_tags(out_path, [])
        return 0
    text, tags = compose(items)
    if not tags:
        print("::warning::a server note is longer than the Telegram limit")
        return 1
    if command == "plan":
        write_tags(out_path, tags)
        print(f"telegram: {len(tags)} server notes planned")
        return 0
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("::warning::TELEGRAM_BOT_TOKEN is not set: no Telegram post")
        return 1
    try:
        Bot(token).call("sendMessage", chat_id=os.environ["TELEGRAM_CHAT"], message_thread_id=int(os.environ["TELEGRAM_TOPIC"]),
                        text=text, parse_mode="HTML", link_preview_options={"is_disabled": True})
    except TelegramRefused as e:
        print(f"::warning::the server notes post was refused: {e}. Repeat: Release → server-notes")
        return 1
    except TelegramError as e:
        print(f"::warning::the server notes post failed: {e}. The delivery is uncertain, the notes are not posted again. "
              "If the post exists, edit it manually in Telegram")
        return 2
    write_tags(out_path, tags)
    print(f"telegram: {len(tags)} server notes posted")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:6]))
