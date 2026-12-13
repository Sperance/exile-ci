import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_state
import report_queue


class UpdatePolicyTest(unittest.TestCase):
    def test_optional_release_is_scoped_to_the_reviewed_client_and_version(self):
        previous = ["Update-Mandatory: yes"] * 2
        reviewed = ["Update-Optional-For: 0.27.0"] + previous
        check = release_state.update_required
        self.assertFalse(check(reviewed, [], "0.27.0"))
        self.assertFalse(check([], [], "0.27.0"))
        self.assertTrue(check(previous, [], "0.27.0"))
        self.assertTrue(check(reviewed, [], "0.26.3"))
        self.assertTrue(check(reviewed, [], "0.27.1"))
        self.assertTrue(check(reviewed, previous, "0.27.0"))
        self.assertTrue(check(["new head"] + reviewed, [], "0.27.0"))
        self.assertTrue(check(reviewed + previous, [], "0.27.0"))


class ReleaseReportTest(unittest.TestCase):
    def test_queue_accepts_an_empty_page_with_default_fields_omitted(self):
        empty = SimpleNamespace(body=b'{"success":true,"data":{}}')
        with patch.object(report_queue.net, "fetch", return_value=empty):
            self.assertEqual(list(report_queue.open_reports("https://example.test", "fixture")), [])

    def test_queue_refuses_invalid_items_instead_of_reporting_zero_crashes(self):
        invalid = SimpleNamespace(body=b'{"success":true,"data":{"items":{}}}')
        with patch.object(report_queue.net, "fetch", return_value=invalid):
            with self.assertRaisesRegex(ValueError, "invalid list"):
                list(report_queue.open_reports("https://example.test", "fixture", labels="crash,auto"))

    def test_queue_reads_each_page_with_original_filters_and_no_redirects(self):
        def page(items, **fields):
            return SimpleNamespace(body=json.dumps({"success": True, "data": {"items": items, **fields}}))

        pages = [page([{"number": 42}], next=42), page([{"number": 58}])]
        with patch.object(report_queue.net, "fetch", side_effect=pages) as fetch:
            reports = list(report_queue.open_reports("https://example.test", "fixture", labels="crash,auto", withoutLabels="test,stand:test"))
        self.assertEqual([report["number"] for report in reports], [42, 58])
        for call in fetch.call_args_list:
            query = parse_qs(urlsplit(call.args[0]).query)
            self.assertEqual(query["state"], ["open"])
            self.assertEqual(query["labels"], ["crash,auto"])
            self.assertEqual(query["withoutLabels"], ["test,stand:test"])
            self.assertFalse(call.kwargs["follow_redirects"])
        self.assertEqual(query["after"], ["42"])

    def test_release_preview_reads_the_report_queue(self):
        with patch.dict(os.environ, {"REPORTS_API_URL": "https://example.test", "REPORTS_WORK_TOKEN": "fixture"}):
            with patch.object(release_state, "open_reports", return_value=[{"number": 43}]) as reports:
                self.assertEqual(release_state.open_report_numbers([42, 43]), [43])
                reports.assert_called_once_with("https://example.test", "fixture", numbers="42,43")

    def test_release_preview_fails_closed_when_the_queue_cannot_be_read(self):
        with patch.dict(os.environ, {"REPORTS_API_URL": "https://example.test", "REPORTS_WORK_TOKEN": "fixture"}):
            with patch.object(release_state, "open_reports", side_effect=ValueError("broken answer")):
                with self.assertRaises(release_state.ReportQueueUnreadable):
                    release_state.open_report_numbers([42])
        with patch.dict(os.environ, {"REPORTS_API_URL": "", "REPORTS_WORK_TOKEN": ""}, clear=True):
            with self.assertRaises(release_state.ReportQueueUnreadable):
                release_state.open_report_numbers([42])

    def test_play_gate_holds_the_promotion_when_the_queue_cannot_be_read(self):
        store_status = importlib.util.spec_from_file_location("store_status", os.path.join(os.path.dirname(__file__), "store-status.py"))
        module = importlib.util.module_from_spec(store_status)
        store_status.loader.exec_module(module)
        with patch.dict(os.environ, {"REPORTS_API_URL": "https://example.test", "REPORTS_WORK_TOKEN": "fixture"}):
            with patch.object(module, "open_reports", side_effect=ValueError("broken answer")):
                crashes, reason = module.crash_count(0)
        self.assertIsNone(crashes)
        self.assertIn("report queue", reason)
        with patch.dict(os.environ, {"REPORTS_API_URL": "", "REPORTS_WORK_TOKEN": ""}, clear=True):
            crashes, reason = module.crash_count(0)
        self.assertIsNone(crashes)
        self.assertIn("REPORTS_API_URL", reason)

    def test_numbers_from_different_queues_never_share_a_release_target(self):
        repo = "owner/client"
        client = ["Issue: #42\nReport-Queue: test", "Issue: #43\nReport-Queue: prod", "Issue: #44"]
        server = ["Refs owner/client#42\nReport-Queue: prod", "Refs owner/client#45\nReport-Queue: test"]
        self.assertEqual(release_state.qualified_issue_numbers(client, server, repo, "test"), [42, 45])
        self.assertEqual(release_state.qualified_issue_numbers(client, server, repo, "prod"), [42, 43])
        self.assertEqual(release_state.issue_numbers(client, server, repo), [42, 43, 44, 45])

    def test_server_reference_is_read_with_and_without_a_colon(self):
        repo = "owner/client"
        server = ["Refs owner/client#42\nReport-Queue: prod", "Refs: owner/client#45\nReport-Queue: test"]
        self.assertEqual(release_state.qualified_issue_numbers([], server, repo, "test"), [45])
        self.assertEqual(release_state.qualified_issue_numbers([], server, repo, "prod"), [42])
        self.assertEqual(release_state.issue_numbers([], server, repo), [42, 45])
        self.assertEqual(release_state.qualified_issue_numbers([], server, repo, "test", closing=True), [45])

    def test_historical_fix_is_selected_only_for_closure(self):
        client = ["Report-Release: #42\nIssue: #43\nReport-Queue: test"]
        self.assertEqual(release_state.qualified_issue_numbers(client, [], "owner/client", "test"), [43])
        self.assertEqual(release_state.qualified_issue_numbers(client, [], "owner/client", "test", closing=True), [42, 43])

    def test_new_qa_reference_requires_an_explicit_queue(self):
        client = ["Issue: #32"]
        with self.assertRaisesRegex(release_state.Unreadable, "no Report-Queue"):
            release_state.qualified_issue_numbers(client, [], "owner/client", "test", require_queue=True)
        self.assertEqual(release_state.qualified_issue_numbers(client, [], "owner/client", "test"), [])

    def test_ambiguous_origin_and_unreadable_history_fail_closed(self):
        with self.assertRaises(release_state.Unreadable):
            release_state.qualified_issue_numbers(["Issue: #42\nReport-Queue: test\nReport-Queue: prod"], [], "owner/client", "test")
        with patch.object(release_state, "run", return_value=None):
            with self.assertRaises(release_state.Unreadable):
                release_state.messages("client", "base", "head", strict=True)

    def close_report(self, before=None, after=None, written=None, test=False):
        with tempfile.TemporaryDirectory() as scratch:
            posted = Path(scratch) / "posted"
            request = Path(scratch) / "request"
            summary = Path(scratch) / "summary"
            result = subprocess.run(
                ["bash", "-eu", "-c", """
source "$1"
posted=$2 before=$3 after=$4 written=$5 test=$6 request=$7 summary=$8
export GITHUB_STEP_SUMMARY="$summary"
qa_in_release() { [[ $1 == 6353 ]] || return 2; }
netcall() {
  case $1 in
    read)
      reply=$before
      if [[ -e $posted ]]; then reply=$after; fi
      [[ -n $reply ]] || return 22
      printf '%s\n' "$reply"
      ;;
    idem)
      touch "$posted"
      printf '%s\n' "$@" > "$request"
      [[ -n $written ]] || return 22
      printf '%s\n' "$written"
      ;;
    *) return 1 ;;
  esac
}
REPORTS_WORK_TOKEN=fixture close_issues https://example.test "$test" v1.2.3 42
""", "fixture", os.path.join(os.path.dirname(__file__), "issues-lib.sh"), str(posted),
                 *(json.dumps({"data": value}) if value is not None else "" for value in (before, after, written)),
                 "true" if test else "false", str(request), str(summary)],
                capture_output=True, text=True, check=False,
            )
            self.request_body = request.read_text(encoding="utf-8") if request.exists() else ""
            self.summary_body = summary.read_text(encoding="utf-8") if summary.exists() else ""
            return result, posted.exists()

    def request_json(self):
        """Тело запроса release-close: карточка, ревизия, очередь и сборка."""
        for line in self.request_body.splitlines():
            if line.startswith('{"number"'):
                return json.loads(line)
        return None

    def test_release_closure_accepts_omitted_open_state(self):
        result, posted = self.close_report(
            before={"summary": {"number": 42, "revision": 9, "labels": ["ready"]}},
            written={"number": 42, "state": "closed", "stateReason": "completed", "labels": ["v1.2.3"]},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(posted)
        self.assertIn("closed in v1.2.3", result.stdout)

    def test_release_closure_defers_work_and_new_author_replies(self):
        for fields, detail in (
            ({}, {}),
            ({"labels": ["disputed"]}, {}),
            ({"labels": ["in-progress"]}, {}),
            ({"workId": "active"}, {}),
            ({"labels": ["verified"], "readyBuild": 6353}, {"authorReplyAfterVerificationAt": 100}),
        ):
            with self.subTest(fields=fields, detail=detail):
                result, posted = self.close_report(
                    before={"summary": {"number": 42, "test": True, "revision": 9, **fields}, **detail}, test=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("keeping the report open", result.stdout)
                self.assertFalse(posted)

    def test_release_closure_skips_prod_reports_without_ready_stage(self):
        for labels in ([], ["in-progress"], ["ready", "in-progress"]):
            with self.subTest(labels=labels):
                result, posted = self.close_report(before={"summary": {"number": 42, "revision": 9, "labels": labels}})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("keeping the report open", result.stdout)
                self.assertFalse(posted)

    def test_release_closure_closes_a_prod_report_confirmed_by_its_author(self):
        result, posted = self.close_report(
            before={"summary": {"number": 42, "revision": 9, "labels": ["verified"], "readyBuild": 6353}},
            written={"number": 42, "state": "closed", "stateReason": "completed", "labels": ["v1.2.3"]},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(posted)
        self.assertIn("closed in v1.2.3", result.stdout)

    def test_release_closure_keeps_a_prod_report_whose_test_build_is_outside_the_release(self):
        result, posted = self.close_report(
            before={"summary": {"number": 42, "revision": 9, "labels": ["ready"], "readyBuild": 4242}},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(posted)

    def test_release_closure_does_not_write_without_matching_queue_and_build(self):
        for fields in ({}, {"test": True}):
            with self.subTest(fields=fields):
                result, posted = self.close_report(
                    before={"summary": {"number": 42, "revision": 9, "labels": ["ready"], **fields}}, test=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("could not verify release closure", result.stderr)
                self.assertFalse(posted)

    def test_release_closure_rechecks_when_author_returns_fix_during_write(self):
        result, posted = self.close_report(
            before={"summary": {"number": 42, "test": True, "revision": 9, "labels": ["ready"], "readyBuild": 6353}},
            after={"summary": {"number": 42, "test": True, "revision": 10, "labels": ["disputed"]}},
            test=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(posted)
        self.assertIn("keeping the report open", result.stdout)

    def test_release_closure_reports_when_the_queue_cannot_be_verified(self):
        ready = {"summary": {"number": 42, "test": True, "revision": 9, "labels": ["ready"], "readyBuild": 6353}}
        for before in (None, ready):
            with self.subTest(before=before):
                result, posted = self.close_report(before=before, test=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(posted, before is not None)
                self.assertIn("could not verify release closure", result.stderr)

    def test_release_closure_closes_a_prod_report_fixed_on_the_test_stand(self):
        # Сборка 4242 не в выпуске: боевую карточку «исправлено на тесте» сверяет сервер с её меткой, а не выпуск.
        result, posted = self.close_report(
            before={"summary": {"number": 42, "revision": 9, "labels": ["fixed-on-test", "fixed-in-qa:4242"]}},
            written={"number": 42, "state": "closed", "stateReason": "completed", "labels": ["v1.2.3"]},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(posted)
        self.assertIn("closed in v1.2.3", result.stdout)
        request = self.request_json()
        self.assertEqual(request["readyBuild"], 4242)
        self.assertFalse(request["test"])

    def test_release_closure_keeps_a_prod_report_fixed_on_test_without_a_build(self):
        result, posted = self.close_report(
            before={"summary": {"number": 42, "revision": 9, "labels": ["fixed-on-test"]}},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(posted)
        self.assertIn("fixed-in-qa", self.summary_body)
        self.assertIn("#42", self.summary_body)

    def test_release_closure_waits_for_a_prod_report_with_a_build_but_without_the_test_label(self):
        # Сервер читает сборку из метки `fixed-in-qa:<сборка>` только вместе с `fixed-on-test`
        # (ReportLabels.fixedOnTestBuild): без этой метки карточка ждёт, как до этого коммита.
        result, posted = self.close_report(
            before={"summary": {"number": 42, "revision": 9, "labels": ["fixed-in-qa:4242"]}},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(posted)
        self.assertIn("keeping the report open", result.stdout)
        self.assertEqual(self.request_body, "")

    def test_release_closure_keeps_a_fixed_report_with_work_or_a_dispute(self):
        for fields in ({"labels": ["fixed-on-test", "fixed-in-qa:4242", "disputed"]},
                       {"labels": ["fixed-on-test", "fixed-in-qa:4242", "in-progress"]},
                       {"labels": ["fixed-on-test", "fixed-in-qa:4242"], "workId": "other"}):
            with self.subTest(fields=fields):
                result, posted = self.close_report(before={"summary": {"number": 42, "revision": 9, **fields}})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("keeping the report open", result.stdout)
                self.assertFalse(posted)

    def test_release_closure_ignores_the_fix_labels_of_a_test_report(self):
        result, posted = self.close_report(
            before={"summary": {"number": 42, "test": True, "revision": 9, "labels": ["fixed-on-test", "fixed-in-qa:4242"]}},
            test=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(posted)
        self.assertIn("keeping the report open", result.stdout)

    def important_guard(self, work, wip, posted=(), attempted=()):
        """Ответ сторожа «Важного»: красный ли и что он сказал (текст рабочей ветки и текст wip)."""
        args = SimpleNamespace(srv="srv", srv_work="work", srv_wip="wip")
        said = []
        with patch.object(release_state, "show", side_effect=lambda directory, ref, path: (work if ref == "work" else wip).encode("utf-8")):
            with patch.object(release_state, "say", side_effect=said.append):
                red = release_state.check_important(args, {"Notes-Edit": []}, set(posted), set(attempted))
        return red, said

    def test_release_guard_is_green_when_the_posted_text_is_rewritten_on_wip(self):
        # Рабочая ветка держит уже опубликованный текст, wip начат заново: «потерянные» строки старого текста -
        # это не потеря (его публиковали), и до перестройки сторож молчал в этом состоянии.
        work = "# Важное\n\n- опубликованная строка\n"
        wip = "# Важное\n\n- новая строка\n"
        red, said = self.important_guard(work, wip, posted=[release_state.important_tag(work.encode("utf-8"))])
        self.assertFalse(red)
        self.assertEqual([line for line in said if "missing or changed" in line], [])

    def test_release_guard_is_red_when_an_unposted_text_is_lost_on_wip(self):
        work = "# Важное\n\n- неопубликованная строка\n"
        wip = "# Важное\n"
        red, said = self.important_guard(work, wip)
        self.assertTrue(red)
        self.assertTrue([line for line in said if "missing or changed" in line])
