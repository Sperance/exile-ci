"""Допуск и доставка клиентского объявления. Git ref хранит состояние дольше прогона и кэша Actions."""
import json
import os
import re
import subprocess
import sys
import urllib.error
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from uuid import uuid4

import post
import net
from rustore import IN_REVIEW, LIVE, RuStore, status_of
from store_common import parse_time

STATE_PREFIX = "refs/tags/telegram-state/"
ATTEMPT_PREFIX = "refs/tags/telegram-attempted/"
DEPLOY_PREFIX = "refs/tags/server-release-deployed/"
INTENT_ASSET = "telegram-announcement.json"
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
OID = re.compile(r"[0-9a-f]{40}")
HISTORY_START = parse_time("2026-11-07T23:08:55Z")
SITE = "https://exileforge.ru/cabinet/updates/"


class Hold(Exception):
    pass


def tag_name(tag):
    if not TAG.fullmatch(tag):
        raise Hold("expected a release tag vX.Y.Z")
    return tag


def positive(value):
    return int(value) if re.fullmatch(r"[1-9][0-9]{0,18}", str(value)) else None


def message_number(number, link, chat, topic):
    direct = positive(number)
    if number and direct is None:
        raise Hold("invalid Telegram message number")
    if not link:
        return direct
    base = f"https://t.me/{re.escape(chat.removeprefix('@'))}/"
    for suffix in (rf"{topic}/([1-9][0-9]{{0,18}})", rf"([1-9][0-9]{{0,18}})\?thread={topic}"):
        match = re.fullmatch(base + suffix, link)
        if match:
            from_link = int(match[1])
            if direct and direct != from_link:
                raise Hold("Telegram message number and link disagree")
            return from_link
    raise Hold("Telegram link must identify a message in the Updates topic")


class Ledger:
    def __init__(self, remote="origin"):
        self.remote = remote

    def refs(self, *patterns):
        result = net.run(net.READ, ["git", "ls-remote", "--refs", self.remote, *patterns], capture_output=True, text=True)
        if result.returncode:
            raise Hold("Git refs could not be read")
        return {ref: oid for oid, ref in map(str.split, result.stdout.splitlines())}

    def read(self, tag):
        ref = STATE_PREFIX + tag_name(tag)
        oid = self.refs(ref).get(ref)
        if not oid:
            return None, {}
        result = net.run(net.READ, ["git", "fetch", "--no-tags", self.remote, ref], capture_output=True, text=True)
        if result.returncode or self.git("rev-parse", "FETCH_HEAD").strip() != oid:
            raise Hold("announcement state changed while being read")
        record = json.loads(self.git("show", f"{oid}:state.json"))
        if record.get("state") not in {"pending", "sending", "sent"} or record.get("tag") != tag:
            raise Hold("announcement state is invalid")
        return oid, record

    @staticmethod
    def git(*args, data=None):
        result = subprocess.run(["git", "-c", "user.name=exile-ci", "-c", "user.email=actions@users.noreply.github.com",
                                 "-c", "commit.gpgsign=false", *args], input=data, capture_output=True, text=True)
        if result.returncode:
            raise Hold("announcement state could not be read or written locally")
        return result.stdout

    def replace(self, tag, expected, record):
        ref = STATE_PREFIX + tag_name(tag)
        blob = self.git("hash-object", "-w", "--stdin", data=json.dumps(record)).strip()
        tree = self.git("mktree", data=f"100644 blob {blob}\tstate.json\n").strip()
        parent = ["-p", expected] if expected else []
        commit = self.git("commit-tree", tree, *parent, "-m", f"Telegram state for {tag}").strip()
        result = net.run(net.IDEMPOTENT, ["git", "push", f"--force-with-lease={ref}:{expected or ''}", self.remote,
                                         f"{commit}:{ref}"], capture_output=True, text=True)
        if result.returncode and self.refs(ref).get(ref) != commit:
            return None
        return commit

    def protect(self, tag, pending):
        ref = ATTEMPT_PREFIX + tag_name(tag)
        if ref not in self.refs(ref):
            result = net.run(net.IDEMPOTENT, ["git", "push", f"--force-with-lease={ref}:", self.remote, f"{pending}:{ref}"],
                             capture_output=True, text=True)
            if result.returncode and ref not in self.refs(ref):
                raise Hold("the delivery safety record could not be saved")


