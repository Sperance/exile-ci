#!/usr/bin/env bash
# Ключ включает зафиксированные действия, код job и фактический образ раннера.
set -euo pipefail
gate=$1
sha=$2
tools=$3
[[ $sha =~ ^[0-9a-f]{40}$ && -n $tools && -n ${ImageVersion:-} ]] || exit 1
case $gate in
    app) workflow=client; files=(ci/build-tasks.env) ;;
    image) workflow=server; files=(ci/pin-image-base.py) ;;
    *) exit 2 ;;
esac
files+=(".github/workflows/$workflow.yml" .github/actions/source .github/actions/free-disk ci/reuse-key.sh ci/quiet.sh ci/crypt.sh ci/retry.sh)
hash=$({
    printf '%s\0' "$gate" "$sha" "$tools" "$ImageVersion" "${RUNNER_ARCH:?}"
    git ls-tree -z HEAD -- "${files[@]}"
} | sha256sum)
printf 'verified-%s-%s\n' "$gate" "${hash%% *}"
