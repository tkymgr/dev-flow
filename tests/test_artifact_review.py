import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import artifact_review as review
import flow
import notifications
from operations import save


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(notifications.ntfy, "enabled", return_value=False))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.run = dict(id="abcdef123456", phase="published", commit="one", baseline="base",
                        branch="feature/change", base="main", audit_status="pending", audits=[],
                        artifacts={"commit-prep": "prep.md"})
        self.data = dict(pr=dict(body="PR", state="OPEN"), issue={"body": "Issue"}, diff="change")
        mock = patch.object(review, "materials", return_value=self.data)
        mock.start()
        self.addCleanup(mock.stop)
        self.events = []
        mock = patch.object(notifications, "emit", side_effect=self.event)
        mock.start()
        self.addCleanup(mock.stop)

    def event(self, name, run_id, *, speak=True):
        self.assertEqual(run_id, self.run["id"])
        saved = json.loads((self.folder / "state.json").read_text())
        self.events.append((name, saved["audit_status"]))

    def test_review_is_bound_to_artifacts(self):
        with patch.object(review, "claude_review", return_value=("APPROVE", "根拠")) as cli:
            review.audit(self.folder, self.run)
            review.audit(self.folder, self.run)
            cli.assert_called_once()
            self.assertEqual(review.merge_blockers(self.folder, self.run), [])
            self.data["issue"]["body"] = "edited"
            self.assertTrue(review.merge_blockers(self.folder, self.run))
            review.audit(self.folder, self.run)
            self.assertEqual(self.run["audits"][1]["decision"], "APPROVE")
            self.data["pr"]["body"] = "another change"
            self.assertTrue(review.merge_blockers(self.folder, self.run))
        self.assertEqual(self.events, [("awaiting-merge", "approved")] * 2)

    def test_recheck_limit_and_no_approval_on_failure(self):
        with patch.object(review, "claude_review", return_value=("FIX", "欠損値のテスト不足")):
            for attempt in range(3):
                review.audit(self.folder, self.run, f"検証 {attempt}")
                self.assertTrue(review.merge_blockers(self.folder, self.run))
                if attempt < 2:
                    self.assertEqual(self.events, [])
            with self.assertRaisesRegex(RuntimeError, "上限"):
                review.audit(self.folder, self.run, "再試行")
        self.assertEqual(len(self.run["audits"]), 3)
        self.assertEqual(self.events, [("stopped", "needs-input")])

    def test_merged_pr_never_requests_merge_approval(self):
        self.data["pr"]["state"] = "MERGED"
        with patch.object(review, "claude_review", return_value=("APPROVE", "根拠")):
            review.audit(self.folder, self.run)
        self.assertEqual(self.events, [])
        self.assertNotIn("last_notification", self.run)

    def test_failed_cli_is_resumable(self):
        with patch.object(review, "claude_review", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                review.audit(self.folder, self.run)
        self.assertTrue(review.merge_blockers(self.folder, self.run))
        self.assertEqual(self.run["audits"], [])
        with patch.object(review, "claude_review", return_value=("STOP", "要確認")) as cli:
            review.audit(self.folder, self.run)
            review.audit(self.folder, self.run)
            cli.assert_called_once()
        self.assertEqual(self.run["audit_status"], "needs-input")
        self.assertEqual(self.events, [("stopped", "pending"), ("stopped", "needs-input")])

    def test_pushcut_approval_matches_commit_and_artifacts(self):
        pushcut = notifications.pushcut
        with patch.object(sys, "platform", "darwin"), patch.object(pushcut, "enabled", return_value=True), \
                patch.object(pushcut, "send") as send, \
                patch.object(review, "claude_review", return_value=("APPROVE", "根拠")):
            with notifications.delivery():
                review.audit(self.folder, self.run)
                self.assertEqual(self.run["audit_status"], "approved")
                send.assert_not_called()
            with notifications.delivery():
                review.audit(self.folder, self.run, "同じ成果物を再確認")
            send.assert_called_once_with("approval")
            self.run.update(commit="two", audit_status="pending")
            with notifications.delivery():
                review.audit(self.folder, self.run)
            self.assertEqual([call.args for call in send.call_args_list], [("approval",)] * 2)
            self.assertEqual(self.events, [("awaiting-merge", "approved")] * 2)

    def test_pushcut_audit_cli_failure_fix_and_stop(self):
        pushcut = notifications.pushcut
        save(self.folder, self.run)
        with patch.object(sys, "platform", "darwin"), patch.object(pushcut, "enabled", return_value=True), \
                patch.object(pushcut, "send") as send:
            with patch.object(review, "claude_review", side_effect=RuntimeError("offline")):
                for _ in range(2):
                    with self.assertRaisesRegex(RuntimeError, "offline"), notifications.delivery():
                        review.audit(self.folder, self.run)
                    self.run = json.loads((self.folder / "state.json").read_text())
                send.assert_called_once_with("stopped")
            for decision in ("FIX", "FIX", "STOP"):
                with patch.object(review, "claude_review", return_value=(decision, "要確認")), notifications.delivery():
                    review.audit(self.folder, self.run, "回答")
            self.assertEqual([call.args for call in send.call_args_list], [("stopped",)] * 2)
            self.assertEqual(self.events, [("stopped", "pending"), ("stopped", "needs-input")])

    def test_revise_keeps_original_base(self):
        self.run.update(audit_status="changes-requested", attempt=1, retries=0,
                        pr_url="https://github.example/team/repo/pull/1")
        self.run["audits"].append(dict(digest=review.fingerprint(self.data)))
        response = self.folder / "context.md"
        response.write_text("欠損値のテストを追加")
        args = flow.parser().parse_args(["revise", self.run["id"], "--context", str(response)])
        with patch.object(flow, "check_checkout"), patch.object(flow, "git", side_effect=["one", ""]), \
                patch.object(flow, "materials", return_value=self.data):
            flow.revise(self.folder, self.run, args)
        self.assertEqual(self.run["phase"], "builder")
        self.assertEqual(self.run["original_baseline"], "base")
        self.assertEqual(self.run["baseline"], "one")
        self.assertEqual(self.run["attempt"], 2)
        self.assertEqual(self.run["pr_url"], "https://github.example/team/repo/pull/1")
        self.assertEqual(self.events, [])
