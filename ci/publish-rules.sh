#!/usr/bin/env bash
set -euo pipefail

operation=${1:?expected publish or rollback}
revision=${2:?expected revision}
url=${3:?expected server URL}
bundle=${4:-}
script_dir=$(dirname "$0")

active_revision() {
    bash "$script_dir/retry.sh" read curl -fsS --proto '=https' --max-time 15 -D - -o /dev/null "${url%/}/system/health?rules=1" |
        awk 'tolower($1) == "x-exile-rules-revision:" { sub(/\r$/, "", $2); print $2 }'
}

is_revision() {
    [[ $1 =~ ^([0-9a-f]{64}|bundled)$ ]]
}

read_revision() {
    local found
    found=$(active_revision) || return 1
    is_revision "$found" || return 1
    printf '%s\n' "$found"
}

previous=$(read_revision) || { echo 'Rules runtime is unreachable or missing.' >&2; exit 1; }
is_revision "$revision" || { echo 'Invalid rules revision.' >&2; exit 1; }
case $operation in
    publish)
        [[ $revision =~ ^[0-9a-f]{64}$ && -f $bundle ]]
        bash "$script_dir/vps-ssh.sh" "rules-stage $revision" <"$bundle"
        ;;
    rollback) ;;
    *) exit 2 ;;
esac
if ! bash "$script_dir/vps-ssh.sh" "rules-set $revision" </dev/null; then
    echo 'Activation did not acknowledge; checking the live revision.' >&2
fi
for attempt in 1 2 3; do
    if actual=$(read_revision) && [[ $actual == "$revision" ]]; then
        printf 'Active rules revision: %s (previous: %s)\n' "$revision" "$previous"
        exit 0
    fi
    if [[ $attempt != 3 ]]; then sleep 2; fi
done
if bash "$script_dir/vps-ssh.sh" "rules-set $previous" </dev/null &&
    actual=$(read_revision) && [[ $actual == "$previous" ]]; then
    echo 'Rules revision verification failed. Restored the previous revision.' >&2
else
    echo 'Rules revision verification and restoration both failed.' >&2
fi
exit 1
