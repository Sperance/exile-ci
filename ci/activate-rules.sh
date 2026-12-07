#!/usr/bin/env bash
set -euo pipefail

stage=${1:?expected stage}
[[ -n ${SERVER_URL:-} && -n ${DEPLOY_KEY:-} ]] || { echo "::error::Missing URL or deployment key for $stage"; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
install -m 600 /dev/null "$work/key"
printf '%s\n' "$DEPLOY_KEY" >"$work/key"
unset DEPLOY_KEY
VPS_KEY_FILE=$work/key bash ci/quiet.sh "rules-$stage" bash -c '
  set -o pipefail
  bash ci/publish-rules.sh "$1" "$2" "$3" "$4" | tee "$5"
' _ "$MODE" "$REVISION" "$SERVER_URL" "$RUNNER_TEMP/rules.json" "$work/summary"
cat "$work/summary" >>"$GITHUB_STEP_SUMMARY"
