"""Provider selection and offline CLI contracts."""
from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_background as fixture
import artifact_review
import role_runner as runner
import execution

TEMPLATES = runner.SKILL / "templates"


class ProviderTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.temp = Path(scratch)

    def test_recommended_and_legacy(self):
        settings = runner.load_models()
        choices = [runner.model_for(settings, role, "通常", 0) for role in runner.AI_ROLES]
        self.assertEqual([c["tier"] for c in choices],
                         ["haiku", "opus", "standard", "standard", "haiku", "haiku", "opus"])
        self.assertEqual(choices[1]["model"], "claude-opus-5-6")
        self.assertEqual(choices[0]["model"], "claude-haiku-5-5")
        self.assertEqual(runner.model_for(settings, "builder", "通常", 1)["tier"], "standard-high")
        legacy = runner.load_models(legacy=True)
        for role in runner.ROLES:
            self.assertEqual(runner.model_for(legacy, role, None, 0)["provider"], "codex")
        self.assertEqual(runner.model_for(legacy, "artifact-reviewer", None, 0)["model"], "")

    def test_reviewer_difficulty_is_independent_of_builder_retries(self):
        settings = runner.load_models()
        for difficulty, builder, reviewer, effort in (
            ("単純", "light", "standard-low", "low"),
            ("軽め", "standard-low", "standard-low", "low"),
            ("通常", "standard", "standard", "medium"),
            ("重め", "standard-high", "standard", "medium"),
            ("難解", "deep", "deep", "medium"),
            (None, "standard", "standard", "medium"),
        ):
            with self.subTest(difficulty=difficulty):
                self.assertEqual(runner.model_for(settings, "builder", difficulty, 0)["tier"], builder)
                model = "gpt-6.3-astra" if difficulty == "難解" else "gpt-6.2-sol"
                for retries in (0, 1, 3):
                    self.assertEqual(runner.model_for(settings, "reviewer", difficulty, retries),
                                     dict(tier=reviewer, provider="codex", model=model, effort=effort))
                    audit = runner.model_for(settings, "artifact-reviewer", difficulty, retries)
                    self.assertEqual(audit["model"], "claude-opus-5-6")

    def test_reviewer_override_and_legacy(self):
        override = self.temp / "override.toml"
        override.write_text('[roles]\nreviewer="opus"')
        settings = runner.load_models(override)
        self.assertEqual(runner.model_for(settings, "reviewer", "単純", 0)["tier"], "opus")
        legacy = runner.load_models(legacy=True)
        self.assertEqual(runner.model_for(legacy, "reviewer", "単純", 0)["tier"], "deep")

    def test_presets(self):
        for provider in ("claude", "codex"):
            settings = runner.load_models(TEMPLATES / f"models-{provider}.toml")
            for role in runner.AI_ROLES:
                for difficulty in settings["difficulty"]["levels"]:
                    self.assertEqual(runner.model_for(settings, role, difficulty, 3)["provider"], provider)
        settings = runner.load_models(TEMPLATES / "models-mixed.toml")
        self.assertEqual(runner.model_for(settings, "builder", "通常", 0)["tier"], "sonnet")
        self.assertEqual(runner.model_for(settings, "builder", "通常", 1)["tier"], "opus")
        self.assertEqual(runner.model_for(settings, "reviewer", "通常", 1)["provider"], "codex")
        self.assertEqual(runner.model_for(settings, "intake", None, 0)["model"], "claude-haiku-5-5")

    def test_project_and_run_overrides(self):
        project = self.temp / "docs/prompts"
        project.mkdir(parents=True)
        (project / "models.toml").write_text('[roles]\nplanner="light"\nbuilder={provider="codex",model="old"}')
        override = self.temp / "override.toml"
        override.write_text('[roles.builder]\nprovider="claude"\nmodel="claude-opus-5-6"\neffort="high"')
        with chdir(self.temp):
            settings = runner.load_models(override)
        self.assertEqual(runner.model_for(settings, "planner", None, 0)["provider"], "codex")
        builder = runner.model_for(settings, "builder", "単純", 2)
        self.assertEqual(runner.model_args(builder), ["--model", "claude-opus-5-6", "--effort", "high"])
        os.environ["DEV_FLOW_BUILDER_MODEL"] = "local-model"
        self.assertEqual(runner.model_for(settings, "builder", None, 0)["model"], "local-model")

    def test_reject_invalid_model_settings(self):
        override = self.temp / "override.toml"
        for value in ('[roles.reviewer]\ndefault="standard"\nlevels={"通常"="missing"}',
                      '[roles.reviewer]\ndefault="standard"\nlevels={"不明"="light"}',
                      '[roles]\nunknown="opus"', '[roles]\nplanner="missing"',
                      '[roles]\nreviewer={provider="other",model="x"}', '[difficulty]\nescalation=["missing"]'):
            override.write_text(value)
            with self.assertRaises(RuntimeError):
                runner.load_models(override)

    def test_audit_uses_selected_model_and_isolated_directory(self):
        run = dict(id="012345abcdef", phase="published", commit="abc", audit_status="pending")
        for provider in ("claude", "codex"):
            settings = runner.load_models(TEMPLATES / f"models-{provider}.toml")
            state = run | {"model_settings": settings}

            def invoke(args, **kwargs):
                self.assertTrue(Path(kwargs["cwd"]).is_dir())
                self.assertNotEqual(Path(kwargs["cwd"]), self.temp)
                self.assertIn("changes", kwargs["input"])
                self.assertEqual(args[args.index("--model")+1],
                                 "claude-opus-5-6" if provider == "claude" else "gpt-6.3-astra")
                if provider == "codex":
                    self.assertIn("--ignore-user-config", args)
                    self.assertIn("read-only", args)
                    self.assertIn("shell_tool", args)
                    Path(args[args.index("--output-last-message")+1]).write_text("APPROVE\nok")
                    raw = dict(type="turn.completed", usage=dict(input_tokens=8))
                else:
                    self.assertEqual(args[args.index("--tools")+1], "")
                    raw = dict(result="APPROVE\nok", usage=dict(input_tokens=8))
                return subprocess.CompletedProcess(args, 0, json.dumps(raw))

            with patch.object(artifact_review, "materials", return_value=dict(pr=dict(state="OPEN"), diff="changes")), \
                    patch.object(artifact_review, "provider_command", side_effect=lambda args: args), \
                    patch.object(subprocess, "run", side_effect=invoke), patch("notifications.emit"):
                artifact_review.audit(self.temp, state)
            self.assertEqual(state["audits"][0]["provider"], provider)
            self.assertEqual(state["role_models"][0]["input_tokens"], 8)
            self.assertEqual(state["last_notification"]["event"], "awaiting-merge")

    def test_failed_or_incomplete_envelope_does_not_advance(self):
        for raw in ("null", "garbage", '{"is_error":true}', '{"subtype":"error_max_turns"}'):
            with self.assertRaises(RuntimeError):
                runner.claude_result(raw, {})
        with self.assertRaises(RuntimeError):
            runner.claude_result('{"type":"assistant"}', {}, stream=True)


