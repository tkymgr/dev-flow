import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import flow
import merger
import notifications
from operations import git


class MergerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(notifications.ntfy, "enabled", return_value=False))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        git("init", "-q", "--bare", "-b", "main", "remote.git")
        git("init", "-q", "-b", "main", "app")
        os.chdir("app")
        git("config", "user.email", "test@example.invalid")
        git("config", "user.name", "Merger Test")
        git("commit", "--allow-empty", "-qm", "base")
        git("remote", "add", "origin", str(self.root / "remote.git"))
        git("push", "origin", "main")
        git("switch", "-qc", "feature/change")
        Path("item").write_text("feature")
        git("add", "item")
        git("commit", "-qm", "change")
        git("push", "-u", "origin", "feature/change")
        self.commit = git("rev-parse", "HEAD")
        repo = "https://github.example/team/app"
        self.run = dict(id="abcdef012345", phase="published", repository=repo, pr_url=repo + "/pull/10",
                        branch="feature/change", base="main", commit=self.commit, worktree=str(Path.cwd()))
        self.pr = dict(state="OPEN", url=self.run["pr_url"], headRefName=self.run["branch"],
                       headRefOid=self.commit, baseRefName="main", isCrossRepository=False,
                       isDraft=False, reviewDecision="", mergeable="MERGEABLE", mergeStateStatus="CLEAN",
                       statusCheckRollup=[], mergeCommit=None)
        self.calls = []
        self.patch = patch.object(merger, "command", side_effect=self.github)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.events = []
        mock = patch.object(notifications, "emit", side_effect=self.event)
        mock.start()
        self.addCleanup(mock.stop)

    def event(self, name, run_id, *, speak=True):
        self.assertEqual(run_id, self.run["id"])
        saved = json.loads((self.root / "state.json").read_text())
        self.events.append((name, saved["phase"]))

    def github(self, *args):
        if args[:3] == ("gh", "pr", "view"):
            return json.dumps(self.pr)
        if args[:3] == ("gh", "repo", "view"):
            return json.dumps({"url": self.run["repository"]})
        self.assertEqual(args[:2], ("gh", "api"))
        self.assertIn("sha=" + self.commit, args)
        self.assertIn("repos/team/app/pulls/10/merge", args)
        self.calls.append(args)
        # Model a squash commit with a different SHA on the bare remote.
        merged = git("commit-tree", "HEAD^{tree}", "-p", "main", "-m", "squashed")
        git("push", "origin", f"{merged}:refs/heads/main")
        self.pr.update(state="MERGED", mergeCommit={"oid": merged})
        return "{}"

    def invoke(self, *options):
        args = flow.parser().parse_args(["merge", "abcdef012345", *options])
        return merger.merge(self.root, self.run, args)

    def test_read_only_and_blockers(self):
        self.assertEqual(self.invoke("--check")["blockers"], [])
        for field, value in [
            ("isDraft", True), ("mergeable", "CONFLICTING"), ("mergeStateStatus", "UNKNOWN"),
            ("reviewDecision", "CHANGES_REQUESTED"), ("reviewDecision", "REVIEW_REQUIRED"),
            ("statusCheckRollup", [{"state": "PENDING"}]),
            ("statusCheckRollup", [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}]),
            ("headRefOid", "changed"), ("baseRefName", "other"), ("isCrossRepository", True),
        ]:
            with self.subTest(field=field), patch.dict(self.pr, {field: value}):
                with self.assertRaises(RuntimeError):
                    self.invoke("--approve", self.commit)
        with self.assertRaises(RuntimeError):
            self.invoke("--approve", "wrong")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.events, [])

    def test_cleanup_and_repeat(self):
        with patch.object(sys, "platform", "darwin"), patch.object(notifications.pushcut, "enabled", return_value=True), \
                patch.object(notifications.pushcut, "send") as send, notifications.delivery():
            self.invoke("--approve", self.commit)
            self.invoke("--approve", self.commit)
            send.assert_not_called()
        send.assert_called_once_with("completed")
        self.assertEqual(self.run["last_notification"]["event"], "cleanup-complete")
        self.assertIn("merge_method=squash", self.calls[0])
        self.assertEqual(self.run["phase"], "merge-complete")
        self.assertEqual(git("branch", "--show-current"), "main")
        self.assertEqual(git("rev-parse", "HEAD"), self.run["merge_commit"])
        self.assertFalse(git("ls-remote", "origin", "refs/heads/feature/change"))
        self.assertFalse(merger.local_tip("feature/change"))
        self.invoke("--approve", self.commit)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.events, [("cleanup-complete", "merge-complete")])

    def test_pushcut_only_after_admitted_merge_fails(self):
        pushcut = notifications.pushcut

        def github(*args):
            if args[:2] == ("gh", "api"):
                raise RuntimeError("fixture failed after merge approval")
            return self.github(*args)

        with patch.object(sys, "platform", "darwin"), patch.object(pushcut, "enabled", return_value=True), \
                patch.object(pushcut, "send") as send, \
                patch.object(merger, "command", side_effect=github):
            with notifications.delivery():
                self.assertEqual(self.invoke("--check")["blockers"], [])
                with self.assertRaises(RuntimeError):
                    self.invoke("--approve", "invalid")
            send.assert_not_called()
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, "fixture failed"), notifications.delivery():
                    self.invoke("--approve", self.commit)
                self.run = json.loads((self.root / "state.json").read_text())
            send.assert_called_once_with("stopped")
            self.assertEqual(self.events, [("stopped", "merging")])

    def test_resume_after_merge_and_automatic_deletion(self):
        self.invoke("--approve", self.commit, "--merge-only")
        self.assertEqual(self.run["phase"], "merged")
        self.assertEqual(self.events, [])
        git("push", "origin", "--delete", "feature/change")
        Path("pending").write_text("keep me")
        with self.assertRaisesRegex(RuntimeError, "未コミット"):
            self.invoke("--approve", self.commit)
        self.assertEqual(Path("pending").read_text(), "keep me")
        Path("pending").rename(self.root / "saved")
        self.invoke("--approve", self.commit)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.run["phase"], "merge-complete")
        self.assertEqual(self.events, [("stopped", "merged"), ("cleanup-complete", "merge-complete")])

    def test_preserve_new_remote_commit(self):
        self.invoke("--approve", self.commit, "--merge-only")
        new = git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "new work")
        git("push", "origin", f"{new}:refs/heads/feature/change")
        with self.assertRaisesRegex(RuntimeError, "リモート"):
            self.invoke("--approve", self.commit)
        self.assertEqual(git("ls-remote", "origin", "refs/heads/feature/change").split()[0], new)
        self.assertEqual(merger.local_tip("feature/change"), self.commit)

    def test_linked_checkout_and_interrupted_merge(self):
        git("switch", "main")
        linked = self.root / "linked"
        git("worktree", "add", str(linked), "feature/change")
        self.run["worktree"] = str(linked)
        with patch.object(merger, "cleanup", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.invoke("--approve", self.commit)
        self.run = json.loads((self.root / "state.json").read_text())
        self.invoke("--approve", self.commit)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(git("rev-parse", "main"), self.run["merge_commit"])
        self.assertFalse(git("-C", str(linked), "branch", "--show-current"))
        self.assertEqual(git("-C", str(linked), "rev-parse", "HEAD"), self.commit)
        self.assertEqual(self.events, [("stopped", "merged"), ("cleanup-complete", "merge-complete")])

    def test_finalize_checks_pr_and_notifies_only_on_first_save(self):
        args = flow.parser().parse_args(["finalize", self.run["id"]])
        with patch.object(flow, "command", side_effect=self.github):
            with self.assertRaisesRegex(RuntimeError, "has not merged"):
                flow.finalize(self.root, self.run, args)
            self.assertEqual(self.events, [])
            self.pr["state"] = "MERGED"
            flow.finalize(self.root, self.run, args)
            flow.finalize(self.root, self.run, args)
        self.assertEqual(self.events, [("cleanup-complete", "finalized")])
