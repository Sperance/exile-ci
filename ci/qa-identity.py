import hashlib
import json
import re
import sys
from pathlib import Path


def manifest_matches(apk, client, server, tag):
    return (
        apk.get("sourceCommit") == client
        and apk.get("serverCommit") == server
        and apk.get("apk") == "ExileForge-qa.apk"
        and str(apk.get("versionCode")) == tag.removeprefix("qa-")
        and re.fullmatch(r"[0-9a-f]{64}", str(apk.get("sha256"))) is not None
    )


def live_matches(stand, live, client, server, tag):
    return (
        stand.get("client") == client
        and stand.get("server") == server
        and stand.get("qa") == tag
        and re.fullmatch(r"[0-9a-f]{40}", str(stand.get("image"))) is not None
        and live.get("commit") == stand["image"]
    )


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    return data


def main(mode, directory, client, server, tag):
    work = Path(directory)
    try:
        manifest = read_json(work / "update.json")
        if not manifest_matches(manifest, client, server, tag):
            return 1
        if mode == "live":
            stand = read_json(work / "stand.json")
            live = read_json(work / "live.json")
            return 0 if live_matches(stand, live, client, server, tag) else 1
        if mode == "archive":
            with (work / "ExileForge-qa.apk").open("rb") as apk:
                digest = hashlib.file_digest(apk, "sha256").hexdigest()
            if digest == manifest["sha256"]:
                return 0
    except (OSError, ValueError):
        pass
    return 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