@unittest.skipIf(sys.platform == "win32", "POSIX fixtures")
class ProviderCLI(unittest.TestCase):
    setUp = fixture.Background.setUp
    data = fixture.Background.data
    cli = fixture.Background.cli
    git = fixture.Background.git
    state = fixture.Background.state
    update = fixture.Background.update

    def test_claude_only_with_image_and_builder(self):
        settings = runner.load_models(TEMPLATES / "models-claude.toml")
        (self.folder / "reference.png").write_bytes(b"image")
        self.update(model_settings=settings, images=["reference.png"], builder_write_dirs=[str(self.other)])
        with patch.object(execution.shutil, "which", side_effect=lambda name: str(self.root / name)
                          if name == "claude" else None):
            job = self.state()
            execution.reserve(self.folder, job, True)
            with patch.object(execution, "command"):
                execution.register(self.folder, job, "")
        self.assertNotIn("codex", job["execution"])
        self.assertEqual(job["execution"]["claude"], str(self.root / "claude"))
        self.cli("stop", self.id)
        state = self.data("run", self.id, "--foreground")
        self.assertEqual(state["phase"], "awaiting-commit")
        for item in state["role_models"]:
            self.assertEqual(item["provider"], "claude")
            self.assertEqual(item["input_tokens"], 10)
            args = json.loads((self.root / (item["role"] + ".argv")).read_text())
            tools = args[args.index("--tools")+1].split(",")
            self.assertEqual("Bash" in tools, item["role"] == "builder")
            self.assertEqual("Edit" in tools, item["role"] == "builder")
            self.assertEqual("--add-dir" in args, item["role"] == "builder")
            self.assertNotIn("--dangerously-skip-permissions", args)
            if item["role"] == "builder":
                sandbox = json.loads(args[args.index("--settings")+1])["sandbox"]
                self.assertTrue(sandbox["enabled"] and sandbox["failIfUnavailable"])
                self.assertFalse(sandbox["allowUnsandboxedCommands"])
        self.assertEqual(json.loads((self.root / "image.json").read_text())[0]["source"]["data"], "aW1hZ2U=")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        result = self.data("commit", self.id, "--approve", state["tree"])
        self.assertEqual(result["role_models"][-1]["provider"], "claude")
        self.assertEqual(result["phase"], "awaiting-publish")

    def test_model_preview_matches_start_and_does_not_create_a_run(self):
        config = str(TEMPLATES / "models-mixed.toml")
        before = list(self.directory.glob("*/state.json"))
        preview = self.data("models", "--models", config, "--difficulty", "通常", "--retries", "1")
        self.assertEqual(list(self.directory.glob("*/state.json")), before)
        self.assertEqual(preview["builder"]["model"], "claude-opus-5-6")
        state = self.data("start", "--text", "test", "--branch", "feature/check", "--models", config)
        for role in runner.AI_ROLES:
            self.assertEqual(preview[role], runner.model_for(state["model_settings"], role, "通常", 1))

    def test_no_switch_when_claude_returns_a_model_error(self):
        (self.root / "fallback").touch()
        error = self.cli("run-role", self.id, fail=True)
        self.assertIn("claude-haiku-5-5", error)
        self.assertEqual(self.state()["phase"], "intake")
        self.assertNotIn("role_models", self.state())

    def test_default_reviewer_receives_read_only_codex_arguments(self):
        for _ in range(3):
            self.cli("run-role", self.id)
        self.update(difficulty="難解")
        result = self.data("run-role", self.id)
        self.assertEqual(result["phase"], "commit-prep")
        args = json.loads((self.root / "reviewer.argv").read_text())
        self.assertEqual(Path(args[0]).name, "codex")
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertEqual(args[args.index("--model") + 1], "gpt-6.3-astra")
        self.assertIn('model_reasoning_effort="medium"', args)

    def test_codex_only_and_stats(self):
        state = self.data("start", "--text", "Codex", "--branch", "feature/only",
                          "--models", str(TEMPLATES / "models-codex.toml"))
        result = self.data("run", state["id"], "--foreground")
        self.assertEqual(result["phase"], "awaiting-commit")
        rows = [json.loads(line) for line in self.cli("stats").splitlines()]
        self.assertEqual(len(rows), 5)
        self.assertEqual({(r["provider"], r["input_tokens"], r["output_tokens"]) for r in rows},
                         {("codex", 10, 4)})
