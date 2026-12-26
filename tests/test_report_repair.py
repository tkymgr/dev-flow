"""End-to-end checks using real CLI boundaries with deterministic offline role output."""
import json
import sys
import unittest

import test_background as fixture
from test_quality import EVIDENCE
from quality import assemble_report


class AssemblyTests(unittest.TestCase):
    def test_explicit_approval_only(self):
        for decision in ("fix", "stop"):
            text = "承認。例\n## 判定\n再確認"
            self.assertEqual(assemble_report(None, {}, "reviewer", decision, text), text)
        for text in ("## 判定\n要修正", "承認。\n## 判定\n要修正", "## 判定\n未確認"):
            self.assertEqual(assemble_report(None, {}, "reviewer", "approve", text), text)
        report = assemble_report(None, {}, "reviewer", "approve", "承認。概要\n## 判定\n正常")
        self.assertEqual(report, "概要\n## 判定\n承認。\n正常")

    def test_exact_evidence_and_separate_observations(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            run = dict(quality_version=2, artifacts={"builder": "builder.md"})
            evidence = EVIDENCE.replace("1件失敗", "1件失敗\n- **結果**：1件失敗")
            (folder / "builder.md").write_text("## テスト結果\n" + evidence, encoding="utf-8")
            draft = "## テスト結果\n{{BUILDER_TESTS}}\n## 追加検証\n失敗あり"
            report = assemble_report(folder, run, "commit-prep", "complete", draft)
            self.assertEqual(report, draft.replace("{{BUILDER_TESTS}}", evidence))
            self.assertNotIn("{{BUILDER_TESTS}}", report)
            self.assertEqual(assemble_report(folder, run, "commit-prep", "stop", draft), draft)
            (folder / "builder.md").write_text("incomplete", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                assemble_report(folder, run, "commit-prep", "complete", draft)


@unittest.skipIf(sys.platform == "win32", "POSIX fixtures")
class AutoRepairTests(unittest.TestCase):
    setUp = fixture.Background.setUp
    data = fixture.Background.data
    cli = fixture.Background.cli
    git = fixture.Background.git
    state = fixture.Background.state

    def alter(self, name, code):
        path = self.root / name
        path.write_text(path.read_text().replace("usage = dict(", code + "\nusage = dict("))

    def test_combined_run_and_repair(self):
        self.git("switch", "-q", "main")
        for tool in ("codex", "claude", "gh"):
            binary = self.root / tool
            if tool == "gh":
                binary.write_text("#!/bin/sh\nexit 1\n")
                binary.chmod(0o700)
            else:
                binary.write_text(binary.read_text().replace("prompt = sys.stdin.read()", """
if sys.argv[1] in ("login", "auth"):
    sys.exit(0)
prompt = sys.stdin.read()"""))
        self.alter("claude", """
if role == "commit-prep":
    data["report"] = report.replace((root / "evidence").read_text(), "{{BUILDER_TESTS}}\\n")
    if "報告書の不足" not in prompt:
        data["report"] = data["report"].replace("## テストケースと期待結果", "## omitted")""")
        data = self.data("start", "--text", "test", "--branch", "feature/combined", "--run")
        self.assertEqual(data["phase"], "awaiting-commit")
        self.assertEqual(data["retries"], 0)
        self.assertEqual(data["role_models"][-1]["report_repair"], 1)
        folder = self.directory / data["id"]
        self.assertIn(fixture.TEST_EVIDENCE.strip(), (folder / data["artifacts"]["commit-prep"]).read_text())
        self.assertEqual(self.git("rev-parse", "HEAD"), data["baseline"])
        self.assertFalse(self.git("diff", "--cached", "--name-only"))

    def test_exhaustion_is_bounded(self):
        (self.repo / "mode").write_text("short")
        self.cli("run-role", self.id, fail=True)
        state = self.state()
        self.assertEqual([m.get("report_repair", 0) for m in state["role_models"]], [0, 1, 2])
        self.assertEqual(state["phase"], "intake")
        self.assertIn("不足", state["report_error"])
        self.assertEqual(len(list(self.folder.glob("intake-*.response*.md"))), 3)

    def test_builder_repair_is_read_only(self):
        self.alter("codex", """
if role == "builder" and "報告書の不足" not in prompt:
    data["report"] = "不足" """)
        for _ in range(3):
            data = self.data("run-role", self.id)
        args = json.loads((self.root / "builder.argv").read_text())
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertNotIn("--add-dir", args)
        self.assertEqual(data["phase"], "reviewer")

    def test_changed_verdict_stops(self):
        self.alter("codex", """
if role == "reviewer":
    if "報告書の不足" not in prompt:
        data["report"] = "不足"
    else:
        data["decision"] = "fix" """)
        self.cli("run", self.id, "--foreground", fail=True)
        state = self.state()
        self.assertEqual(state["phase"], "reviewer")
        self.assertIn("判定", state["report_error"])
        self.assertEqual(state["retries"], 0)

    def test_combined_denial_leaves_no_new_run(self):
        self.git("switch", "-q", "main")
        for tool in ("codex", "claude", "gh"):
            command = self.root / tool
            command.write_text("#!/bin/sh\nexit 1\n")
            command.chmod(0o755)
        error = self.cli("start", "--text", "test", "--branch", "feature/denied", "--run", fail=True)
        report = json.loads(error.splitlines()[0])
        self.assertFalse(report["ready"])
        self.assertEqual(report["permissions"]["builder_write"], [str(self.repo)])
        self.assertIn(str(self.repo / ".git"), report["permissions"]["host_write"])
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertEqual(list(self.directory.glob("*/state.json")), [self.folder / "state.json"])

    def test_stop_does_not_retry(self):
        (self.repo / "mode").write_text("stop")
        self.cli("run-role", self.id, fail=True)
        state = self.state()
        self.assertEqual(len(state["role_models"]), 1)
        self.assertEqual(state["role_models"][0]["decision"], "stop")
        self.assertNotIn("report_error", state)
