#!/usr/bin/env python3
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

INDEX_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*(.+?)\s*\|\s*$")
SHA = re.compile(r"[0-9a-f]{40}")
MAX_BYTES = 8 * 1024 * 1024


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args]).decode("utf-8")


def index(repo, revision):
    entries = {}
    for line in git(repo, "show", f"{revision}:RULES.md").splitlines():
        row = INDEX_ROW.fullmatch(line.strip())
        if row is not None:
            path, summary = row.groups()
            if path in entries:
                raise ValueError(f"duplicate rules index path: {path}")
            entries[path] = summary
    return entries


def rule_files(repo, revision, roots):
    entries = index(repo, revision)
    paths = git(repo, "ls-tree", "-r", "-z", "--name-only", revision, "--", *roots.values()).split("\0")
    sources = {path: next(scope for scope, root in roots.items() if path.startswith(root)) for path in paths if path.endswith(".md")}
    if set(sources.values()) != set(roots):
        raise ValueError("a rule scope is empty")
    missing = [path for path in entries if path.startswith(tuple(roots.values())) and path not in sources]
    if missing:
        raise ValueError(f"indexed rules file missing: {missing[0]}")
    ordered = [path for path in entries if path in sources]
    ordered.extend(sorted(sources.keys() - entries.keys()))
    for path in ordered:
        if any(part in {"", ".", ".."} for part in path.split("/")) or "\\" in path:
            raise ValueError("invalid rule path")
        changed, digest = git(repo, "log", "-1", "--format=%ct %H", revision, "--", path).split()
        content = git(repo, "show", f"{revision}:{path}")
        yield {
            "scope": sources[path],
            "path": path,
            "text": content,
            "essence": entries.get(path, ""),
            "changedAt": int(changed) * 1000,
            "hash": digest,
        }


def main():
    parser = argparse.ArgumentParser(description="Build a versioned panel rules snapshot from two immutable Git revisions.")
    parser.add_argument("server_repo")
    parser.add_argument("server_sha")
    parser.add_argument("client_repo")
    parser.add_argument("client_sha")
    parser.add_argument("output", type=Path)
    parser.add_argument("--published-at", type=int, required=True)
    args = parser.parse_args()
    if not all(SHA.fullmatch(sha) for sha in (args.server_sha, args.client_sha)):
        parser.error("source revisions must be full Git SHAs")
    if args.published_at < 1:
        parser.error("publication time must be a positive Unix timestamp in milliseconds")
    server = rule_files(args.server_repo, args.server_sha, {"common": "rules-md/common/", "server": "rules-md/server/"})
    client = rule_files(args.client_repo, args.client_sha, {"client": "rules-md/"})
    snapshot = {
        "format": 1,
        "publishedAt": args.published_at,
        "server": args.server_sha,
        "client": args.client_sha,
        "files": [*server, *client],
    }
    data = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_BYTES:
        parser.error("rules snapshot exceeds the runtime size limit")
    args.output.write_bytes(data)
    print(hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
