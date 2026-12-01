import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET


def main():
    target = "ru.descend.exileforge.ReportStandIntegrationTest"
    source = Path("src/test/kotlin", *target.split(".")).with_suffix(".kt")
    if not source.is_file():
        history = subprocess.check_output(["git", "log", "-1", "--format=%H", "--", str(source)])
        if history.strip():
            raise SystemExit("The pinned server has lost its report integration suite")
        print("The pinned server predates the report integration suite")
        return

    report = Path("build/test-results/test", f"TEST-{target}.xml")
    report.unlink(missing_ok=True)
    subprocess.run(
        ["bash", "gradlew", "--no-configuration-cache", ":test", "--tests", target, "--rerun"],
        env={**os.environ, "JAVA_HOME": os.environ["JAVA_HOME_21_X64"]},
        check=True,
    )
    suite = ET.parse(report).getroot()
    cases = suite.findall("testcase")
    if suite.tag != "testsuite" or suite.get("name") != target or not cases or suite.get("tests") != str(len(cases)):
        raise SystemExit("Expected a nonempty JUnit report for the shared report integration suite")
    if any(suite.get(count) != "0" for count in ("skipped", "failures", "errors")):
        raise SystemExit("The shared report integration suite did not pass every test")
    for case in cases:
        if case.get("classname") != target or any(case.find(tag) is not None for tag in ("skipped", "failure", "error")):
            raise SystemExit("The shared report integration suite contains an unverified test case")


if __name__ == "__main__":
    main()
