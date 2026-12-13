#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$here/retry.sh"

qa_tags() {
    netcall read gh api --paginate "repos/$1/releases?per_page=100" \
        --jq '.[] | select(.prerelease and (.draft | not) and (.tag_name | test("^qa-[0-9]+$"))) | .tag_name' | sort -t- -k2,2n
}

raw_qa_tags() {
    netcall read gh api --paginate "repos/$1/git/matching-refs/tags/qa-" \
        --jq '.[] | .ref | select(test("^refs/tags/qa-[0-9]+$")) | sub("^refs/tags/"; "")'
}

private_tag_target() {
    netcall read gh api "repos/$CLIENT_REPO/git/matching-refs/tags/$1" \
        --jq ".[] | select(.ref == \"refs/tags/$1\") | [.object.type, .object.sha] | @tsv"
}

confirm() {
    local client=$1 server=$2 work=$3 tag digest expected
    [[ $client =~ ^[0-9a-f]{40}$ && $server =~ ^[0-9a-f]{40}$ ]] || return 1
    bash "$here/test-stand.sh" fetch "$work/stand.json" >&2 || return 1
    bash "$here/test-stand.sh" live "$work/live.json" || return 1
    tag=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["qa"])' "$work/stand.json") || return 1
    [[ $tag =~ ^qa-[0-9]+$ ]] || return 1
    netcall read gh release download "$tag" -R "$GITHUB_REPOSITORY" -p update.json -O "$work/update.json" --clobber >/dev/null || return 1
    python3 -I "$here/qa-identity.py" live "$work" "$client" "$server" "$tag" || return 1
    digest=$(netcall read gh api "repos/$GITHUB_REPOSITORY/releases/tags/$tag" --jq '
        select(.prerelease and (.draft | not))
        | .assets[] | select(.name == "ExileForge-qa.apk") | .digest // "missing"') || return 1
    [[ -n $digest ]] || return 1
    if [[ $digest == missing ]]; then
        netcall read gh release download "$tag" -R "$GITHUB_REPOSITORY" -p ExileForge-qa.apk -O "$work/qa.apk" --clobber >/dev/null || return 1
        digest=sha256:$(sha256sum "$work/qa.apk" | cut -d' ' -f1)
    fi
    expected=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["sha256"])' "$work/update.json")
    [[ $digest == "sha256:$expected" ]] || return 1
    printf '%s\n' "$tag"
}

operation=$1
case $operation in
    minor-behind)
        work=$(mktemp -d)
        trap 'rm -rf "$work"' EXIT
        netcall read gh release download qa-latest -R "$GITHUB_REPOSITORY" -p update.json -O "$work/update.json" --clobber
        python3 -I "$here/qa-files.py" minor-behind "$2" "$work/update.json"
        ;;
    confirm)
        work=$(mktemp -d)
        trap 'rm -rf "$work"' EXIT
        confirm "$2" "$3" "$work"
        ;;
    available)
        [[ $2 =~ ^qa-[0-9]+$ ]] || exit 1
        tags=$(qa_tags "$GITHUB_REPOSITORY")
        refs=$(raw_qa_tags "$GITHUB_REPOSITORY")
        latest=$(printf '%s\n%s\n' "$tags" "$refs" | sort -t- -k2,2n | tail -n 1)
        if [[ -n $latest ]] && (( 10#${2#qa-} <= 10#${latest#qa-} )); then
            echo "::error::QA number $2 is no longer available (latest is $latest); run Check wip again for a new build number"
            exit 1
        fi
        ;;
    private-tag)
        tag=$2 sha=$3
        [[ $tag =~ ^qa-[0-9]+$ && $sha =~ ^[0-9a-f]{40}$ ]] || exit 1
        target=$(private_tag_target "$tag")
        if [[ -z $target ]]; then
            netcall once gh api -X POST "repos/$CLIENT_REPO/git/refs" -f ref="refs/tags/$tag" -f sha="$sha" --silent >/dev/null 2>&1 || :
            target=$(private_tag_target "$tag")
        fi
        if [[ $target != $'commit\t'"$sha" ]]; then
            echo "::error::private $tag does not point at the selected client commit; retry with a new QA number" >&2
            exit 1
        fi
        ;;
    plan)
        clone=$2 client=$3 server=$4 mode=$5 out=$6
        work=$(mktemp -d)
        trap 'rm -rf "$work"' EXIT
        catchup=false
        if [[ $mode == push && ${GITHUB_EVENT_NAME:-} == workflow_dispatch ]]; then
            subject=$(git -C "$clone" log -1 --format=%s "$client")
            if [[ $subject =~ ^feat:\ release\ ([0-9]+\.[0-9]+\.0)$ ]]; then
                release="v${BASH_REMATCH[1]}"
                published=$(netcall read gh release view "$release" -R "$GITHUB_REPOSITORY" --json isDraft --jq .isDraft)
                if [[ $published == false ]]; then
                    catchup=$(bash "$here/qa-target.sh" minor-behind "$release")
                fi
            fi
        fi
        if [[ $catchup != true ]] && tag=$(confirm "$client" "$server" "$work"); then
            printf 'build=false\nstate=already-live\nreason=The exact pair and published APK (%s) were verified.\n' "$tag" >> "$out"
            exit 0
        fi
        tags=$(qa_tags "$GITHUB_REPOSITORY")
        # A working-branch push may reuse a deployed build after documents-only changes.
        if [[ $mode == push && $catchup != true ]]; then
            latest=$(tail -n 1 <<< "$tags")
            previous=
            if [[ -n $latest ]]; then
                body=$(netcall read gh release view "$latest" -R "$GITHUB_REPOSITORY" --json body --jq .body)
                sha=$(sed -n -E 's/.*commit ([0-9a-f]{7,40}).*/\1/p; s/.*\+([0-9a-f]{7}) .*/\1/p' <<< "$body" | head -n 1)
                if [[ -n $sha ]]; then
                    previous=$(git -C "$clone" rev-parse --verify --quiet "$sha^{commit}") || previous=
                fi
            fi
            unchanged=false
            if [[ -z $previous ]]; then
                [[ ${CODE_CHANGED:-true} != true ]] && unchanged=true
            elif [[ $previous != "$client" ]] && [[ $(python3 -I "$here/test-stand.py" code-changed "$clone" "$previous" "$client") == false ]]; then
                unchanged=true
            fi
            if [[ $unchanged == true ]]; then
                printf 'build=false\nstate=skipped\nreason=The working push only changes files outside the QA build.\n' >> "$out"
                exit 0
            fi
        fi
        private=$(GH_TOKEN="$TOKEN" qa_tags "$CLIENT_REPO")
        public_refs=$(raw_qa_tags "$GITHUB_REPOSITORY")
        private_refs=$(GH_TOKEN="$TOKEN" raw_qa_tags "$CLIENT_REPO")
        last=$(printf '%s\n' "$tags" "$private" "$public_refs" "$private_refs" | sort -t- -k2,2n | tail -n 1)
        code=$(git -C "$clone" rev-list --count "$client")
        if [[ -n $last ]] && (( code <= 10#${last#qa-} )); then
            code=$(( 10#${last#qa-} + 1 ))
            echo "QA number advanced to $code because $last already exists"
        fi
        bash "$here/qa-version.sh" "$clone" "$client" "$out" "$code"
        printf 'build=true\nstate=build\nreason=A new APK and test deployment are required.\n' >> "$out"
        ;;
    *) echo "::error::unknown QA target operation"; exit 1 ;;
esac