def release_json(path):
    repository = os.environ["GITHUB_REPOSITORY"]
    return net.get_json(f"https://api.github.com/repos/{repository}/releases{path}", os.environ.get("GH_TOKEN"))


def release_metadata(tag):
    path = f"/tags/{tag_name(tag)}" if tag else "/latest"
    try:
        return release_json(path)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def intent(tag, pin):
    if not OID.fullmatch(pin):
        raise Hold("invalid server pin for the release")
    return {"tag": tag_name(tag), "server": pin}


def release_asset(release, name):
    return next((asset for asset in release.get("assets", []) if asset.get("name") == name), None)


def enrolled_releases():
    page = 1
    while True:
        releases = release_json(f"?per_page=100&page={page}")
        for release in releases:
            tag = release.get("tag_name", "")
            if (not release.get("draft") and not release.get("prerelease")
                    and TAG.fullmatch(tag) and release_asset(release, INTENT_ASSET)):
                yield release
        if len(releases) < 100:
            return
        page += 1


def enrolled_tags():
    return (release["tag_name"] for release in enrolled_releases())


def restore_pending(ledger, tag, asset, release_id, oid, record):
    payload = net.get_json(asset["browser_download_url"])
    enrollment = intent(tag, payload.get("server", ""))
    if payload != enrollment:
        raise Hold("Telegram enrollment does not match this release")
    if oid:
        if record.get("server") != enrollment["server"] or record.get("release") != release_id:
            raise Hold("Telegram state does not match the published release")
        return oid, record
    if ledger.refs(ATTEMPT_PREFIX + tag):
        raise Hold("delivery state is missing and this release may already have been announced. If the post exists, edit it manually in Telegram")
    record = dict(enrollment, state="pending", release=release_id)
    oid = ledger.replace(tag, None, record)
    if not oid:
        raise Hold("Telegram enrollment could not be restored")
    return oid, record


def website_has(tag):
    page = net.fetch(SITE, timeout=12)
    markers = (b'src="/cabinet/updates/updates.js"', b'id="archive-unavailable"')
    if page.status != 200 or not all(marker in page.body for marker in markers):
        return False
    for source in ("archive.json", "feed.json"):
        try:
            records = net.get_json(SITE + source, timeout=12, delays=())
        except (OSError, ValueError):
            continue
        if not isinstance(records, list):
            continue
        for row in records:
            if (isinstance(row, dict) and row.get("id") == tag and row.get("kind") == "game"
                    and isinstance(row.get("body"), str) and row["body"].strip()):
                try:
                    if parse_time(row["date"]) >= HISTORY_START:
                        return True
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
    return False


def rustore_match(versions, name, code, known_id):
    matches = []
    for version in versions:
        version_id = positive(version.get("versionId"))
        version_name = version.get("versionName")
        status = status_of(version)
        store_code = str(version.get("versionCode"))
        if (not version_id or (known_id and version_id != known_id) or status not in LIVE | IN_REVIEW):
            continue
        if ((store_code == str(code) and version_name == name)
                or (store_code == "-1" and (version_name == name or (not version_name and known_id == version_id)))):
            matches.append((version_id, status))
    return matches[0] if len(matches) == 1 else (None, None)


def confirmed_release(release, tag):
    if not release or release.get("tag_name") != tag or release.get("draft") is not False or release.get("prerelease") is not False:
        raise Hold("stable GitHub release is unavailable")
    if parse_time(release["published_at"]) < HISTORY_START:
        raise Hold("release is outside the public update history")
    release_id = positive(release.get("id"))
    notes = release.get("body")
    if not release_id or not isinstance(notes, str) or not notes.strip():
        raise Hold("release notes are unavailable")
    update = release_asset(release, "update.json")
    if not update:
        raise Hold("manifest for this release is unavailable")
    manifest = net.get_json(update["browser_download_url"])
    code = positive(manifest.get("versionCode"))
    name = tag.removeprefix("v")
    if not code or manifest.get("versionName") != name:
        raise Hold("manifest does not match the release")
    return release_id, notes, name, code


def require_deployed(ledger, tag, pin):
    if not OID.fullmatch(pin):
        raise Hold("invalid server pin for the release")
    refs = (DEPLOY_PREFIX + tag, f"refs/tags/server-deployed/{pin}")
    present = ledger.refs(*refs)
    if not all(ref in present for ref in refs):
        raise Hold("production deployment is not confirmed")


