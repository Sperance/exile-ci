#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
changed=true
if bash "$here/test-stand.sh" fetch "$work/stand.json" >/dev/null &&
    tag=$(jq -er '.qa | select(test("^qa-[0-9]+$"))' "$work/stand.json") &&
    bash "$here/retry.sh" read gh release download "$tag" -R "$GITHUB_REPOSITORY" -p update.json -O "$work/update.json" --clobber &&
    base=$(python3 -I - "$here" "$work" <<'PY'
import json
import re
import runpy
import sys
from pathlib import Path

ci, work = map(Path, sys.argv[1:])
matches = runpy.run_path(str(ci / "qa-identity.py"))["manifest_matches"]
stand = json.loads((work / "stand.json").read_text())
apk = json.loads((work / "update.json").read_text())
client = stand["client"]
if not re.fullmatch("[0-9a-f]{40}", client) or not matches(apk, client, stand["server"], stand["qa"]):
    sys.exit(1)
print(client)
PY
    ) && git cat-file -e "$base^{commit}" 2>/dev/null &&
    git diff --quiet "$base" "$1" -- ui-kit scripts/check-kit.py scripts/test-kit.py app/src/testUiTest \
        'app/src/androidTest/*/Kit*Test.kt' 'app/src/androidTest/*/ItemCard*Test.kt' 'app/src/androidTest/*/Forge*Test.kt'; then
    changed=false
fi
echo "kit=$changed" >> "$GITHUB_OUTPUT"
