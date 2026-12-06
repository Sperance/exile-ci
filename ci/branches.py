#!/usr/bin/env python3
"""Чистка влитых черновиков пакетов wip-<id>, веток сессий claude/* и веток dependabot/* (.github/workflows/maintenance.yml, задача branches) в ExileForge, ktor-bestgame и exile-ci.

Имя черновика - строго ^wip-[a-z0-9-]+$, ветки сессии - ^claude/.+$ и ^dependabot/.+$: `wip`, `main`, ветка по умолчанию и прочие рабочие ветки не трогаются никогда, в том числе с force.
Рабочие ветки приватных репозиториев названы в ci/branches.env (CLIENT_BRANCH, SERVER_BRANCH): чистка отказывает им поимённо, а не только потому, что сегодня они совпадают с веткой по умолчанию.
Ночной обход (DRAFTS пуст) берёт все wip-*, claude/* и dependabot/* репозитория. Без force ветка удаляется, только когда все его коммиты вошли в `wip` или в ветку по умолчанию репозитория: `git cherry <ветка> <черновик>`
не оставляет «+» (коммит либо содержится в ветке, либо совпадает с чужим по patch-id - координатор вливает пакеты cherry-pick'ом, sha другие).
Неизвестен ни один поток (в репозитории нет ни `wip`, ни ветки по умолчанию) - сравнивать не с чем, ветка остаётся; состояние прочитать не удалось - тоже остаётся, но это другое.
Ветка с неприземлённой работой удаляется только по явному решению владельца: ручной запуск задачи branches с непустым списком DRAFTS и FORCE=true - решение
назвать ветку; без этого решения ветка остаётся и попадает в сводку прогона вместе со списком неприземлённых коммитов.
Читает голый клон веток (приватные - токеном SOURCE_TOKEN, exile-ci - GITHUB_TOKEN), удаляет Git push с точным lease на проверенный SHA:
EXILEFORGE_TOKEN для ExileForge и ktor-bestgame (нужен Contents: write), GITHUB_TOKEN для exile-ci. Нет токена или SHA изменился - предупреждение
со счётчиком, остальные репозитории идут дальше.

Окружение: DRAFTS - пары `репозиторий:ветка` через пробел (пусто - все wip-*, claude/* и dependabot/* трёх репозиториев), FORCE=true - без проверки влития
(только с явным DRAFTS), SOURCE_TOKEN, EXILEFORGE_TOKEN, GITHUB_TOKEN, GITHUB_STEP_SUMMARY.
В публичный журнал и в сводку прогона - только счётчики; оставленные ветки с их неприземлёнными коммитами пишутся в kept/branches-kept.txt,
который задача запечатывает в артефакт (сводка публичного репозитория видна всем, решение владельца принимается по списку из артефакта).
Использование: ci/branches.py
"""
import base64
import json
import os
import re
import subprocess
import tempfile
import urllib.error

from store_common import fail, say
import net

API = "https://api.github.com"
OWNER = "Sperance"
REPOS = ("ExileForge", "ktor-bestgame", "exile-ci")
PRIVATE = ("ExileForge", "ktor-bestgame")
DRAFT = re.compile(r"^wip-[a-z0-9-]+$")
SESSION = re.compile(r"^claude/.+$")
DEPENDABOT = re.compile(r"^dependabot/.+$")
UPSTREAM = "wip"
BRANCHES_ENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "branches.env")


def working_branches():
    """Рабочие ветки из ci/branches.env: их чистка не трогает никогда, даже с force."""
    names = set()
    try:
        text = open(BRANCHES_ENV, encoding="utf-8").read()
    except OSError:
        return names
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key.endswith("BRANCH") and value:
            names.add(value)
    return names


def read_token(repo):
    return os.environ.get("GITHUB_TOKEN" if repo not in PRIVATE else "SOURCE_TOKEN", "").strip()


def delete_token(repo):
    return os.environ.get("GITHUB_TOKEN" if repo not in PRIVATE else "EXILEFORGE_TOKEN", "").strip()


def api(method, path, token):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    try:
        response = net.fetch(API + path, method=method, headers=headers, timeout=30)
        return response.status, json.loads(response.body) if response.body else None
    except urllib.error.HTTPError as error:
        return error.code, None


def git(directory, *args):
    return subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True)


def mirror(repo, token, directory):
    """Голый клон всех веток репозитория; токен - заголовком одной команды, в конфиг клона не попадает."""
    subprocess.run(["git", "init", "--bare", "--quiet", directory], check=True, capture_output=True)
    url = f"https://github.com/{OWNER}/{repo}.git"
    return remote_git("read", token, directory, "fetch", "--quiet", "--no-tags", url, "+refs/heads/*:refs/heads/*").returncode == 0


def remote_git(mode, token, directory, *args):
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return net.run(mode, ["git", "-C", directory, "-c", f"http.extraheader=AUTHORIZATION: basic {auth}", *args],
                   capture_output=True, text=True)


def delete_checked(repo, token, directory, branch, sha):
    ref = f"refs/heads/{branch}"
    url = f"https://github.com/{OWNER}/{repo}.git"
    return remote_git("once", token, directory, "push", "--porcelain", f"--force-with-lease={ref}:{sha}", url, f":{ref}")