def require_publication(tag, status):
    if status not in LIVE:
        raise Hold("the exact RuStore version is not ACTIVE or PUBLISHED")
    if not website_has(tag):
        raise Hold("the exact release is not available in the public update history")


def important_ready(ledger, versions, tag, pin):
    if not OID.fullmatch(pin):
        raise Hold("invalid server commit for the important news")
    if tag:
        release = release_metadata(tag)
        asset = release_asset(release or {}, INTENT_ASSET)
        if not asset or net.get_json(asset["browser_download_url"]) != intent(tag, pin):
            raise Hold("important news must use the server pinned by this release")
    else:
        for release in enrolled_releases():
            tag = release["tag_name"]
            asset = release_asset(release, INTENT_ASSET)
            if net.get_json(asset["browser_download_url"]) == intent(tag, pin):
                break
        else:
            deployed = f"refs/tags/server-deployed/{pin}"
            if deployed not in ledger.refs(deployed):
                raise Hold("production deployment is not confirmed")
            return
    release_id, _, name, code = confirmed_release(release, tag)
    _, record = ledger.read(tag)
    if record and (record.get("release") != release_id or record.get("server") != pin):
        raise Hold("announcement state does not match this release")
    require_deployed(ledger, tag, pin)
    _, status = rustore_match(versions(), name, code, record.get("rustore"))
    require_publication(tag, status)


def ready(ledger, versions, tag, mode, explicit_number, chat, topic):
    oid, record = ledger.read(tag)
    state = record.get("state")
    saved_number = positive(record.get("message"))
    if mode == "auto":
        if state == "sent":
            return None
        if state == "sending":
            raise Hold("delivery is uncertain and no verified Telegram post was saved. If the post exists, edit it manually in Telegram")
    else:
        if (state != "sent" or not saved_number or record.get("chat") != chat or record.get("topic") != topic
                or type(record.get("chat_id")) is not int or record["chat_id"] >= 0):
            raise Hold("no verified message for this release and Updates topic. If the post exists, edit it manually in Telegram")
        if explicit_number and explicit_number != saved_number:
            raise Hold("Telegram number conflicts with the number stored for this release")
    release = release_metadata(tag)
    if mode == "auto":
        asset = release_asset(release or {}, INTENT_ASSET)
        if not asset:
            return None
    release_id, notes, name, code = confirmed_release(release, tag)
    if mode == "auto":
        oid, record = restore_pending(ledger, tag, asset, release_id, oid, record)
    if record.get("release") != release_id:
        raise Hold("GitHub release identity has changed")
    pin = record.get("server")
    if pin:
        require_deployed(ledger, tag, pin)
    version_id, status = rustore_match(versions(), name, code, record.get("rustore"))
    if not version_id:
        raise Hold("RuStore could not confirm the exact release")
    if record.get("state") == "pending" and status in IN_REVIEW and not record.get("rustore"):
        if not ledger.replace(tag, oid, dict(record, release=release_id, rustore=version_id)):
            raise Hold("announcement state changed while binding the RuStore version")
    require_publication(tag, status)
    return oid, dict(record, rustore=version_id), notes, saved_number


def deliver(ledger, bot, candidate, mode, tag, chat, topic, banner, report):
    oid, record, notes, number = candidate
    text = post.compose(f"Обновление {tag.removeprefix('v')}", notes, SITE + "#" + tag)
    content = {"text": text, "parse_mode": "HTML", "reply_markup": post.keyboard(),
               "link_preview_options": {"url": banner, "prefer_large_media": True, "show_above_text": True}}
    if mode == "auto":
        ledger.protect(tag, oid)
        reservation = dict(record, state="sending", attempt=uuid4().hex)
        oid = ledger.replace(tag, oid, reservation)
        if not oid:
            raise Hold("another run changed the announcement state")
    try:
        if mode == "edit":
            action = post.edit(bot, record["chat_id"], number, content)
        else:
            message = bot.call("sendMessage", chat_id=chat, message_thread_id=topic, **content)
            number = positive(message.get("message_id"))
            telegram_chat = message.get("chat") or {}
            chat_id = telegram_chat.get("id")
            if (not number or telegram_chat.get("username") != chat.removeprefix("@")
                    or type(chat_id) is not int or chat_id >= 0 or message.get("message_thread_id") != topic):
                raise Hold("Telegram response did not verify the message, chat and topic. Delivery is uncertain")
            record = dict(record, chat=chat, chat_id=chat_id, topic=topic)
            action = "posted"
    except post.TelegramRefused as error:
        if mode == "auto":
            if not ledger.replace(tag, oid, dict(record, state="pending")):
                raise Hold("Telegram refused delivery, but the retry could not be recorded") from error
            raise Hold(f"Telegram refused delivery (HTTP {error.code}). Maintenance will retry") from error
        raise Hold(f"Telegram edit failed (HTTP {error.code})") from error
    except (post.TelegramError, OSError, ValueError, KeyError) as error:
        # Details may contain the Bot API URL. Only a safe outcome goes to the public run.
        reason = "Telegram edit failed" if mode == "edit" else "delivery is uncertain and no verified Telegram post was saved. If the post exists, edit it manually in Telegram"
        raise Hold(reason) from error
    report(f"{tag} · Telegram #{number} · {action}")
    saved = {key: value for key, value in record.items() if key != "attempt"}
    if not ledger.replace(tag, oid, dict(saved, state="sent", message=number)):
        raise Hold("the message number was returned, but its verified binding could not be saved")


