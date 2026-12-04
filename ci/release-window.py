#!/usr/bin/env python3
"""Change store holds on an isolated test copy of the live build, then verify its export."""
import copy
import gzip
import json
import os
import sys
import time
import urllib.error
import uuid
from pathlib import Path

import net


FIELDS = ("playHours", "rustoreHours")
RULES = "rules.json"
TITLE = "Release window: 24 hours after full store rollout"
BALANCE = "/api/v1/admin/balance"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def snapshot(path):
    with gzip.open(path, "rt", encoding="utf-8") as source:
        return json.load(source)


def transfer(root, action, body=b""):
    key = uuid.uuid4().hex
    request = root / "request" / (key + "." + action)
    request.parent.mkdir(exist_ok=True)
    staging = request.with_suffix(".part")
    staging.write_bytes(body)
    staging.replace(request)
    reply = root / "reply" / (key + ".result")
    for _ in range(60):
        if reply.exists():
            state, _, message = reply.read_text(encoding="utf-8").partition("\n")
            require(state == "ok", f"Local {action} refused: {message.strip()}")
            return reply.with_suffix(".file")
        time.sleep(2)
    raise TimeoutError(f"Local {action} timed out")


class TestServer:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{int(port)}"
        self.headers = {}

    def request(self, path, body=None, method=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {"Accept": "application/json", "Content-Type": "application/json", **self.headers}
        method = method or ("GET" if body is None else "POST")
        try:
            response = net.fetch(self.base + path, method=method, data=data, headers=headers, timeout=100, delays=())
            result = json.loads(response.body)
        except urllib.error.HTTPError as error:
            raise ValueError(f"Local request {path}: HTTP {error.code}, {error.read(512).decode(errors='replace')}") from error
        if path.startswith("/api/"):
            require(result.get("success"), f"Local request failed: {path}")
            return result["data"]
        return result


def update(server, revision, original):
    server.headers["X-Api-Revision"] = str(revision)
    login = {"login": "admin", "password": os.environ["WINDOW_LOCAL_ADMIN"], "hardwareId": "release-window-copy", "model": "balance-panel"}
    token = server.request("/api/v1/user/login", login)["token"]
    server.headers["Authorization"] = f"Bearer {token}"
    draft = server.request(BALANCE + "/drafts", {"title": TITLE})
    edits = [dict(file=RULES, entityId="release", path="/" + field,
                  old=original["release"][field], new=24, reason=TITLE) for field in FIELDS]
    draft = server.request(BALANCE + "/drafts/" + draft["id"],
                           {"version": draft["version"], "title": TITLE, "edits": edits, "comments": []}, "PUT")
    saved = server.request(BALANCE + "/snapshots", {"draftId": draft["id"], "version": draft["version"], "title": TITLE})
    preflight = server.request(BALANCE + "/preflight/snapshots/" + saved["id"])
    require(not preflight["blocks"] and preflight["total"] == len(FIELDS), "Local balance preflight refused the change")
    server.request(BALANCE + "/snapshots/" + saved["id"] + "/publish", {"notes": TITLE})


def prepare(root, incoming, outgoing, commit, port):
    server = TestServer(port)
    manifest = server.request("/static/index.json")
    base = snapshot(incoming)
    require(base["origin"] == "prod" and base["serverCommit"] == manifest["commit"] == commit,
            "The isolated build and production snapshot must match the live commit")
    transfer(root, "import", incoming.read_bytes())
    original = server.request("/content/" + RULES)
    require(all(original["release"][field] == 168 for field in FIELDS), "Production store holds differ from the expected 168 hours")
    update(server, manifest["revision"], original)
    approved = copy.deepcopy(original)
    for field in FIELDS:
        approved["release"][field] = 24

    prepared = transfer(root, "export")
    changed = snapshot(prepared)
    require(changed["origin"] == "test" and changed["baseWorldHash"] == base["worldHash"], "The export lost the exact production base")
    for field in ("serverCommit", "seedHash", "contentSchema", "rulesVersion"):
        require(changed[field] == base[field], f"The export changed {field}")
    require({k: v for k, v in changed["changed"].items() if k != RULES} ==
            {k: v for k, v in base["changed"].items() if k != RULES}, "The export changed other content files")
    text_key = lambda text: (text["language"], text["key"])
    require(sorted(base["texts"], key=text_key) == sorted(changed["texts"], key=text_key), "The export changed client texts")
    require(json.loads(changed["changed"][RULES]["text"]) == approved, "The export changed rules other than the two store holds")
    outgoing.write_bytes(prepared.read_bytes())
    print("Isolated copy passed release preflight. Export contains only Play and RuStore holds: 168 -> 24 hours.")


if __name__ == "__main__":
    root, incoming, outgoing, commit, port = sys.argv[1:]
    prepare(Path(root), Path(incoming), Path(outgoing), commit, port)