def unlanded(directory, draft, upstreams):
    """Неприземлённые коммиты черновика: те, которых нет ни в одной из веток (содержится или совпадает по patch-id).
    `git cherry` печатает «+» для коммита, которого нет в ветке; остаток считается по пересечению ответов всех веток -
    часть пакета могла уйти в wip, часть - в основную ветку. Merge проверяется по достижимости SHA,
    поскольку git cherry пропускает внесённые при слиянии изменения. Ошибка git - None."""
    left = None
    for upstream in upstreams:
        out = git(directory, "cherry", "-v", upstream, draft)
        if out.returncode != 0:
            return None
        merges = git(directory, "log", "--merges", "--format=%H %s", f"{upstream}..{draft}")
        if merges.returncode != 0:
            return None
        plus = {}
        for line in merges.stdout.splitlines():
            sha, _, subject = line.partition(" ")
            plus[sha] = subject
        for line in out.stdout.splitlines():
            if line.startswith("+"):
                parts = line.split(maxsplit=2)
                plus[parts[1]] = parts[2] if len(parts) > 2 else ""
        left = plus if left is None else {sha: plus[sha] for sha in left if sha in plus}
    return left or {}


def sweepable(branch):
    return bool(DRAFT.match(branch) or SESSION.match(branch) or DEPENDABOT.match(branch))


def parse_drafts(text):
    pairs = []
    for item in text.split():
        repo, _, branch = item.partition(":")
        if repo not in REPOS or not branch:
            fail("drafts: an item is not <ExileForge|ktor-bestgame|exile-ci>:<branch>")
        pairs.append((repo, branch))
    return pairs


def main():
    force = os.environ.get("FORCE", "").strip().lower() == "true"
    explicit = parse_drafts(os.environ.get("DRAFTS", ""))
    if force and not explicit:
        fail("force needs an explicit drafts list")
    counts = {repo: {"deleted": 0, "kept": 0, "refused": 0} for repo in REPOS}
    kept = {repo: [] for repo in REPOS}
    for repo in REPOS:
        wanted = [branch for r, branch in explicit if r == repo]
        if explicit and not wanted:
            continue
        sweep(repo, wanted, force, counts[repo], kept[repo])
    lines = [f"{repo}: deleted {c['deleted']}, kept (not integrated) {c['kept']}, refused {c['refused']}" for repo, c in counts.items()]
    kept_total = sum(len(branches) for branches in kept.values())
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write("### Branch drafts and session branches\n" + "\n".join(f"- {line}" for line in lines) + "\n")
            if kept_total:
                file.write(f"- kept branches with unlanded work: {kept_total}, the list is in the sealed artifact `branches-log`\n")
    if kept_total:
        os.makedirs("kept", exist_ok=True)
        with open("kept/branches-kept.txt", "w", encoding="utf-8") as file:
            for repo, branches in kept.items():
                for branch, commits in branches:
                    file.write(f"{repo}: {branch} keeps {len(commits)} unlanded commit(s)\n")
                    for sha, subject in commits.items():
                        file.write(f"  {sha[:12]} {subject}\n")


def sweep(repo, wanted, force, count, kept):
    name = repo
    read, write = read_token(repo), delete_token(repo)
    if not read:
        say(f"::warning::{name}: no read token, repository skipped")
        count["refused"] += len(wanted)
        return
    default = None
    status, body = api("GET", f"/repos/{OWNER}/{repo}", read)
    if status == 200:
        default = body["default_branch"]
    else:
        say(f"::warning::{name}: default branch unreadable (HTTP {status}), repository skipped")
        return
    with tempfile.TemporaryDirectory() as directory:
        if not mirror(repo, read, directory):
            say(f"::warning::{name}: clone failed, repository skipped")
            return
        heads = dict(line.split() for line in git(
            directory, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads"
        ).stdout.splitlines())
        candidates = wanted or [h for h in heads if h.startswith("wip-") or h.startswith("claude/") or h.startswith("dependabot/")]
        upstreams = [u for u in dict.fromkeys([UPSTREAM, default]) if u in heads]
        protected = {default} | working_branches()
        for branch in candidates:
            if not sweepable(branch):
                count["refused"] += 1
                say(f"::warning::{name}: a name outside wip-<id>, claude/* and dependabot/* refused")
                continue
            if branch in protected:
                count["refused"] += 1
                say(f"::warning::{name}: the working branch is never deleted")
                continue
            if branch not in heads:
                say(f"{name}: a requested draft is already gone")
                continue
            sha = heads[branch]
            if not force:
                if not upstreams:
                    count["kept"] += 1
                    say(f"::warning::{name}: no upstream branch is known ({UPSTREAM} and the default branch are absent), the branch is kept")
                    continue
                left = unlanded(directory, sha, upstreams)
                if left is None:
                    count["kept"] += 1
                    say(f"::warning::{name}: the merged state of a branch could not be read, the branch is kept")
                    continue
                if left:
                    count["kept"] += 1
                    kept.append((branch, left))
                    continue
            if not write:
                count["refused"] += 1
                say(f"::warning::{name}: no token with Contents: write, draft not deleted")
                continue
            done = delete_checked(repo, write, directory, branch, sha)
            if done.returncode == 0:
                count["deleted"] += 1
            else:
                count["refused"] += 1
                if "stale info" in done.stdout:
                    say(f"::warning::{name}: the draft moved after verification and was kept")
                else:
                    say(f"::warning::{name}: Git refused the checked deletion; check the ref and Contents: write permission")
    say(f"{name}: deleted {count['deleted']}, kept {count['kept']}, refused {count['refused']}")


if __name__ == "__main__":
    main()
