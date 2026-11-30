import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class ReportRelayTest(unittest.TestCase):
    def test_only_an_authenticated_success_enables_relay(self):
        root = Path(__file__).resolve().parent
        cases = (
            ("test-key", "200", '{"success":true,"data":{}}', "ready"),
            ("test-key", "200", '{"success":true,"data":{"issues":[]}}', "ready"),
            ("test-key", "200", '{"success":false,"error":{"errorCode":"RQ_002"}}', "unavailable"),
            ("test-key", "200", "<html>Proxy error</html>", "unavailable"),
            ("test-key", "200", '{"success":true}', "unavailable"),
            ("test-key", "401", '{"success":false,"error":{"errorCode":"RQ_002"}}', "rejected"),
            ("test-key", "403", '{"success":false,"error":{"errorCode":"RQ_001"}}', "off"),
            ("test-key", "404", '{"success":false,"error":{"errorCode":"BUG_004"}}', "unavailable"),
            ("test-key", "503", '{"success":true,"data":{}}', "unavailable"),
            ("test-key", "timeout", "", "unavailable"),
            ("", "200", '{"success":true,"data":{}}', "missing-key"),
        )
        with tempfile.TemporaryDirectory() as temp:
            stubs = Path(temp)
            curl = stubs / "curl"
            curl.write_text(
                '#!/bin/bash\n'
                '[[ $MOCK_STATUS != timeout ]] || exit 28\n'
                'while (($#)); do\n'
                '    if [[ $1 == -o ]]; then printf "%s" "$MOCK_BODY" > "$2"; shift; fi\n'
                '    shift\n'
                'done\n'
                'printf "%s" "$MOCK_STATUS"\n',
                encoding="utf-8",
            )
            sleep = stubs / "sleep"
            sleep.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            for stub in (curl, sleep):
                stub.chmod(0o700)
            for token, status, body, expected in cases:
                with self.subTest(status=status, expected=expected, body=body):
                    env = dict(os.environ, PATH=f"{temp}:{os.environ['PATH']}",
                               REPORTS_RELAY_TOKEN=token, MOCK_STATUS=status, MOCK_BODY=body)
                    result = subprocess.run(
                        ["bash", str(root / "report-relay.sh"), "https://example.test/"],
                        env=env, capture_output=True, text=True, check=True,
                    )
                    self.assertEqual(result.stdout.strip(), expected)
