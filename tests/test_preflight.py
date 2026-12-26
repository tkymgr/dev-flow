"""Exercise diagnostics against disposable Git repositories and offline CLI fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import shutil
import unittest

ROOT = Path(__file__).resolve().parents[1]
FLOW = ROOT / "scripts/flow.py"


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="dev flow "))).resolve()
        self.repo = self.temp / "project"
        self.repo.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        PYTHONUTF8="1")
        self.env.pop("PREFLIGHT_EXAMPLE_KEY", None)
        self.git("init", "-q", "-b", "main")
        self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, env=self.env,
                                       text=True, encoding="utf-8").strip()

    def commit(self):
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "--allow-empty", "-qm", "fixture")

    def config(self, text):
        path = self.repo / "docs/prompts/preflight.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.commit()

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, "-B", FLOW, *args], cwd=self.repo, env=self.env,
                                text=True, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0 if success else 1, (result.stdout, result.stderr))
        self.assertNotIn("sentinel-secret", result.stdout + result.stderr)
        return result

    def report(self, *args, **kwargs):
        return json.loads(self.cli("preflight", *args, **kwargs).stdout)

    def test_warnings_and_no_mutations(self):
        (self.repo / "package.json").write_text("{}")
        self.config("network = true")
        data = self.report("--models", ROOT / "templates/models-codex.toml")
        self.assertTrue(data["ready"])
        self.assertEqual(data["providers"], ["codex"])
        self.assertIn("package.json", data["manifests"])
        self.assertIn("Node.js", str(data["warnings"]))
        self.assertIn("ネットワーク", str(data["warnings"]))
        self.assertFalse((self.repo / ".git/dev-flow").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_required_inputs_and_external_write_scope(self):
        cache = self.temp / "build cache"
        cache.mkdir()
        (self.repo / ".gitignore").write_text(".env\n")
        self.config('env=["PREFLIGHT_EXAMPLE_KEY"]\nfiles=[".env"]\nwrite_dirs=["../build cache"]')
        args = ["--branch", "feature/test"]
        data = self.report(*args, success=False)
        for issue in ("PREFLIGHT_EXAMPLE_KEY", ".env", "--builder-write-dir"):
            self.assertIn(issue, str(data["errors"]))
        self.cli("start", "--text", "task", *args, success=False)
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertEqual(list((self.repo / ".git/dev-flow").glob("*/state.json")), [])
        self.env["PREFLIGHT_EXAMPLE_KEY"] = "sentinel-secret"
        (self.repo / ".env").write_text("sentinel-secret")
        self.report(*args, "--builder-write-dir", self.repo, success=False)
        args += ["--builder-write-dir", cache]
        report = self.report(*args, "--probe-write")
        self.assertTrue(report["ready"])
        self.assertEqual(report["write_probes"], [str(self.repo), str(cache)])
        self.assertEqual(self.git("status", "--porcelain"), "")
        state = json.loads(self.cli("start", "--text", "task", *args).stdout)
        self.assertEqual(state["builder_write_dirs"], [str(cache)])
        self.assertEqual(list(cache.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_unwritable_cache(self):
        cache = self.temp / "read-only cache"
        cache.mkdir(mode=0o500)
        self.addCleanup(cache.chmod, 0o700)
        if os.access(cache, os.W_OK):
            self.skipTest("user can override mode bits")
        args = ["--builder-write-dir", cache, "--probe-write"]
        data = self.report(*args, success=False)
        self.assertIn(str(cache), str(data["errors"]))
        self.assertEqual(data["write_probes"], [])
        self.cli("start", "--branch", "feature/write", "--text", "task", *args, success=False)
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_transient_lock_then_start(self):
        lock = self.repo / ".git/index.lock"
        lock.touch()
        timer = threading.Timer(0.7, lock.unlink)
        timer.start()
        self.addCleanup(timer.join)
        result = self.cli("start", "--branch", "feature/wait", "--text", "test")
        self.assertEqual(json.loads(result.stdout)["phase"], "intake")
        self.assertEqual(self.git("branch", "--show-current"), "feature/wait")

    def test_edit_during_lock_wait_blocks_start(self):
        lock = self.repo / ".git/index.lock"
        lock.touch()

        def finish():
            (self.repo / "other-edit").write_text("keep")
            lock.unlink()

        timer = threading.Timer(0.7, finish)
        timer.start()
        self.addCleanup(timer.join)
        result = self.cli("start", "--branch", "feature/wait", "--text", "test", success=False)
        self.assertIn("clean checkout", result.stderr)
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertEqual((self.repo / "other-edit").read_text(), "keep")

    @unittest.skipIf(os.name == "nt", "POSIX git shim")
    def test_racing_lock_at_switch(self):
        real_git = shutil.which("git")
        shim = self.temp / "git"
        shim.write_text(f"""#!{sys.executable}
