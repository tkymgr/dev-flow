import json
from pathlib import Path
import sys
import tempfile
from textwrap import indent
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from quality import validate, validate_handoff


class QualityTests(unittest.TestCase):
    def test_short_placeholder_cannot_advance(self):
        report = "## 依頼要約\n設定を読めるようにする\n## 目的\n互換性\n## 対象範囲\nTODO\n## 不明点\nなし"
        with self.assertRaisesRegex(ValueError, "対象範囲"):
            validate("intake", report)
        validate("intake", report.replace("TODO", "設定モデル"))

    def test_approval_must_agree_with_report(self):
        review = ("## 判定\n要修正\n## 指摘事項\n既定値が異なる\n## スコープ外変更\nなし\n"
                  "## テスト評価\n未確認\n## 確認根拠\n設定を確認\n## 未確認事項\n実機")
        with self.assertRaisesRegex(ValueError, "承認判定"):
            validate("reviewer", review, "approve")
        validate("reviewer", review, "fix")
        validate("reviewer", "仕様に確認が必要", "stop")

    def test_manual_checks_cannot_disappear(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "request.md").write_text("## 実機確認（人間担当）\n- [ ] iPad で確認")
            plan = "## 10. 実機確認\n- [ ] iPad で確認"
            (folder / "planner-1.md").write_text(plan)
            run = {"artifacts": {"planner": "planner-1.md"}}
            for role in ("planner", "commit-prep"):
                with self.assertRaisesRegex(ValueError, "実機確認"):
                    validate_handoff(folder, run, role, "## 実機確認\n不要")
                validate_handoff(folder, run, role, plan)

    def test_fresh_publication_validates_the_final_files_and_review(self):
        from publication import render
        from quality import REQUIRED, validate_publication

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "request.md").write_text("# 設定を追加")
            run = dict(id="abcdef123456", worktree="/repo", phase="awaiting-commit",
                       quality_version=1, artifacts={})
            values = {"判定": "承認", "確認根拠": "デコード経路で欠損時の挙動を確認",
                      "テスト評価": "正常系と境界値を確認", "実機確認": "- [ ] 既存アカウントで確認",
                      "テスト結果": "単体テストが成功", "コミットメッセージ案": "設定を追加"}
            for role, headings in REQUIRED.items():
                name = f"{role}-1.md"
                run["artifacts"][role] = name
                content = ["# 設定を追加"]
                for label in headings:
                    content.extend([f"## {label}", values.get(label, f"{label}の記録")])
                (folder / name).write_text("\n".join(content))

            files = ["Model.swift", "Tests.swift"]
            copy = render(folder, run, files, "subject")
            self.assertIn(values["確認根拠"], copy["body"])
            self.assertIn(values["実機確認"], copy["body"])
            self.assertIn("完了条件の記録", copy["issue_body"])
            validate_publication(folder, run, files, copy)
            with self.assertRaisesRegex(ValueError, "Tests.swift"):
                validate_publication(folder, run, files, dict(copy, body=copy["body"].replace("Tests.swift", "")))
            with self.assertRaisesRegex(ValueError, "動作確認"):
                validate_publication(folder, run, files, dict(copy, body=copy["body"].split("## 動作確認")[0]))


EVIDENCE = """### 変更前の確認
- **状態**：実施
- **対象**：基準 abc123 の tests/test_items.py
- **コマンド**：python3 tests/test_items.py
- **結果**：1件失敗
- コマンド: python3 tests/test_legacy.py
- 結果: 3件成功
### 変更後の自動テスト
- 状態: 実施
- 対象: 最終差分
- コマンド: python3 tests/test_items.py
- 結果: 全件成功
### ソース比較
- 状態: 実施
- 比較元: 基準 abc123 の style.css
- 対象: style.css
- 結果: 一致
### ブラウザ・実機での確認
- 状態: 未実施
- 理由: 端末なし
### 未確認事項
画面表示
"""

