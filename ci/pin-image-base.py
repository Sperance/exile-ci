"""Pin the one supported FROM instruction before attaching the verified recipe label."""
import re
import sys
from pathlib import Path


def pin(text, base):
    if not re.fullmatch(r"mirror\.gcr\.io/library/eclipse-temurin:21-jre@sha256:[0-9a-f]{64}", base):
        return None
    instructions = re.findall(r"^\s*FROM\s+[^\n]+", text, flags=re.I | re.M)
    source = "FROM " + base.split("@")[0]
    if len(instructions) != 1 or instructions[0].strip() != source:
        return None
    return text.replace(instructions[0], instructions[0].replace(source, "FROM " + base), 1)


if __name__ == "__main__":
    source, base, output = sys.argv[1:]
    result = pin(Path(source).read_text(), base)
    if result is None:
        sys.exit(1)
    Path(output).write_text(result)