import os, sys, subprocess
from pathlib import Path
if "status" in sys.argv:
    assert "--no-optional-locks" in sys.argv
    assert os.getenv("GIT_OPTIONAL_LOCKS") == "0"
if sys.argv[1] == "switch" and not Path(".git/injected").exists():
    Path(".git/injected").touch()
    lock = Path(".git/index.lock")
    lock.touch()
    try:
        sys.exit(subprocess.call([{real_git!r}, *sys.argv[1:]]))
    finally:
        lock.unlink()
os.execv({real_git!r}, [{real_git!r}, *sys.argv[1:]])
""")
        shim.chmod(0o755)
        self.env["PATH"] = str(self.temp) + os.pathsep + self.env["PATH"]
        self.cli("start", "--branch", "feature/race", "--text", "test")
        self.assertTrue((self.repo / ".git/injected").exists())
        self.assertEqual(self.git("branch", "--show-current"), "feature/race")

    def test_locks_dirty_tree_and_branch(self):
        lock = self.repo / ".git/index.lock"
        lock.touch()
        (self.repo / "untracked").touch()
        data = self.report("--branch", "main", success=False)
        for issue in ("index.lock", "clean checkout", "branch"):
            self.assertIn(issue, str(data["errors"]))
        self.assertTrue(lock.exists())

    def test_detached_head_and_unfinished_operation(self):
        self.git("switch", "-q", "--detach")
        self.assertIn("--base", str(self.report(success=False)["errors"]))
        self.assertTrue(self.report("--base", "main")["ready"])
        operation = self.repo / ".git/CHERRY_PICK_HEAD"
        operation.write_text(self.git("rev-parse", "HEAD"))
        self.assertFalse(self.report("--base", "main", success=False)["ready"])
        self.assertTrue(operation.exists())

    def test_retry_provider_is_checked_before_start(self):
        models = self.temp / "models.toml"
        models.write_text('[roles]\nintake="light"\nplanner="light"\ncommit-prep="light"\n'
                          '[difficulty]\nescalation=["light", "standard-low", "standard", "standard-high", "deep", "retry"]\n'
                          '[tiers.retry]\nprovider="claude"\nmodel="fixture"\n')
        args = ["--models", models]
        self.assertEqual(self.report(*args, "--max-retries", "0")["providers"], ["codex"])
        self.assertEqual(self.report(*args, "--max-retries", "1", success=os.name != "nt")["builders"],
                         ["claude", "codex"])

    def test_invalid_and_missing_requirements(self):
        self.config('tools=["nonexistent-dev-flow-example"]')
        self.assertIn("nonexistent-dev-flow-example", str(self.report(success=False)["errors"]))
        self.config('tools="invalid"')
        self.assertIn("tools", str(self.report(success=False)["errors"]))
        self.config('write_dirs=[".git"]')
        self.assertIn("保護", str(self.report(success=False)["errors"]))

    @unittest.skipIf(os.name == "nt", "POSIX CLI fixtures")
    def test_auth_is_opt_in_and_redacted(self):
        self.env["PATH"] = str(self.temp) + os.pathsep + self.env["PATH"]
        for tool in ("codex", "claude", "gh"):
            path = self.temp / tool
            path.write_text('#!/bin/sh\necho sentinel-secret >&2\necho sentinel-secret\n'
                            'touch "$0.called"\n' + ("exit 0" if tool == "codex" else "exit 1"))
            path.chmod(0o755)
        self.assertEqual(self.report()["auth"]["claude"], "not_checked")
        self.assertFalse(list(self.temp.glob("*.called")))
        args = ["--check-auth", "--require-ai"]
        self.assertEqual(self.report(*args, success=False)["auth"]["claude"], "unverified")
        self.cli("start", "--text", "task", "--branch", "feature/auth", *args, success=False)
        self.assertEqual(self.git("branch", "--show-current"), "main")
        data = self.report(*args, "--models", ROOT / "templates/models-codex.toml")
        self.assertEqual(data["auth"], {"codex": "ok", "gh": "unverified"})
        self.assertTrue(data["ready"])

    @unittest.skipIf(os.name == "nt", "POSIX CLI fixtures")
    def test_does_not_run_worktree_cli(self):
        self.env["PATH"] = str(self.repo) + os.pathsep + self.env["PATH"]
        for name in ("codex", "claude", "gh"):
            file = self.repo / name
            file.write_text("#!/bin/sh\ntouch \"$0.called\"\n")
            file.chmod(0o755)
        self.commit()
        data = self.report("--check-auth", "--require-ai", success=False)
        self.assertEqual(set(data["auth"].values()), {"unverified"})
        self.assertFalse(list(self.repo.glob("*.called")))
