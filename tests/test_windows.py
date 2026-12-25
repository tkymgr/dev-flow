"""Windows CLI integration, with offline AI fixtures and real Git."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import test_background as fixture
import execution
from operations import command, provider_command
from publication import public_text
import role_runner


class PublicationPaths(unittest.TestCase):
    def test_windows_local_paths(self):
        run = dict(worktree=r"C:\開発 用\repo")
        report = r"[ログ](C:\Users\Jane Doe\log.txt) C:/Users/name/secret \\server\private\test C:\開発 用\repo\src\main.py"
        self.assertEqual(public_text(report, run), r"ログ ローカル資料 ローカル資料 src\main.py")


@unittest.skipUnless(os.name == "nt", "Win32")
class WindowsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow 日本語 ")))

    def test_lock_modes(self):
        path = self.root / "lock"
        with path.open("a") as first, path.open("r") as second:
            execution.lock(first, shared=True)
            execution.lock(second, shared=True, blocking=False)
            self.assertFalse(execution.acquire(second))
        with path.open("a") as first, path.open("r") as second:
            self.assertTrue(execution.acquire(first))
            self.assertFalse(execution.acquire(second))
            with self.assertRaises(BlockingIOError):
                execution.lock(second, shared=True, blocking=False)

    def test_cli_resolution(self):
        with patch.dict(os.environ, PATH=str(self.root)):
            (self.root / "codex.cmd").touch()
            with self.assertRaises(RuntimeError):
                provider_command(["codex"])
            node = self.root / "node.exe"
            node.touch()
            entry = self.root / "node_modules/@openai/codex/bin/codex.js"
            entry.parent.mkdir(parents=True)
            entry.touch()
            self.assertEqual(provider_command(["codex", "exec"]), [str(node), str(entry), "exec"])
            exe = self.root / "claude.exe"
            exe.touch()
            self.assertEqual(provider_command(["claude", ""]), [str(exe), ""])
            with self.assertRaisesRegex(RuntimeError, "Builder"):
                role_runner.claude_args(builder=True)

    def test_long_github_body(self):
        gh = self.root / "gh.exe"
        gh.touch()
        body = "本文" * 20000
        with patch.dict(os.environ, PATH=str(self.root)), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            for kind in ("issue", "pr"):
                command("gh", kind, "create", "--title", "題名", "--body", body)
                self.assertEqual(run.call_args.args[0], (str(gh), kind, "create", "--title",
                                                        "題名", "--body-file", "-"))
                self.assertEqual(run.call_args.kwargs["input"], body)

    def test_worker_exit_kills_child(self):
        # The parent owns the only job handle. A hard exit must not leave an AI CLI running.
        import ctypes
        from ctypes.wintypes import HANDLE
        from windows_runtime import api, close
        open_process = api("OpenProcess", HANDLE, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        wait = api("WaitForSingleObject", ctypes.c_ulong, HANDLE, ctypes.c_ulong)
        source = """
import os, sys, time
from windows_runtime import role_process
with role_process([sys.executable, "-c", "import time; time.sleep(30)"], sys.stderr, sys.stderr) as child:
    child.stdin.write(b"1")
    child.stdin.flush()
    print(child.pid, flush=True)
    sys.stdin.read(1)
    os._exit(1)
"""
        with subprocess.Popen([sys.executable, "-c", source], cwd=fixture.FLOW.parent,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
            pid = int(worker.stdout.readline())
            handle = open_process(0x100000, False, pid)  # SYNCHRONIZE
            self.assertTrue(handle)
            try:
                self.assertTrue(execution.group_alive(pid))
                worker.communicate(b"x", timeout=10)
                self.assertEqual(wait(handle, 5000), 0)
                self.assertFalse(execution.group_alive(pid))
            finally:
                close(handle)

    def test_timeout_with_blocked_stdin(self):
        from windows_runtime import run_role
        with (self.root / "log").open("w") as log, self.assertRaises(subprocess.TimeoutExpired):
            run_role([sys.executable, "-c", "import time; time.sleep(30)"], log, log,
                     None, "送信" * 500000, 1)

    def prepare_repo(self):
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = dict(os.environ, PYTHONUTF8="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="NUL")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("commit", "--allow-empty", "-qm", "base")
        (self.root / "required").write_text(json.dumps(fixture.REQUIRED))
        (self.root / "evidence").write_text(fixture.TEST_EVIDENCE, encoding="utf-8")
        for name in ("claude", "codex"):
            (self.root / name).write_text(fixture.ROLE_CLI, encoding="utf-8")
        self.flow = self.root / "flow.py"
        self.flow.write_text(f"""
