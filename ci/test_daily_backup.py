import io
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import daily_backup
import vps_health


class DailyBackupTest(unittest.TestCase):
    def simulate(self, responses):
        perform = Mock(side_effect=responses)
        report = Mock()
        sleep = Mock()
        with redirect_stdout(io.StringIO()):
            code = daily_backup.backup(perform, report, clock=Mock(side_effect=[1700000000, 1700000300, 1700000320]), sleep=sleep)
        return code, [call.args[0] for call in perform.call_args_list], report, sleep

    @patch.dict("os.environ", VPS_HOST="localhost", VPS_KEY_FILE="fixture", VPS_HOST_KEY="fixture", RUNNER_TEMP="fixture")
    @patch("daily_backup.subprocess.run")
    def test_two_timeouts_leave_time_for_the_incident(self, process):
        process.side_effect = subprocess.TimeoutExpired("fixture", 60)
        report = Mock()
        with redirect_stdout(io.StringIO()):
            result = daily_backup.backup(daily_backup.remote, report, clock=lambda: 1700000600, sleep=Mock())
        self.assertEqual(124, result)
        self.assertEqual([600, 60, 600], [c.kwargs["timeout"] for c in process.call_args_list])
        report.assert_called_once_with(["backup"], incident=1700000600)

    def test_one_retry_on_transient_failure_only(self):
        code, commands, report, sleep = self.simulate([
            (1, "BACKUP stage=ready code=unavailable"), (0, "OK   backup 1h daily=1699999500"), (0, "backup"),
        ])
        self.assertEqual((code, commands), (0, ["backup", "health", "backup"]))
        sleep.assert_called_once_with(300)
        report.assert_not_called()
        for result in [(0, "backup"), (1, "BACKUP stage=verify code=invalid")]:
            code, commands, report, sleep = self.simulate([result])
            self.assertEqual((code, commands), (result[0], ["backup"]))
            sleep.assert_not_called()
            report.assert_not_called()

    def test_copy_appearing_during_the_wait_skips_retry(self):
        code, commands, report, sleep = self.simulate([(255, ""), (0, "OK   backup 0h daily=1700000200")])
        self.assertEqual((code, commands), (0, ["backup", "health"]))
        report.assert_not_called()
        sleep.assert_called_once_with(300)

    def test_second_failure_is_reported_exactly_once(self):
        code, commands, report, sleep = self.simulate([(124, ""), (0, "OK   backup 0h daily=1700000000"), (255, "")])
        self.assertEqual((code, commands), (255, ["backup", "health", "backup"]))
        sleep.assert_called_once_with(300)
        report.assert_called_once_with(["backup"], incident=1700000320)

    def test_health_requires_a_daily_archive_strictly_after_failure(self):
        prior = {"body": "<!-- vps-health backup,disk -->\n<!-- vps-daily 1700000320 -->"}
        for seen in (0, 1700000000, 1700000320):
            self.assertEqual((["backup"], 1700000320), vps_health.reconcile(prior, [], seen))
        self.assertEqual((["disk"], 0), vps_health.reconcile(prior, ["disk"], 1700000321))
        self.assertEqual(([], 0), vps_health.reconcile(prior, [], 1700000321))
        self.assertEqual((["backup", "disk"], 1700000450), vps_health.reconcile(prior, ["backup"], incident=1700000450))
        self.assertEqual(0, vps_health.daily_stamp("OK   deploy 0h daily=1700000500"))

    @patch.dict("os.environ", EXILEFORGE_TOKEN="fake", RUN_URL="run")
    @patch("vps_health.net.send")
    def test_one_issue_created_updated_and_closed_without_live_requests(self, send):
        send.return_value.json.return_value = []
        vps_health.report(["backup"], incident=1700000320)
        self.assertEqual("POST", send.call_args.args[1])
        body = send.call_args.kwargs["json"]["body"]
        self.assertNotIn("fake", body)
        issue = {"title": vps_health.TITLE, "number": 5, "body": body}
        send.return_value.json.return_value = [issue]
        vps_health.report(["backup"], incident=1700000420)
        self.assertEqual("PATCH", send.call_args.args[1])
        issue["body"] = send.call_args.kwargs["json"]["body"]
        vps_health.report([], daily=1700000410)
        self.assertEqual("GET", send.call_args.args[1])
        vps_health.report([], daily=1700000450)
        self.assertEqual("closed", send.call_args.kwargs["json"]["state"])
