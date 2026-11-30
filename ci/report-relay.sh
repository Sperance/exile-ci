#!/usr/bin/env bash
set -euo pipefail

ci=$(dirname "$0")
server=${1%/}
token=${REPORTS_RELAY_TOKEN:-}
if [[ -z $token || $token == - ]]; then
    echo missing-key
    exit 0
fi
if [[ -z $server ]]; then
    echo unavailable
    exit 0
fi

reply=$(mktemp)
trap 'rm -f "$reply"' EXIT
# CHANGED authenticates before reading. The future cursor keeps the response empty.
if ! status=$(bash "$ci/retry.sh" read curl -sS --max-time 15 -o "$reply" -w '%{http_code}' \
    -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
    --data '{"op":"CHANGED","label":"test","since":"2999-01-01T00:00:00Z"}' "$server/api/v1/reports-relay"); then
    echo unavailable
elif [[ $status == 200 ]] && jq -e '.success == true and (.data | type == "object") and .error == null' "$reply" >/dev/null 2>&1; then
    echo ready
elif [[ $status == 403 ]] && jq -e '.success == false and .error.errorCode == "RQ_001"' "$reply" >/dev/null 2>&1; then
    echo off
elif [[ $status == 401 ]] && jq -e '.success == false and .error.errorCode == "RQ_002"' "$reply" >/dev/null 2>&1; then
    echo rejected
else
    echo unavailable
fi