import sys, runpy
from pathlib import Path
sys.path.insert(0, {str(fixture.FLOW.parent)!r})
import execution, role_runner, notifications
execution.__file__ = __file__
notifications.emit = lambda *a, **kw: None
notifications.pushcut.enabled = notifications.ntfy.enabled = lambda: False
execution.provider_command = role_runner.provider_command = lambda args: [sys.executable, str(Path(__file__).parent / args[0]), *args[1:]]
runpy.run_path({str(fixture.FLOW)!r}, run_name="__main__")
""", encoding="utf-8")

    def test_background_stop_and_resume(self):
        self.prepare_repo()
        key = self.data("start", "--text", "依頼", "--branch", "feature/background")["id"]
        context = self.root / "回答.txt"
        context.write_text("回答です", encoding="utf-8")
        folder = self.repo / ".git/dev-flow" / key
        (self.repo / "mode").write_text("wait")
        self.assertEqual(self.cli("background", key, "--context", context), key)
        self.wait_for(lambda: (self.repo / "started").exists())
        self.assertIn("回答です", (self.root / "intake.input").read_text(encoding="utf-8"))
        state = self.data("status", key)
        self.assertTrue(state["execution"]["background"])
        self.assertEqual(state["progress"], "running")
        self.cli("background", key, fail=True)
        self.cli("stop", key)
        self.wait_for(lambda: self.data("status", key)["progress"] == "cancelled")
        self.assertFalse(list(folder.glob("*.context")))
        for name in ("mode", "started"):
            (self.repo / name).unlink()
        self.assertEqual(self.cli("background", key), key)
        self.wait_for(lambda: self.data("status", key)["phase"] == "awaiting-commit", timeout=150)
        self.assertEqual(self.data("status", key)["last_notification"]["event"], "awaiting-commit")
        self.assertNotIn("回答です", (self.root / "intake.input").read_text(encoding="utf-8"))
        self.assertEqual(len(list(folder.glob("*.log"))), 8)

    def wait_for(self, condition, timeout=45):
        deadline = time.monotonic() + timeout
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.4)

    def test_stop_resume_and_commit(self):
        self.prepare_repo()
        self.cli("background", "012345abcdef", fail=True)
        self.cli("start", "--text", "test", "--branch", "other", "--submodule-path",
                 ".agents/skills/dev-flow", fail=True)
        self.cli("start", "--text", "test", "--branch", "other", "--models",
                 str(fixture.FLOW.parents[1] / "templates/models-claude.toml"), fail=True)
        self.assertEqual(self.git("branch", "--show-current"), "main")
        run = self.data("start", "--text", "日本語の依頼", "--branch", "feature/windows")
        key = run["id"]
        self.assertEqual(self.data("run-role", key)["phase"], "planner")
        (self.repo / "mode").write_text("wait")
        with subprocess.Popen([sys.executable, self.flow, "run", key], cwd=self.repo, env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as worker:
            try:
                deadline = time.monotonic() + 30
                while not (self.repo / "started").exists():
                    if worker.poll() is not None:
                        self.fail(worker.stderr.read().decode())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.1)
                pid = self.data("status", key)["execution"]["group"]
                self.assertTrue(execution.group_alive(pid))
                self.cli("run", key, fail=True)
                self.cli("stop", key)
                self.assertNotEqual(worker.wait(15), 0)
                self.assertFalse(execution.group_alive(pid))
            finally:
                if worker.poll() is None:
                    worker.kill()
        stopped = self.data("handoff", key)
        self.assertEqual((stopped["progress"], stopped["phase"]), ("cancelled", "planner"))
        for name in ("mode", "started"):
            (self.repo / name).unlink()
        result = self.data("run", key)
        self.assertEqual(result["phase"], "awaiting-commit")
        self.assertEqual(self.git("rev-parse", "HEAD"), run["baseline"])
        self.cli("commit", key, "--approve", "wrong", fail=True)
        published = self.data("commit", key, "--approve", result["tree"])
        self.assertEqual(published["phase"], "awaiting-publish")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "変更を反映")

    git = fixture.Background.git
    cli = fixture.Background.cli
    data = fixture.Background.data
