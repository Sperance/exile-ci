#!/usr/bin/env bash
# Exit 0 only when both exact commits are available, baseline is an ancestor,
# and no Android gate paths differ. Any error or difference requires the gate.
set -euo pipefail
git merge-base --is-ancestor "$1" "$2"
git diff --quiet --no-renames "$1" "$2" -- ui-kit scripts/check-kit.py scripts/test-kit.py ':(glob)**/src/testUiTest/**' ':(glob)**/src/androidTest/**'