AFTER_FAILURE = "- 対象: 回帰ケース\n- コマンド: python3 tests/test_regression.py\n- 結果: 2件失敗\n"


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        from quality import REQUIRED

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        (self.folder / "request.md").write_text("# 設定の修正")
        self.run = dict(id="abcdef123456", worktree="/Users/test/app", phase="awaiting-commit",
                        quality_version=2, baseline="current-base", artifacts={})
        values = {"テスト結果": EVIDENCE, "判定": "承認", "実機確認": "- [ ] iPad で表示",
                  "コミットメッセージ案": "設定を修正"}
        for role, headings in REQUIRED.items():
            self.run["artifacts"][role] = f"{role}.md"
            body = "".join(f"## {label}\n{values.get(label, '確認済み')}\n" for label in headings)
            self.path(role).write_text("# 設定の修正\n" + body)

    def path(self, role):
        return self.folder / self.run["artifacts"][role]

    def test_report_requires_evidence_for_both_roles(self):
        omissions = (
            ("### ソース比較\n", "ソース比較"),
            ("- **状態**：実施\n", "変更前の確認の状態"),
            ("- コマンド: python3 tests/test_items.py\n", "変更後の自動テストのコマンド"),
            ("- 結果: 全件成功\n", "変更後の自動テストの結果"),
            ("- 比較元: 基準 abc123 の style.css\n", "ソース比較の比較元"),
            ("- 理由: 端末なし\n", "ブラウザ・実機での確認の理由"),
            ("画面表示\n", "未確認事項"),
        )
        for role in ("builder", "commit-prep"):
            report = self.path(role).read_text()
            validate(role, report, version=2)
            for snippet, message in omissions:
                with self.subTest(role=role, snippet=snippet), self.assertRaisesRegex(ValueError, message):
                    validate(role, report.replace(snippet, ""), version=2)

    def test_invalid_state_and_placeholder_values(self):
        report = self.path("builder").read_text()
        with self.assertRaisesRegex(ValueError, "変更前の確認の状態"):
            validate("builder", report.replace("**状態**：実施", "**状態**：成功"), version=2)
        for value in ("", "TODO", "TBD", "未記入", "<結果>"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "変更前の確認の結果"):
                validate("builder", report.replace("1件失敗", value), version=2)

    def test_fenced_examples_do_not_satisfy_report_or_publication_headings(self):
        from publication import render
        from quality import validate_publication

        files = ["items.py"]
        copy = render(self.folder, self.run, files, "subject")
        for opening, closing in (("```markdown", "```"), ("  ~~~~markdown", "  ~~~~~"), ("````markdown\n```", "````")):
            fenced = f"{opening}\n{EVIDENCE}{closing}\n"
            for role in ("builder", "commit-prep"):
                report = self.path(role).read_text().replace(EVIDENCE, fenced)
                with self.subTest(opening=opening, role=role), self.assertRaisesRegex(ValueError, "変更前の確認"):
                    validate(role, report, version=2)
            body = copy["body"].replace(EVIDENCE.strip(), fenced.strip("\n"))
            with self.subTest(opening=opening, role="publication"), self.assertRaisesRegex(ValueError, "テストの変更前の確認"):
                validate_publication(self.folder, self.run, files, dict(copy, body=body))

    def test_comments_cannot_supply_report_headings_or_fields(self):
        for role in ("builder", "commit-prep"):
            report = self.path(role).read_text()
            for snippet in ("## テスト結果", "### ソース比較", "- 結果: 全件成功", "画面表示"):
                with self.subTest(role=role, snippet=snippet), self.assertRaises(ValueError):
                    validate(role, report.replace(snippet, f"<!--\n{snippet}\n-->"), version=2)

    def test_comment_boundaries_and_literal_markers(self):
        report = self.path("builder").read_text()
        hidden = report.replace(EVIDENCE, "<!--\n" + EVIDENCE + "-->\n").replace("## テスト結果\n", "## テスト結果 ")
        with self.assertRaisesRegex(ValueError, "変更前の確認"):
            validate("builder", hidden, version=2)
        examples = "```html\n<!--\n```\n    <!--\n例 `<!--`\n<!--\n~~~\n-->\n"
        validate("builder", report.replace(EVIDENCE, examples + EVIDENCE), version=2)

    def test_fenced_fields_do_not_count_as_evidence(self):
        prep = self.path("commit-prep").read_text()
        report = prep.replace("- 比較元: 基準 abc123 の style.css", "```markdown\n- 比較元: 基準 abc123 の style.css\n```")
        with self.assertRaisesRegex(ValueError, "ソース比較の比較元"):
            validate("commit-prep", report, version=2)
        report = prep.replace("- **結果**：1件失敗", "~~~\n- **結果**：1件失敗\n~~~")
        validate("commit-prep", report, version=2)
        with self.assertRaisesRegex(ValueError, "変更前の確認の結果"):
            validate_handoff(self.folder, self.run, "commit-prep", report)

    def test_indented_failure_does_not_count_in_handoff(self):
        prep = self.path("commit-prep").read_text()
        line = "- **結果**：1件失敗"
        for prefix in ("    ", "\t", " \t", "  \t", "   \t"):
            with self.subTest(prefix=prefix):
                report = prep.replace(line, f"\n{prefix}{line}\n")
                validate("commit-prep", report, version=2)
                with self.assertRaisesRegex(ValueError, "変更前の確認の結果"):
                    validate_handoff(self.folder, self.run, "commit-prep", report)

    def test_indented_first_field_does_not_count_in_report(self):
        report = self.path("builder").read_text()
        line = "- **状態**：実施"
        for prefix in ("    ", "\t"):
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, "変更前の確認の状態"):
                validate("builder", report.replace(line, f"\n{prefix}{line}\n"), version=2)

    def test_indented_evidence_headings_do_not_count(self):
        from publication import render
        from quality import validate_publication

        files = ["items.py"]
        copy = render(self.folder, self.run, files, "subject")
        for prefix in ("    ", "\t"):
            example = indent(EVIDENCE, prefix)
            for role in ("builder", "commit-prep"):
                report = self.path(role).read_text().replace(EVIDENCE, "\n" + example)
                with self.subTest(prefix=prefix, role=role), self.assertRaisesRegex(ValueError, "変更前の確認"):
                    validate(role, report, version=2)
            body = copy["body"].replace(EVIDENCE.strip(), example.rstrip())
            with self.subTest(prefix=prefix, role="publication"), self.assertRaisesRegex(ValueError, "テストの変更前の確認"):
                validate_publication(self.folder, self.run, files, dict(copy, body=body))

    def test_indented_unverified_content_does_not_count(self):
        from publication import render
        from quality import validate_publication

        files = ["items.py"]
        copy = render(self.folder, self.run, files, "subject")
        for prefix in ("    ", "\t"):
            example = f"\n{prefix}画面表示"
            for role in ("builder", "commit-prep"):
                report = self.path(role).read_text().replace("画面表示", example)
                with self.subTest(prefix=prefix, role=role), self.assertRaisesRegex(ValueError, "未確認事項"):
                    validate(role, report, version=2)
            body = copy["body"].replace("画面表示", example)
            with self.subTest(prefix=prefix, role="publication"), self.assertRaisesRegex(ValueError, "テストの未確認事項"):
                validate_publication(self.folder, self.run, files, dict(copy, body=body))

    def test_evidence_accepts_up_to_three_leading_spaces(self):
        for width in range(4):
            with self.subTest(width=width):
                for role in ("builder", "commit-prep"):
                    report = self.path(role).read_text().replace("\n- ", "\n" + " " * width + "- ")
                    validate(role, report, version=2)
                validate_handoff(self.folder, self.run, "commit-prep", report)

    def test_handoff_requires_every_baseline_value_in_its_own_section(self):
        prep = self.path("commit-prep").read_text()
        for line, label in (
            ("- **対象**：基準 abc123 の tests/test_items.py", "対象"),
            ("- コマンド: python3 tests/test_legacy.py", "コマンド"),
            ("- **結果**：1件失敗", "結果"),
        ):
            report = prep.replace(line + "\n", "").replace("### ソース比較\n", f"### ソース比較\n{line}\n")
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, f"変更前の確認の{label}"):
                validate_handoff(self.folder, self.run, "commit-prep", report)
        with self.assertRaisesRegex(ValueError, "変更前の確認の状態"):
            validate_handoff(self.folder, self.run, "commit-prep", prep.replace("**状態**：実施", "**状態**：未実施"))

    def test_prep_can_add_a_previously_unrun_baseline(self):
        builder = self.path("builder")
        text = builder.read_text()
        for status in ("未実施", "対象外"):
            with self.subTest(status=status):
                start = text.index("### 変更前の確認")
                end = text.index("### 変更後の自動テスト")
                report = text[:start] + f"### 変更前の確認\n- 状態: {status}\n- 理由: 実行環境なし\n" + text[end:]
                validate("builder", report, version=2)
                builder.write_text(report)
                validate_handoff(self.folder, self.run, "commit-prep", self.path("commit-prep").read_text())

    def with_after_failure(self):
        for role in ("builder", "commit-prep"):
            path = self.path(role)
            path.write_text(path.read_text().replace("### ソース比較\n", AFTER_FAILURE + "### ソース比較\n"))
        return self.path("commit-prep").read_text()

    def test_handoff_requires_every_after_change_value(self):
        prep = self.with_after_failure()
        for line in AFTER_FAILURE.splitlines(keepends=True):
            label = line.split(":", 1)[0][2:]
            report = prep.replace(line, "")
            with self.subTest(label=label):
                validate("commit-prep", report, version=2)
                with self.assertRaisesRegex(ValueError, f"変更後の自動テストの{label}"):
                    validate_handoff(self.folder, self.run, "commit-prep", report)

    def test_handoff_rejects_hidden_or_reclassified_after_change_evidence(self):
        prep = self.with_after_failure()
        failure = "- 結果: 2件失敗\n"
        for report, label in (
            (prep.replace(failure, f"<!--\n{failure}-->\n"), "結果"),
            (prep.replace(failure, f"```markdown\n{failure}```\n"), "結果"),
            (prep.replace(failure + "### ソース比較\n", "### ソース比較\n" + failure), "結果"),
            (prep.replace("### 変更後の自動テスト\n- 状態: 実施",
                          "### 変更後の自動テスト\n- 状態: 未実施\n- 理由: 環境なし"), "状態"),
        ):
            with self.subTest(report=report):
                validate("commit-prep", report, version=2)
                with self.assertRaisesRegex(ValueError, f"変更後の自動テストの{label}"):
                    validate_handoff(self.folder, self.run, "commit-prep", report)

    def test_handoff_preserves_repeated_and_ordered_results_in_both_sections(self):
        prep = self.with_after_failure().replace("- **結果**：1件失敗", "- 結果: 2件失敗")
        for title, first_result, second_result in (
            ("変更前の確認", "- 結果: 2件失敗", "- 結果: 3件成功"),
            ("変更後の自動テスト", "- 結果: 全件成功", "- 結果: 2件失敗"),
        ):
            prefix, header, tail = prep.partition(f"### {title}\n")
            block, next_header, rest = tail.partition("### ")
            suffix = next_header + rest
            duplicate = block.replace(first_result, "- 結果: 2件失敗").replace(second_result, "- 結果: 2件失敗")
            swapped = block.replace(first_result, "{result}").replace(second_result, first_result).replace("{result}", second_result)
            for scenario, expected, actual in (
                ("重複行の欠落", duplicate, duplicate.replace("- 結果: 2件失敗\n", "", 1)),
                ("結果の入れ替え", block, swapped),
            ):
                with self.subTest(title=title, scenario=scenario):
                    self.path("builder").write_text(prefix + header + expected + suffix)
                    report = prefix + header + actual + suffix
                    validate("commit-prep", report, version=2)
                    with self.assertRaisesRegex(ValueError, f"{title}の.*順序.*重複"):
                        validate_handoff(self.folder, self.run, "commit-prep", report)

    def test_handoff_checks_after_change_even_when_baseline_was_unrun(self):
        prep = self.with_after_failure()
        builder = self.path("builder")
        before, start, rest = builder.read_text().partition("### 変更前の確認\n")
        report = (before + start + "- 状態: 未実施\n- 理由: 環境なし\n"
                  + rest[rest.index("### 変更後の自動テスト\n"):])
        validate("builder", report, version=2)
        builder.write_text(report)
        with self.assertRaisesRegex(ValueError, "変更後の自動テストの結果"):
            validate_handoff(self.folder, self.run, "commit-prep", prep.replace("- 結果: 2件失敗\n", ""))

    def test_prep_can_add_a_previously_unrun_after_change_test(self):
        prep = self.with_after_failure()
        builder = self.path("builder")
        before, start, rest = builder.read_text().partition("### 変更後の自動テスト\n")
        remaining = rest[rest.index("### ソース比較\n"):]
        for status in ("未実施", "対象外"):
            with self.subTest(status=status):
                report = before + start + f"- 状態: {status}\n- 理由: 実行対象なし\n" + remaining
                validate("builder", report, version=2)
                builder.write_text(report)
                validate_handoff(self.folder, self.run, "commit-prep", prep)

    def test_generated_pr_requires_complete_prep_evidence_and_keeps_host_additions(self):
        from publication import render, section
        from quality import validate_publication

        prep = self.with_after_failure()
        builder = self.path("builder")
        builder.write_text(builder.read_text().replace("python3 tests/test_regression.py",
                                                      "python3  /Users/test/app/tests/test_regression.py"))
        host_check = "- コマンド: python3 tests/test_host.py\n- 結果: ホストで3件成功\n"
        host_rerun = "- コマンド: python3 tests/test_regression.py\n- 結果: ホストで再実行して成功\n"
        prep = prep.replace(AFTER_FAILURE, host_check + AFTER_FAILURE + host_rerun)
        self.path("commit-prep").write_text(prep)
        files = ["items.py"]
        copy = render(self.folder, self.run, files, "subject")
        validate_publication(self.folder, self.run, files, copy)
        tests = section(copy["body"], "テスト", outside_code=True)
        self.assertIn(host_check + AFTER_FAILURE + host_rerun, tests)
        for line, message in (
            ("- **結果**：1件失敗\n", "変更前の確認の結果"),
            ("- 結果: 2件失敗\n", "変更後の自動テストの結果"),
            ("- 結果: ホストで3件成功\n", "変更後の自動テストの結果"),
        ):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, f"テストの{message}"):
                validate_publication(self.folder, self.run, files, dict(copy, body=copy["body"].replace(line, "")))

    def test_preview_manual_body_checks_latest_prep_evidence(self):
        from flow import parser, publication_copy
        from publication import render, section

        prep = self.with_after_failure().replace("### ソース比較\n", "- 結果: ホストで7件成功\n### ソース比較\n")
        self.run["artifacts"]["commit-prep"] = "commit-prep-2.md"
        self.path("commit-prep").write_text(prep)
        body = render(self.folder, self.run, ["items.py"], "subject")["body"]
        tests = section(body, "テスト", outside_code=True)
        path = self.folder / "manual.md"
        args = parser().parse_args(["preview", self.run["id"], "--body", str(path)])
        run = dict(self.run, tree="approved-tree", branch="feature/test")
        with patch("flow.git", return_value="items.py"):
            for omission, message in (
                ("- **結果**：1件失敗\n", "変更前の確認の結果"),
                ("- 結果: 2件失敗\n", "変更後の自動テストの結果"),
                ("- 結果: ホストで7件成功\n", "変更後の自動テストの結果"),
                ("- 比較元: 基準 abc123 の style.css\n", "ソース比較の比較元"),
                ("- 理由: 端末なし\n", "ブラウザ・実機での確認の理由"),
                ("## テスト\n\n" + tests, "変更前の確認"),
            ):
                for replacement in ("", f"<!--\n{omission}\n-->\n"):
                    with self.subTest(omission=omission, replacement=replacement):
                        edited = body.replace(omission, replacement)
                        path.write_text(edited)
                        with self.assertRaisesRegex(ValueError, f"テストの{message}"):
                            publication_copy(self.folder, run, args)
                        self.assertEqual(path.read_text(), edited)
            manual = "## テスト\n\n" + tests.replace("- 状態: 未実施\n- 理由: 端末なし",
                                                     "- 状態: 実施\n- 対象: iPad\n- 結果: 正常表示")
            manual += "\n\n## 手動追記\n\n- [x] 確認済み\n\nCloses #12"
            path.write_text(manual)
            self.assertEqual(publication_copy(self.folder, run, args)["body"], manual)

    def test_preview_existing_body_legacy_runs_and_missing_prep_stay_editable(self):
        from flow import parser, publication_copy

        manual = "## 概要\n手動追記\n\n## 動作確認（人間担当）\n- [x] 確認済み\n\nCloses #12"
        path = self.folder / "manual.md"
        path.write_text(manual)
        run = dict(self.run, tree="approved-tree", branch="feature/test")
        args = parser().parse_args(["preview", self.run["id"], "--body", str(path)])
        existing = parser().parse_args(["preview", self.run["id"], "--existing-body", str(path)])
        with patch("flow.git", return_value="items.py"):
            for version in (1, 0, None):
                with self.subTest(version=version):
                    legacy = dict(run, quality_version=version)
                    if version is None:
                        del legacy["quality_version"]
                    self.assertEqual(publication_copy(self.folder, legacy, args)["body"], manual)
            body = publication_copy(self.folder, run, existing)["body"]
            for fragment in ("手動追記", "- [x] 確認済み", "Closes #12"):
                self.assertIn(fragment, body)
            self.assertNotIn("### 変更前の確認", body)
            run["artifacts"] = {role: name for role, name in run["artifacts"].items() if role != "commit-prep"}
            self.assertEqual(publication_copy(self.folder, run, args)["body"], manual)

    def test_preview_manual_body_accepts_multiline_inline_code(self):
        from flow import parser, publication_copy

        path = self.folder / "manual.md"
        args = parser().parse_args(["preview", self.run["id"], "--body", str(path)])
        run = dict(self.run, tree="approved-tree", branch="feature/test")
        for memo in (
            "編集メモ `記号\n続き <!--`",
            "編集メモ `記号\n続き <!--\n終わり`",
            "- 編集メモ `記号\n   続き <!--`",
            "編集メモ ``記号\n続き ` <!-- ``",
            "編集メモ `記号\n続き <!--` <!-- 実際のコメント -->",
            "編集メモ `未閉鎖のバッククォート",
        ):
            with self.subTest(memo=memo), patch("flow.git", return_value="items.py"):
                body = f"{memo}\n\n## テスト\n\n{EVIDENCE.rstrip()}"
                path.write_text(body)
                self.assertEqual(publication_copy(self.folder, run, args)["body"], body)
                self.assertEqual(path.read_text(), body)

    def test_preview_multiline_inline_code_does_not_hide_real_comments(self):
        from flow import parser, publication_copy

        path = self.folder / "manual.md"
        args = parser().parse_args(["preview", self.run["id"], "--body", str(path)])
        run = dict(self.run, tree="approved-tree", branch="feature/test")
        evidence = self.with_after_failure()
        tests = "## テスト\n\n" + evidence.split("## テスト結果\n", 1)[1]
        memo = "編集メモ `記号\n続き <!--`"
        for fragment, message in (
            ("- **結果**：1件失敗\n", "変更前の確認の結果"),
            ("- 結果: 2件失敗\n", "変更後の自動テストの結果"),
            (tests, "変更前の確認"),
        ):
            with self.subTest(message=message), patch("flow.git", return_value="items.py"):
                body = tests.replace(fragment, f"{memo} <!--\n{fragment}-->\n")
                path.write_text(body)
                with self.assertRaisesRegex(ValueError, f"テストの{message}"):
                    publication_copy(self.folder, run, args)
                self.assertEqual(path.read_text(), body)

    def test_inline_code_delimiters_stop_at_markdown_boundaries(self):
        from publication import section

        tests = f"## テスト\n\n{EVIDENCE}"
        for memo in (
            "編集メモ ``記号 <!-- 終わり `",
            "編集メモ ``記号\n続き <!-- 終わり `",
            "## 編集メモ `記号\n続き <!-- 終わり `",
            "| 編集メモ `記号 |\n続き <!-- 終わり `",
            *(f"編集メモ `記号\n{' ' * width}<!-- 終わり `" for width in range(4)),
        ):
            with self.subTest(memo=memo):
                self.assertEqual(section(f"{memo}\n\n{tests}", "テスト", outside_code=True), "")

        for boundary in (
            "", " \t", "## 見出し", "===", "---", "- - -", "***", "_ _ _",
            "```\n```", "~~~\n~~~", "    コード", "\tコード",
            "- 次の項目", "+ 次の項目", "* 次の項目", "1. 次の項目", "2) 次の項目",
            "> 引用", "| 表 |",
        ):
            with self.subTest(boundary=boundary):
                body = f"編集メモ `記号\n{boundary}\n続き <!-- 終わり `\n\n{tests}"
                self.assertEqual(section(body, "テスト", outside_code=True), "")

    def test_multiline_inline_code_mask_preserves_offsets(self):
        from publication import mask_code_blocks

        memo = "編集メモ `記号\n続き <!--`"
        first, second = "<!-- 実際のコメント", "~~~ -->"
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=repr(newline)):
                text = f"{memo} {first}\n{second} 残す\n\n## テスト\n{EVIDENCE}"
                expected = text.replace(first, " " * len(first)).replace(second, " " * len(second))
                self.assertEqual(mask_code_blocks(text.replace("\n", newline)), expected.replace("\n", newline))

    def test_publication_retains_failed_baseline_and_requires_evidence_headings(self):
        from publication import render, section
        from quality import validate_publication

        builder = self.path("builder")
        prep = self.path("commit-prep")
        builder.write_text(builder.read_text().replace("python3 tests/test_items.py", "python3  /Users/test/app/tests/test_items.py"))
        prep.write_text(prep.read_text().replace("### 未確認事項\n画面表示", "### 未確認事項\n画面表示。詳細は /tmp/test.log"))
        copy = render(self.folder, self.run, ["items.py"], "subject")
        validate_publication(self.folder, self.run, ["items.py"], copy)
        tests = section(copy["body"], "テスト")
        self.assertIn("1件失敗", section(tests, "変更前の確認", level=3))
        self.assertIn("全件成功", section(tests, "変更後の自動テスト", level=3))
        self.assertNotIn("/Users/", tests)
        self.assertNotIn("/tmp/", tests)
        with self.assertRaisesRegex(ValueError, "テストのソース比較"):
            validate_publication(self.folder, self.run, ["items.py"],
                                 dict(copy, body=copy["body"].replace("### ソース比較\n", "")))

    def test_versioned_pr_and_artifact_review_use_the_validated_test_report(self):
        import artifact_review
        from publication import render, section
        from quality import validate_publication

        prep = self.path("commit-prep")
        report = prep.read_text()
        run = dict(self.run, commit="after", branch="feature/test", base="main",
                   pr_url="https://github.example/test/app/pull/25")
        pr = dict(url=run["pr_url"], isCrossRepository=False, headRefOid="after",
                  headRefName=run["branch"], baseRefName=run["base"])
        files = ["items.py"]
        example = EVIDENCE.replace("1件失敗", "例の成功結果")
        for name, heading, content in (
            ("先行する成功結果", f"## 検証結果\n{example}\n", EVIDENCE),
            ("先行する要約", "## 検証結果\n短い要約\n", EVIDENCE),
            ("前後のコード例", f"```markdown\n## テスト結果\n{example}```\n",
             EVIDENCE.replace("- 結果: 一致", "- 結果: 一致\n~~~markdown\n## 例の見出し\n- 状態: 対象外\n~~~")),
            ("字下げしたコード例", "",
             EVIDENCE.replace("- 結果: 一致", "- 結果: 一致\n\n    ### 例の見出し\n    - 状態: 対象外")),
        ):
            with self.subTest(name=name):
                prep.write_text(f"{heading}\n{report.replace(EVIDENCE, content)}")
                copy = render(self.folder, run, files, "subject")
                validate_publication(self.folder, run, files, copy)
                with patch.object(artifact_review, "command", return_value=json.dumps(pr)), \
                        patch.object(artifact_review, "git", return_value="diff"):
                    data = artifact_review.materials(self.folder, run)
                self.assertEqual(content.strip(), section(copy["body"], "テスト", outside_code=True))
                self.assertEqual(content.strip(), data["verification"])

        prep.write_text(f"## 検証結果\n旧版の要約\n\n{report}")
        copy = render(self.folder, dict(run, quality_version=1), files, "subject")
        self.assertEqual("旧版の要約", section(copy["body"], "テスト"))

    def test_stop_and_fix_require_no_evidence(self):
        validate("builder", "停止の理由", "stop", version=2)
        for verdict in ("fix", "stop"):
            validate("reviewer", "判定の理由", verdict, version=2)

    def test_legacy_reports_pass_publication_and_keep_single_line_test_result(self):
        from flow import parser, publication_copy
        from publication import section

        for role in ("builder", "commit-prep"):
            path = self.path(role)
            path.write_text(path.read_text().replace(EVIDENCE, "単体テストが成功\n"))
        args = parser().parse_args(["preview", self.run["id"]])
        for version in (1, 0, None):
            with self.subTest(version=version):
                run = dict(self.run, quality_version=version, tree="approved-tree", branch="feature/test")
                if version is None:
                    del run["quality_version"]
                with patch("flow.git", return_value="items.py"):
                    copy = publication_copy(self.folder, run, args)
                self.assertEqual(section(copy["body"], "テスト"), "単体テストが成功")

    def test_prompt_includes_initial_baseline_and_versioned_instructions(self):
        from role_runner import make_prompt

        for role in ("builder", "reviewer", "commit-prep"):
            with self.subTest(role=role):
                run = dict(self.run, artifacts={})
                prompt = make_prompt(self.folder, dict(run, quality_version=1), role, "", ())
                self.assertNotIn("current-base", prompt)
                self.assertNotIn("### 変更前の確認", prompt)
                prompt = make_prompt(self.folder, run, role, "", ())
                self.assertIn("current-base", prompt)
                prompt = make_prompt(self.folder, dict(run, original_baseline="initial-base"), role, "", ())
                self.assertIn("initial-base", prompt)
                self.assertNotIn("current-base", prompt)
                if role != "reviewer":
                    self.assertIn("### 変更前の確認", prompt)
                else:
                    self.assertIn("「テスト評価」で変更前後", prompt)
        self.assertIn("「テスト方針」で変更前", make_prompt(self.folder, dict(self.run, artifacts={}), "planner", "", ()))
