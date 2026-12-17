#!/usr/bin/env bash
set -euo pipefail

ci=$(dirname "$0")

key_probe() {
    local prod=${SERVER_URL%/} body state mode=local
    if [[ -z ${REPORTS_RELAY_TOKEN:-} ]]; then
        state='ключ не задан, тест ведёт свою очередь'
    else
        body=$(bash "$ci/retry.sh" read curl -sS --max-time 20 -X POST             -H "Authorization: Bearer $REPORTS_RELAY_TOKEN" -H 'Content-Type: application/json'             -d '{"op":"ISSUE","number":1}' "$prod/api/v1/reports-relay") || body=
        local result
        result=$(jq -r '
            def code: (.error.errorCode // .data.refusal // "");
            if (code | test("^(RQ_002|AUTH_)")) then "denied"
            elif (code | test("^(RQ_|BUG_)")) then "available"
            elif .success == true and .error == null and
                any(.data.issues[]?; .number == 1) then "available"
            else "unavailable" end
        ' <<<"$body" 2>/dev/null) || result=unavailable
        case $result in
            denied)
                state='**бой не принимает ключ** — тест ведёт свою очередь'
                echo "::warning::the prod server does not accept the report relay key"
                ;;
            available)
                mode=shared
                state='бой принимает ключ'
                ;;
            *)
                state='**бой не отвечает** — тест ведёт свою очередь'
                echo "::warning::the prod server does not answer the report relay"
                ;;
        esac
    fi
    printf 'mode=%s\n' "$mode" >> "$GITHUB_OUTPUT"
    printf -- '- релей отчётов: %s\n' "$state" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
}

if [[ ${1:-} == key ]]; then
    key_probe
    exit
fi

if [[ -z ${REPORTS_RELAY_TOKEN:-} || $REPORTS_RELAY_TOKEN == - ]]; then
    echo "::error::Report relay key is missing"
    exit 1
fi

reply=$(mktemp)
trap 'rm -f "$reply"' EXIT
request() {
    bash "$ci/retry.sh" read curl -sS --max-time 35 -o "$reply" -w '%{http_code}' \
        -H "Authorization: Bearer $REPORTS_RELAY_TOKEN" -H 'Content-Type: application/json' \
        --data "$2" "$1/api/v1/reports-relay"
}

origin='^https://[[:alnum:].-]+(:[0-9]+)?$'
changed='{"op":"CHANGED","label":"test","since":"2999-01-01T00:00:00Z"}'

relay_state() {
    local status
    status=$(request "$1" "$changed") || return 1
    case "$status" in
        200)
            jq -se 'length == 1 and (.[0] | .success == true and .error == null and (.data | type == "object") and
                (.data.refusal // "") == "" and (.data.issues // []) == [])' "$reply" >/dev/null 2>&1 || return 1
            echo shared
            ;;
        403|401)
            local code=RQ_001
            if [[ $status == 401 ]]; then code=RQ_002; fi
            jq -se --arg code "$code" 'length == 1 and (.[0] | .success == false and .error.errorCode == $code)' "$reply" >/dev/null 2>&1 || return 1
            if [[ $status == 403 ]]; then echo off; else echo denied; fi
            ;;
        *) return 1 ;;
    esac
}

if [[ ${1:-} == qa-key ]]; then
    prod=${SERVER_URL%/}
    [[ $prod =~ $origin ]] || { echo "::error::Invalid report origin"; exit 1; }
    state=$(relay_state "$prod") || { echo "::error::Inconclusive report relay probe. QA deployment stopped."; exit 1; }
    if [[ $state == shared ]]; then
        echo 'mode=shared' >> "$GITHUB_OUTPUT"
    else
        echo "::warning::Production report relay $state. QA will use its local queue."
        echo 'mode=local' >> "$GITHUB_OUTPUT"
    fi
    exit 0
fi

prod=${1%/}
test_url=${2%/}
checkout=${3:-}
actor=000000000000000000000000
if [[ ! $prod =~ $origin || ! $test_url =~ $origin || ${prod,,} == "${test_url,,}" ]]; then
    echo "::error::Two different HTTPS report stand origins are required"
    exit 1
fi
if [[ ${RELAY_MODE-shared} == local ]]; then
    REPORTS_RELAY_TOKEN=verify-local-queue
    if [[ $(relay_state "$test_url") != off ]]; then
        echo "::error::Local QA report queue could not be confirmed"
        exit 1
    fi
    echo "Local QA report queue confirmed."
    exit 0
fi
[[ ${RELAY_MODE-shared} == shared ]] || { echo "::error::Unknown relay mode"; exit 1; }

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
    status=$(request "$prod" "$changed") || return 1
    [[ $status == 200 ]] && jq -e '.success == true and .error == null and (.data | type == "object") and (.data.refusal // "") == ""' "$reply" >/dev/null
}

probe_local() {
    local stand=$1 url=$2 role payload status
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
            production_is_legacy=true
            message='Only local test moderation was checked. Shared moderation awaits a production server release.'
            echo "::warning::$message"
            echo "- $message" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
            return 0
        fi
        echo "::error::Report moderation on $stand failed for $role (HTTP $status)"
        return 1
    done
    echo "Local moderation on $stand verified for moderators and administrators. Player access rejected."
}

probe_shared() {
    local stand=$1 url=$2 role payload status
    for role in MODERATOR ADMIN USER; do
        payload=$(jq -nc --arg actor "$actor" --arg role "$role" \
            '{op:"MODERATE",moderation:{actor:$actor,role:$role,checkQueue:true}}')
        status=$(request "$url" "$payload") || status=unavailable
        if [[ $status == 200 ]] && jq -e --arg role "$role" '
            .success == true and .error == null and .data.queue == null and
            (if $role == "USER" then .data.refusal == "AUTH_003" and .data.flag != true
             else (.data.refusal // "") == "" and .data.flag == true end)
        ' "$reply" >/dev/null 2>&1; then
            continue
        fi
        echo "::error::Shared report queue from $stand failed for $role (HTTP $status)"
        return 1
    done
    echo "Shared report queue from $stand verified for moderators and administrators. Player access rejected."
}

failed=0
production_is_legacy=false
probe_local test "$test_url" || failed=1
probe_local prod "$prod" || failed=1
if [[ $production_is_legacy == false ]]; then
    probe_shared test "$test_url" || failed=1
    probe_shared prod "$prod" || failed=1
fi
exit "$failed"
