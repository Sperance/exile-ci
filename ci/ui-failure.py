"""Report only opaque test locations, never instrumentation logs or test names."""
import hashlib
import re
import sys
from pathlib import Path

log = Path(sys.argv[1]).read_text(errors="replace")
matches = re.finditer(r"(?m)^\d+\) (\w+)\(([\w.]+)\)\r?$", log)
failures = set()
for match in matches:
    method, owner = match.groups()
    key = hashlib.sha256(f"{owner}.{method}".encode()).hexdigest()[:12]
    location = re.search(re.escape(f"at {owner}.{method}(") + r"\w+\.kt:(\d{1,5})\)", log[match.end():])
    failures.add((key, int(location[1]) if location else 0))
for key, line in sorted(failures)[:15]:
    print(f"::warning::UI test {key} at line {line}")
if not failures:
    print("::warning::UI checks failed without a JUnit failure location")
