#!/usr/bin/env bash
set -euo pipefail

ci=$(dirname "$0")
prod=${1%/}
test_url=${2%/}
checkout=${3:-}
origin='^https://[[:alnum:].-]+(:[0-9]+)?$'
if [[ ! $prod =~ $origin || ! $test_url =~ $origin || ${prod,,} == "${test_url,,}" ]]; then
    echo "::error::Two different HTTPS report stand origins are required"
    exit 1
fi
if [[ -z ${REPORTS_RELAY_TOKEN:-} || $REPORTS_RELAY_TOKEN == - ]]; then
    echo "::error::Report relay key is missing"
    exit 1
fi

reply=$(mktemp)
trap 'rm -f "$reply"' EXIT
request() {
    bash "$ci/retry.sh" read curl -sS --max-time 20 -o "$reply" -w '%{http_code}' \
        -H "Authorization: Bearer $REPORTS_RELAY_TOKEN" -H 'Content-Type: application/json' \
        --data "$2" "$1/api/v1/reports-relay"
}

legacy_prod() {
    local manifest sha wire moderation status
    [[ -n $checkout ]] || return 1
    manifest=$(bash "$ci/retry.sh" read curl -fsS --max-time 15 "$prod/static/index.json") || return 1
    sha=$(jq -er '.commit | select(type == "string" and test("^[0-9a-f]{40}$"))' <<<"$manifest") || return 1
    wire=src/main/kotlin/ru/descend/exileforge/features/data/bugReport/RelayWire.kt
    moderation=src/main/kotlin/ru/descend/exileforge/features/logic/feedback/ReportModeration.kt
    local files
    files=$(git -C "$checkout" ls-tree -r --name-only "$sha" -- "$wire" "$moderation") || return 1
    [[ $files == "$wire" ]] || return 1
    status=$(request "$prod" '{"op":"CHANGED","label":"test","since":"2999-01-01T00:00:00Z"}') || return 1
    [[ $status == 200 ]] && jq -e '.success == true and .error == null and (.data | type == "object") and (.data.refusal // "") == ""' "$reply" >/dev/null
}

probe() {
    local stand=$1 url=$2 actor=000000000000000000000000 role payload status
    for role in MODERATOR ADMIN USER; do
        payload=$(jq -nc --arg actor "$actor" --arg role "$role" \
            '{op:"MODERATE",moderation:{actor:$actor,role:$role,query:{author:$actor,limit:0,counts:true}}}')
        status=$(request "$url" "$payload") || status=unavailable
        if [[ $status == 200 && $role == USER ]] && jq -e '
            .success == true and .error == null and .data.refusal == "AUTH_003" and .data.queue == null
        ' "$reply" >/dev/null 2>&1; then
            continue
        fi
        if [[ $status == 200 && $role != USER ]] && jq -e '
            .success == true and .error == null and (.data.refusal // "") == "" and
            (.data.queue.counts | type == "object") and (.data.queue.page.items // []) == []
        ' "$reply" >/dev/null 2>&1; then
            continue
        fi
        if [[ $stand == prod && $role == MODERATOR && $status == 400 ]] &&
            jq -e '.success == false and .error.errorCode == "SP_100"' "$reply" >/dev/null 2>&1 && legacy_prod; then
            message='Test moderation needs a production server release. The deployed production revision predates shared moderation.'
            echo "::warning::$message"
            echo "- $message" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
            return 0
        fi
        echo "::error::Report moderation on $stand failed for $role (HTTP $status)"
        return 1
    done
    echo "Report moderation on $stand verified for moderators and administrators. Player access rejected."
}

failed=0
probe test "$test_url" || failed=1
probe prod "$prod" || failed=1
exit "$failed"
