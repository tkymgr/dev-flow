import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import artifact_review
import flow
import notifications


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.run = dict(id="abcdef123456", worktree="/Users/test/app", phase="awaiting-publish",
                        baseline="before", tree="approved", commit="after", branch="feature/test",
                        base="main", artifacts={}, difficulty="軽め")
        self.calls = []
        self.pushes = []
        self.existing = []
        self.events = []
        mock = patch.object(notifications, "emit", side_effect=self.event)
        mock.start()
        self.addCleanup(mock.stop)
        self.folder.joinpath("request.md").write_text("# 初期依頼")
        for role, content in {
            "planner": "# 設定を追加する\n## 概要\n新しい設定\n## 7. 採用方針\n既定値を維持\n"
                       "## 9. 完了条件\n親欠損時も空配列\n## 実機確認\n- [ ] 設定画面を開く",
            "builder": "## 実装内容\n設定を追加\n## テスト結果\n未実施",
            "reviewer": "## 判定\n承認\n## 指摘事項\n前回の指摘を解消",
            "commit-prep": "## テスト結果\nxcodebuild test で5件成功 [ログ](/tmp/build.log)",
        }.items():
            name = role + "-2.md"
            self.run["artifacts"][role] = name
            (self.folder / name).write_text(content)

    def event(self, name, run_id, *, speak=True):
        self.assertEqual(run_id, self.run["id"])
        saved = json.loads((self.folder / "state.json").read_text())
        self.events.append((name, saved["phase"], saved.get("issue")))

    def github(self, tool, group, command, *args):
        self.calls.append((group, command, args))
        return {("repo", "view"): '{"url":"https://github.example/test/app"}',
                ("pr", "list"): json.dumps(self.existing),
                ("label", "list"): '[{"name":"dev-flow"}]',
                ("issue", "create"): "https://github.example/test/app/issues/12",
                ("issue", "view"): '{"number":24,"url":"https://github.example/test/app/issues/24"}',
                ("pr", "create"): "https://github.example/test/app/pull/25"}[group, command]

    def publish(self, *flags):
        args = flow.parser().parse_args(["publish", self.run["id"], "--approve", "after", *flags])
        def git(*parts):
            if parts[0] == "--no-optional-locks":
                self.assertEqual(parts[1], "status")
                return ""
            if parts[0] == "push":
                self.pushes.append(parts)
            return {"rev-parse": "after", "-c": "source.swift\ntest.swift",
                    "show": "English subject", "remote": "origin", "push": ""}[parts[0]]
        with patch.dict(os.environ, {}, clear=True), patch.object(flow, "check_checkout"), \
                patch.object(flow, "command", side_effect=self.github), patch.object(flow, "git", side_effect=git):
            flow.publish(self.folder, self.run, args)

    def test_regular_pr_and_full_instruction(self):
        self.publish()
        self.assertEqual(self.events, [])
        issue, pr = [args for _, command, args in self.calls if command == "create"]
        self.assertIn("親欠損時も空配列", issue[issue.index("--body") + 1])
        self.assertIn("dev-flow", issue)
        self.assertNotIn("--draft", pr)
        self.assertEqual(pr[pr.index("--title") + 1], "設定を追加する")
        body = pr[pr.index("--body") + 1]
        for value in ("既定値を維持", "source.swift", "test.swift", "xcodebuild test で5件成功",
                      "承認", "前回の指摘を解消", "- [ ] 設定画面を開く", "Closes #12"):
            self.assertIn(value, body)
        self.assertNotIn("/tmp/", body)

    def test_reuse_and_explicit_draft(self):
        self.publish("--issue", "24", "--draft")
        self.assertEqual(self.events, [])
        pr, = [args for _, command, args in self.calls if command == "create"]
        self.assertIn("--draft", pr)
        self.assertIn("Closes #24", pr[pr.index("--body") + 1])

    def test_no_issue(self):
        self.publish("--no-issue")
        self.assertEqual(self.events, [])
        pr, = [args for _, command, args in self.calls if command == "create"]
        self.assertNotIn("Closes", pr[pr.index("--body") + 1])

    def test_retry_after_pr_created(self):
        self.run.update(issue=12, phase="publishing", pr_creation_started=True)
        self.existing = [dict(isCrossRepository=False, headRefOid="after", url="https://github.example/test/app/pull/25")]
        self.publish()
        self.assertFalse(any(command == "create" for _, command, _ in self.calls))
        self.assertEqual(self.run["phase"], "published")
        self.assertEqual(self.events, [])

    def test_incomplete_issue_creation(self):
        self.run.update(phase="publishing", issue_creation_started=True)
        with self.assertRaisesRegex(RuntimeError, "prior issue creation"):
            self.publish()
        self.assertFalse(any(command == "create" for _, command, _ in self.calls))
        with self.assertRaisesRegex(RuntimeError, "Approval"):
            self.publish("--approve", "wrong")
        self.assertEqual(self.events, [])

    def test_issue_success_pr_failure_then_recovered_pr(self):
        original = self.github

        def fail_pr(tool, group, action, *args):
            if (group, action) == ("pr", "create"):
                raise RuntimeError("private GitHub error")
            return original(tool, group, action, *args)

        self.github = fail_pr
        with self.assertRaisesRegex(RuntimeError, "private GitHub error"):
            self.publish()
        self.assertEqual(self.events, [("stopped", "publishing", 12)])
        self.run = json.loads((self.folder / "state.json").read_text())
        self.existing = [dict(isCrossRepository=False, headRefOid="after",
                              url="https://github.example/test/app/pull/25")]
        self.github = original
        self.publish()
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.run["phase"], "published")

    def test_commit_recovery_notifies_only_after_matching_approval_and_saved_state(self):
        self.run.update(phase="committing", artifact="sensitive data")
        args = flow.parser().parse_args(["commit", self.run["id"], "--approve", "wrong"])
        with patch.object(flow, "check_checkout"), patch.object(flow, "git", side_effect=["after", "before\napproved"]):
            with self.assertRaisesRegex(RuntimeError, "Approval"):
                flow.commit(self.folder, self.run, args)
            self.assertEqual(self.events, [])
            args.approve = "approved"
            flow.commit(self.folder, self.run, args)
            with self.assertRaisesRegex(RuntimeError, "Commit Prep"):
                flow.commit(self.folder, self.run, args)
        self.assertEqual(self.events, [("awaiting-publish", "awaiting-publish", None)])

    def test_enrich_existing_body_preserves_notes_checks_and_issue(self):
        from publication import render
        self.folder.joinpath("commit-prep-2.md").write_text(
            "## 変更の背景\nユーザーの設定を反映するため\n## 影響範囲と互換性\n旧データも読み込める")
        self.folder.joinpath("reviewer-2.md").write_text("## 判定\n承認\n## 確認根拠\n既存の利用先を確認")
        with self.folder.joinpath("planner-2.md").open("a") as plan:
            plan.write("\n## 10. テスト方針\n\n| 入力 | 期待結果 |\n|---|---|\n| 欠損 | 空配列 |")
        existing = "## 概要\n手動追記\n\n## 実機確認\n- [x] 確認済み\n\nCloses #42"
        def enrich(body):
            return render(self.folder, self.run, ["source.swift"], "subject", existing=body)["body"]
        result = enrich(existing)
        for fragment in ("手動追記", "ユーザーの設定", "旧データ", "既存の利用先", "| 欠損 | 空配列 |",
                         "- [x] 確認済み", "Closes #42"):
            self.assertIn(fragment, result)
        self.assertEqual(enrich(result), result)

    def test_multiple_matching_prs_stop_publication(self):
        self.existing = [dict(isCrossRepository=False, headRefOid="after",
                              url=f"https://github.example/test/app/pull/{number}") for number in (25, 26)]
        with self.assertRaisesRegex(RuntimeError, "Multiple matching pull requests"):
            self.publish()
        self.assertEqual(self.events, [("stopped", "publishing", None)])
        self.assertNotIn("pr_url", json.loads((self.folder / "state.json").read_text()))
        self.assertFalse(any(action == "create" for _, action, _ in self.calls))

    def test_prior_pr_creation_guard_is_silent(self):
        self.run.update(phase="publishing", pr_creation_started=True)
        with self.assertRaisesRegex(RuntimeError, "prior PR creation"):
            self.publish()
        self.assertEqual(self.events, [])

    def assert_audit_failure(self, error, *flags):
        with self.assertRaises(RuntimeError) as caught:
            self.publish(*flags)
        self.assertIs(caught.exception, error)
        self.assertEqual(self.events, [("stopped", "published", 12)])
        saved = json.loads((self.folder / "state.json").read_text())
        self.assertEqual(saved["phase"], "published")
        self.assertEqual(saved["issue"], 12)
        self.assertEqual(saved["audit_status"], "pending")
        self.assertTrue(saved["pr_url"].endswith("/pull/25"))
        self.assertNotIn("revision_parent", saved)
        self.assertFalse(saved.get("audits"))

    def test_new_run_starts_audit_after_publication(self):
        self.run["audit_status"] = "pending"
        error = RuntimeError("Claude offline")
        with patch.object(artifact_review, "materials", return_value={"diff": "change"}), \
                patch.object(artifact_review, "claude_review", side_effect=error):
            self.assert_audit_failure(error)

    def test_pr_created_then_audit_fetch_fails(self):
        self.run["audit_status"] = "pending"
        error = RuntimeError("PR unavailable")
        with patch.object(artifact_review, "command", side_effect=error) as gh:
            self.assert_audit_failure(error)
            self.assertEqual(gh.call_args.args[:3], ("gh", "pr", "view"))

    def prepare_revision(self):
        self.run.update(revision_parent="old", revision_context="修正の根拠",
                        repository="https://github.example/test/app", issue=12,
                        pr_url="https://github.example/test/app/pull/25", audit_status="revising")
        (self.folder / "revised.md").write_text("修正内容")
        original = self.github
        def github(tool, group, action, *args):
            if group == "pr" and action == "view":
                return json.dumps(dict(state="OPEN", headRefOid="old", baseRefName="main",
                                       headRefName="feature/test"))
            if group == "pr" and action == "edit":
                self.assertEqual(args[0], self.run["pr_url"])
                self.assertIn("Closes #12", Path(args[-1]).read_text())
                self.calls.append((group, action, args))
                return ""
            return original(tool, group, action, *args)
        self.github = github
        return ("--body", str(self.folder / "revised.md"))

    def test_pr_updated_then_audit_fetch_fails(self):
        flags = self.prepare_revision()
        error = RuntimeError("PR unavailable")
        with patch.object(artifact_review, "command", side_effect=error) as gh:
            self.assert_audit_failure(error, *flags)
            self.assertEqual(gh.call_args.args[:3], ("gh", "pr", "view"))

    def test_revision_updates_original_pr_then_reviews_again(self):
        flags = self.prepare_revision()
        with patch.object(flow, "audit") as audit:
            self.publish(*flags)
            audit.assert_called_once_with(self.folder, self.run, "修正の根拠")
        self.assertEqual([action for _, action, _ in self.calls], ["view", "edit"])
        self.assertEqual(self.events, [])

    def prepare_versioned_revision(self):
        from test_quality import AFTER_FAILURE, EVIDENCE

        flags = self.prepare_revision()
        self.run["quality_version"] = 2
        evidence = EVIDENCE.replace("### ソース比較\n", AFTER_FAILURE + "### ソース比較\n")
        (self.folder / self.run["artifacts"]["commit-prep"]).write_text("## テスト結果\n" + evidence)
        path = Path(flags[1])
        path.write_text(f"## テスト\n\n{evidence}\n## 手動追記\n- [x] 確認済み\n\nCloses #12")
        return flags, path

    def test_revision_rejects_missing_evidence_before_publication_side_effects(self):
        flags, path = self.prepare_versioned_revision()
        text = path.read_text()
        awaiting = self.run.copy()
        tests = text.split("## 手動追記")[0]
        for snippet, message in (
            ("- **結果**：1件失敗\n", "変更前の確認の結果"),
            ("- 結果: 2件失敗\n", "変更後の自動テストの結果"),
            (tests, "変更前の確認"),
        ):
            for replacement in ("", f"<!--\n{snippet}-->\n"):
                with self.subTest(message=message, replacement=replacement):
                    self.run = awaiting.copy()
                    self.pushes.clear()
                    self.calls.clear()
                    edited = text.replace(snippet, replacement)
                    path.write_text(edited)
                    with patch.object(flow, "save") as save, patch.object(flow, "audit") as audit, \
                            patch.object(self, "github", wraps=self.github) as gh:
                        with self.assertRaisesRegex(ValueError, f"テストの{message}"):
                            self.publish(*flags)
                    save.assert_not_called()
                    audit.assert_not_called()
                    gh.assert_not_called()
                    self.assertEqual(self.run["phase"], "awaiting-publish")
                    self.assertEqual(self.pushes, [])
                    self.assertEqual(self.calls, [])
                    self.assertFalse((self.folder / "state.json").exists())
                    self.assertEqual(path.read_text(), edited)

    def test_revision_preserves_complete_evidence_and_manual_body(self):
        flags, path = self.prepare_versioned_revision()
        original = self.github
        expected = "<!-- 編集メモ -->\n\n記号の例 `開始\n続き <!--`\n\n" + path.read_text()
        path.write_text(expected)

        def github(tool, group, action, *args):
            if (group, action) == ("pr", "edit"):
                body = Path(args[-1]).read_text()
                self.assertEqual(body, expected)
                self.assertEqual(body.count("Closes #12"), 1)
            return original(tool, group, action, *args)

        self.github = github
        with patch.object(flow, "audit"):
            self.publish(*flags)
        self.assertEqual([action for _, action, _ in self.calls], ["view", "edit"])
        self.assertEqual(len(self.pushes), 1)
        self.assertEqual(path.read_text(), expected)

    def test_versioned_impact_notes_follow_display_evidence_and_checklist(self):
        from publication import render, section
        from quality import missing_evidence
        from test_quality import EVIDENCE

        prep = self.folder / "commit-prep-2.md"
        for state, checks, note, checklist in (
            ("未実施", "なし", True, False),
            ("未実施", "- [ ] iPad で表示", True, True),
            ("実施", "- [ ] 別の端末で表示", True, True),
            ("実施", "- [x] iPad で表示", False, True),
            ("対象外", "画面なし", False, False),
        ):
            with self.subTest(state=state, checks=checks):
                evidence = EVIDENCE
                if state == "実施":
                    evidence = evidence.replace("- 状態: 未実施\n- 理由: 端末なし",
                                                "- 状態: 実施\n- 対象: iPhone\n- 結果: 正常表示")
                elif state == "対象外":
                    evidence = evidence.replace("- 状態: 未実施\n- 理由: 端末なし",
                                                "- 状態: 対象外\n- 理由: CLI に画面なし")
                    evidence = evidence.replace("- 状態: 実施\n- 比較元: 基準 abc123 の style.css\n"
                                                "- 対象: style.css\n- 結果: 一致",
                                                "- 状態: 対象外\n- 理由: 比較元の指定なし")
                self.assertEqual(missing_evidence(evidence), [])
                prep.write_text("## 影響範囲と互換性\n設定を変更\n## テスト結果\n" + evidence
                                + "\n## 実機確認\n" + checks)
                result = render(self.folder, dict(self.run, quality_version=2), ["items.py"], "subject")
                impact = section(result["body"], "影響範囲と互換性")
                self.assertEqual(impact.count("実表示の未確認項目"), int(note))
                self.assertEqual("「動作確認（人間担当）」" in impact, note and checklist)
                self.assertEqual(bool(section(result["body"], "動作確認（人間担当）")), checklist)
                self.assertIn(f"- 状態: {state}",
                              section(section(result["body"], "テスト"), "ブラウザ・実機での確認", level=3))