def report(line, warning=False):
    print(f"::warning::{line}" if warning else line, flush=True)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            print(f"- {line}", file=file)


def versions_on_demand():
    versions = None

    def read():
        nonlocal versions
        if versions is None:
            key_id = os.environ.get("RUSTORE_KEY_ID", "").strip()
            private_key = os.environ.get("RUSTORE_PRIVATE_KEY", "").strip()
            if not key_id or not private_key:
                raise Hold("RuStore access is not configured")
            # RuStore's release CLI writes provider response bodies to its encrypted log.
            with redirect_stdout(StringIO()):
                versions = RuStore(key_id, private_key, post.PACKAGE).versions()
        return versions

    return read


def main(command, *args):
    if command == "intent":
        print(json.dumps(intent(*args)))
        return
    ledger = Ledger()
    if command == "important":
        tag, pin = args
        important_ready(ledger, versions_on_demand(), tag_name(tag) if tag else "", pin)
        return
    if command == "queued":
        return 0 if any(ledger.read(tag)[1].get("state") != "sent" for tag in enrolled_tags()) else 3
    mode, requested_tag = os.environ.get("ANNOUNCEMENT_MODE", ""), os.environ.get("TAG", "")
    if mode in {"", "legacy"}:
        report("Skipped Telegram request without an explicit announcement mode")
        return
    if mode not in {"auto", "edit"} or command not in {"select", "post"}:
        raise Hold("invalid announcement command or mode")
    if command == "post" and not requested_tag:
        raise Hold("expected the tag selected before the banner deployment")
    chat, topic = os.environ["TELEGRAM_CHAT"], int(os.environ["TELEGRAM_TOPIC"])
    number = message_number(os.environ.get("MESSAGE_ID", ""), os.environ.get("MESSAGE_URL", ""), chat, topic)
    if mode == "auto" and number:
        raise Hold("automatic announcement does not accept a message number")
    if requested_tag:
        tags = [tag_name(requested_tag)]
    elif mode == "auto":
        tags = enrolled_tags()
    else:
        tags = [tag_name((release_metadata("") or {}).get("tag_name", ""))]
    versions = versions_on_demand()
    if command == "post":
        token, banner = os.environ["TELEGRAM_BOT_TOKEN"].strip(), os.environ["BANNER_URL"]
        if not token:
            raise Hold("Telegram bot is not configured")
        try:
            post.wait_for_image(banner)
        except (post.TelegramError, OSError) as error:
            raise Hold("banner is not available") from error
    for tag in tags:
        try:
            candidate = ready(ledger, versions, tag, mode, number, chat, topic)
            if candidate is None:
                continue
            if command == "select":
                with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
                    print(f"tag={tag}", file=output)
                    if mode == "auto":
                        print(f"server={candidate[1]['server']}", file=output)
            else:
                deliver(ledger, post.Bot(token), candidate, mode, tag, chat, topic, banner, report)
            return
        except Hold as error:
            report(f"{tag} · {error}", warning=True)
            if mode == "edit" or command == "post":
                return 1
        except Exception as error:
            report(f"{tag} · announcement check failed ({type(error).__name__})", warning=True)
            if mode == "edit" or command == "post":
                return 1


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[1:]))
    except Hold as error:
        report(str(error), warning=True)
        sys.exit(1)
    except Exception as error:
        report(f"announcement failed ({type(error).__name__})", warning=True)
        sys.exit(1)
