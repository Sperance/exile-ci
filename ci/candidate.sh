#!/usr/bin/env bash
set -euo pipefail

here=$(dirname "${BASH_SOURCE[0]}")
. "$here/branches.env"
. "$here/retry.sh"

fail() { echo "::error::$*" >&2; exit 1; }
is_sha() { [[ $1 =~ ^[0-9a-f]{40}$ ]]; }
is_draft() { [[ $1 =~ ^wip-[a-z0-9-]+$ ]]; }

head_of() {
    local head
    head=$(GH_TOKEN="$TOKEN" netcall read gh api "repos/$1/git/ref/heads/$2" --jq .object.sha) ||
        fail "could not read the approved $3 ref"
    is_sha "$head" || fail "the approved $3 ref did not resolve to a commit"
    printf '%s\n' "$head"
}

verify_head() {
    is_sha "$3" || fail "invalid $4 candidate SHA"
    local head
    head=$(head_of "$1" "$2" "$4") || exit 1
    [[ $head == "$3" ]] || fail "the approved $4 ref moved: expected ${3:0:12}, now ${head:0:12}"
}

client_repo=Sperance/ExileForge
server_repo=Sperance/ktor-bestgame

case $1 in
    resolve)
        client_ref=$2 server_ref=$3 client=$4 server=$5
        if [[ -n $client_ref || -n $server_ref ]]; then
            is_draft "$client_ref" && is_draft "$server_ref" && is_sha "$client" && is_sha "$server" ||
                fail "named candidates require both wip-<id> refs and both full SHAs"
        else
            client_ref=$WIP_BRANCH server_ref=$WIP_BRANCH
        fi
        client=${client:-$(head_of "$client_repo" "$client_ref" client)}
        server=${server:-$(head_of "$server_repo" "$server_ref" server)}
        verify_head "$client_repo" "$client_ref" "$client" client
        verify_head "$server_repo" "$server_ref" "$server" server
        bash "$here/quiet.sh" clone-client bash "$here/retry.sh" read git clone --quiet --filter=blob:none --no-checkout --single-branch --branch "$client_ref" "https://x-access-token:$TOKEN@github.com/$client_repo.git" "$6"
        [[ $(git -C "$6" rev-parse HEAD) == "$client" ]] || fail "the approved client ref moved during checkout"
        pin=$(git -C "$6" ls-tree "$client" backend | awk '$1 == "160000" {print $3}')
        [[ $pin == "$server" ]] || fail "the client gitlink must match the approved server SHA ${server:0:12}"
        printf 'client=%s\nserver=%s\nclient_ref=%s\nserver_ref=%s\n' "$client" "$server" "$client_ref" "$server_ref" >> "$GITHUB_OUTPUT"
        echo "check pair: client $client, pinned server $server"
        ;;
    verify)
        [[ $2 == "$CLIENT_BRANCH" || $2 == "$WIP_BRANCH" ]] || is_draft "$2" || fail "invalid client candidate ref"
        verify_head "$client_repo" "$2" "$4" client
        if [[ -n $3 ]]; then
            [[ $3 == "$WIP_BRANCH" ]] || is_draft "$3" || fail "invalid server candidate ref"
            verify_head "$server_repo" "$3" "$5" server
        fi
        ;;
    verify-qa)
        if [[ -n $2 ]]; then
            [[ $2 == *:* && ${2#*:} != *:* ]] || fail "invalid approved QA refs"
            client_ref=${2%%:*} server_ref=${2#*:}
            [[ $client_ref == "$CLIENT_BRANCH" || -n $server_ref ]] || fail "the candidate QA deployment requires both approved refs"
            bash "$here/candidate.sh" verify "$client_ref" "$server_ref" "$3" "$4"
        else
            # A deployment already queued by the previous workflow can finish on its original allowed refs.
            is_sha "$3" || fail "invalid QA client SHA"
            is_sha "$4" || fail "invalid QA server SHA"
            working=$(head_of "$client_repo" "$CLIENT_BRANCH" client) || exit 1
            wip=$(head_of "$client_repo" "$WIP_BRANCH" client 2>/dev/null) || wip=""
            [[ $3 == "$working" || $3 == "$wip" ]] || fail "the previous QA client ref moved"
            pin=$(GH_TOKEN="$TOKEN" netcall read gh api "repos/$client_repo/git/trees/$3" \
                --jq '.tree[] | select(.path == "backend" and .mode == "160000" and .type == "commit") | .sha') ||
                fail "could not read the previous QA client gitlink"
            [[ $pin == "$4" ]] || fail "the previous QA client gitlink does not match the requested server"
        fi
        ;;
    working-server)
        is_sha "$2" || fail "invalid production server SHA"
        default=$(GH_TOKEN="$TOKEN" netcall read gh api "repos/$server_repo" --jq .default_branch)
        [[ $default == "$SERVER_BRANCH" ]] || fail "the GitHub default server branch differs from ci/branches.env"
        clone=$(mktemp -d)
        trap 'rm -rf "$clone"' EXIT
        bash "$here/quiet.sh" clone-working-server bash "$here/retry.sh" read git clone --quiet --filter=blob:none --no-checkout --single-branch --branch "$default" "https://x-access-token:$TOKEN@github.com/$server_repo.git" "$clone"
        git -C "$clone" merge-base --is-ancestor "$2" HEAD 2>/dev/null ||
            fail "server ${2:0:12} is outside the default working branch history; promote the checked candidate before release"
        ;;
    *) fail "unknown candidate operation" ;;
esac
