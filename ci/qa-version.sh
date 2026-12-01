#!/usr/bin/env bash
# Test build version: start at the last production release and advance from qa-latest.
# Use the commit count unless the QA planner has allocated a higher unused code.
# Usage: ci/qa-version.sh <client clone> <full client SHA> <output> [versionCode]
set -euo pipefail

here=$(dirname "${BASH_SOURCE[0]}")
. "$here/retry.sh"

clone=$1
sha=$2
out=$3
code=${4:-$(git -C "$clone" rev-list --count "$sha")}
last=$(netcall read gh release list -R "$GITHUB_REPOSITORY" --limit 300 --json tagName --jq '.[].tagName' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -1 || true)
[ -n "$last" ] || { echo "::error::no released version to number the test build from"; exit 1; }
previous=$(netcall read gh release download qa-latest -R "$GITHUB_REPOSITORY" -p update.json -O - 2>/dev/null | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["versionName"])' 2>/dev/null || true)
python3 -I "$here/qa-files.py" version "$last" "$code" "${sha:0:7}" "${previous:--}" - "$out"
echo "code=$code" >> "$out"
