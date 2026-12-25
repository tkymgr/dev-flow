"""Exercise the real CLI in disposable linked worktrees without launchd or Codex."""

import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

FLOW = Path(__file__).resolve().parents[1] / "scripts/flow.py"
sys.path.insert(0, str(FLOW.parent))
from quality import REQUIRED
import execution as jobs
import notifications

LAUNCH = '''
import json, os, subprocess, sys, shutil
from pathlib import Path
root = Path(__file__).parent
if sys.argv[1] == "bootstrap":
    if (root / "fail").exists():
        sys.exit("no GUI")
    shutil.copyfile(sys.argv[3], root / "spec")
else:
    assert sys.argv[1] == "bootout"
    (root / "removed").write_text(sys.argv[2])
    with (root / "events").open("a") as log:
        log.write(json.dumps(dict(tool="bootout")) + "\\n")
if (root / "real-launchd").exists():
    if sys.argv[1] == "bootstrap":
        subprocess.run(["/usr/bin/plutil", "-lint", sys.argv[3]], check=True, stdout=subprocess.DEVNULL)
        (root / "lint-ok").touch()
    os.execv("/bin/launchctl", ["/bin/launchctl", *sys.argv[1:]])
'''

CURL = r'''
import fcntl, json, re, sys
from pathlib import Path

root = Path(__file__).parent
config = sys.stdin.read()
match = re.fullmatch(r'url = "https://api\.pushcut\.io/fixture-only/notifications/(FlowApproval|FlowStopped|FlowCompleted)"\n',
                     config)
assert match
directory = root / "repo/.git/dev-flow"
locks = []
for path in [directory / "lock", directory / "transactions",
             *directory.glob("*/transactions"), *directory.glob("*/owner")]:
    if path.exists():
        with path.open() as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                locks.append(path.name)
states = [json.loads(path.read_text()) for path in directory.glob("*/state.json")]
with (root / "events").open("a") as log:
    log.write(json.dumps(dict(tool="pushcut", kind=match[1], locks=locks,
                              phase=[run["phase"] for run in states])) + "\n")
print("500" if (root / "pushcut-fail").exists() else "200", end="")
'''

NOTIFY = '''
import fcntl, json, re, sys
from pathlib import Path
tool = Path(__file__).name
root = Path(__file__).parent
entry = dict(tool=tool, argv=sys.argv[1:])
if tool == "osascript":
    directory = root / "repo/.git/dev-flow"
    run_id = re.search("[a-f0-9]{12}", sys.argv[-3]).group()
    folder = directory / run_id
    state = json.loads((folder / "state.json").read_text())
    entry.update(phase=state["phase"], status=state.get("execution", {}).get("status"))
    locks = []
    for path in (directory / "transactions", folder / "transactions", folder / "owner"):
        if path.is_file():
            with path.open() as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    locks.append(path.name)
    entry["locks"] = locks
with (root / "events").open("a") as log:
    log.write(json.dumps(entry) + "\\n")
print("notification tool stdout", flush=True)
print("notification tool stderr", file=sys.stderr, flush=True)
if (root / "notify-fail").exists():
    sys.exit(4)
'''

TEST_EVIDENCE = """### 変更前の確認
- 状態: 対象外
- 理由: テスト用の新規変更
### 変更後の自動テスト
- 状態: 未実施
- 理由: ロール応答のフィクスチャ
### ソース比較
- 状態: 対象外
- 理由: 比較指定なし
### ブラウザ・実機での確認
- 状態: 対象外
- 理由: 画面なし
### 未確認事項
なし
"""


ROLE_CLI = '''
import json, sys, subprocess, time, signal
from pathlib import Path
root = Path(__file__).parent
prompt = sys.stdin.read()
if "--input-format" in sys.argv:
    assert sys.argv[sys.argv.index("--output-format")+1]=="stream-json" and "--verbose" in sys.argv
    content = json.loads(prompt)["message"]["content"]
    (root / "image.json").write_text(json.dumps(content[1:]))
    prompt = content[0]["text"]
role = prompt.split("独立した ")[1].split()[0]
(root / (role + ".input")).write_text(prompt.split("チャットで確認した事項")[-1])
mode = Path("mode").read_text() if Path("mode").exists() else ""
if mode == "review-fix":
    mode = "fix" if role == "reviewer" else ""
if role == "builder":
    Path("edit").write_text("preserved")
if mode == "ignore":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if mode in ("wait", "ignore"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    Path("started").write_text(str(child.pid))
    child.wait()
if mode == "fail":
    sys.exit(7)
if (root / "fallback").exists() and "--model" in sys.argv:
    sys.exit("ERROR: model preset not supported")
report = "# 日本語\\n" + "".join("## " + h + "\\n承認。確認済み\\n"
    for h in json.loads((root / "required").read_text()).get(role, []))
if role in ("builder", "commit-prep"):
    report = report.replace("## テスト結果\\n承認。確認済み\\n",
                            "## テスト結果\\n" + (root / "evidence").read_text())
data = dict(report="不足" if mode=="short" else report,
            decision=mode if mode in ("stop","fix") else "approve" if role=="reviewer" else "complete")
if role == "planner":
    data["difficulty"] = "通常"
if role == "committer":
    data["message"] = "変更を反映"
(root / (role + ".argv")).write_text(json.dumps(sys.argv))
usage = dict(input_tokens=10, output_tokens=4)
if Path(sys.argv[0]).name == "claude":
    assert "--json-schema" in sys.argv and "--output-last-message" not in sys.argv
    if "--input-format" in sys.argv:
        print(json.dumps(dict(type="system")))
    print(json.dumps(dict(type="result", structured_output={} if mode=="bad" else data, usage=usage)))
else:
    print(json.dumps(dict(type="turn.completed", usage=usage)))
    Path(sys.argv[sys.argv.index("--output-last-message")+1]).write_text(json.dumps({} if mode=="bad" else data))
'''


@unittest.skipIf(sys.platform == "win32", "POSIX fixtures")
class Background(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="flow tests ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        skill = self.root / "skill"
        for directory in ("scripts", "roles"):
            shutil.copytree(FLOW.parents[1] / directory, skill / directory,
                            ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(FLOW.parents[1] / "models.toml", skill / "models.toml")
        self.flow = skill / "scripts/flow.py"
        self.settings = self.root / "account-home/Library/Application Support/dev-flow"
        self.settings.parent.mkdir(parents=True)
        with self.flow.with_name("pushcut.py").open("a") as settings:
            settings.write(
                "\nfrom types import SimpleNamespace\n"
                f"def fixture_account(uid):\n    assert uid == {os.getuid()}\n"
                f"    return SimpleNamespace(pw_dir={str(self.root / 'account-home')!r})\n"
                "pwd = SimpleNamespace(getpwuid=fixture_account)\n"
                f"CURL = ({sys.executable!r}, '-B', {str(self.root / 'mock-curl.py')!r}, *CURL[1:])\n"
            )
        (self.root / "mock-curl.py").write_text(CURL)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"], FAKE_SECRET="sentinel-secret")
        self.env.pop("DEV_FLOW_SPEAK", None)
        for name, code in (("codex", ROLE_CLI), ("claude", ROLE_CLI), ("launchctl", LAUNCH),
                           ("osascript", NOTIFY), ("say", NOTIFY)):
            path = self.root / name
            path.write_text("#!" + sys.executable + "\n" + code)
            path.chmod(0o700)
        (self.root / "required").write_text(json.dumps(REQUIRED))
        (self.root / "evidence").write_text(TEST_EVIDENCE)
        self.git("init", "-q", "-b", "main")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "--allow-empty", "-qm", "base")
        self.other = self.root / "other tree"
        self.git("worktree", "add", "-qb", "other", str(self.other))
        self.directory = self.repo / ".git/dev-flow"
        self.assertEqual(self.data("handoff")["runs"], [])
        run = self.data("start", "--text", "依頼", "--branch", "feature/test")
        self.assertEqual(run["quality_version"], 2)
        self.id = run["id"]
        self.folder = self.directory / self.id

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True, encoding="utf-8").strip()

    def cli(self, *args, cwd=None, fail=False):
        # Fault-injection tests start a Python wrapper for every Git subprocess.
        timeout = 90 if os.name == "nt" else 45 if args[0] == "update-submodule" else 12
        p = subprocess.run([sys.executable, "-B", self.flow, *args], cwd=cwd or self.repo,
                           env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        self.assertEqual(bool(p.returncode), fail, (args, p.stdout, p.stderr))
        self.assertNotIn("notification tool", p.stdout + p.stderr)
        return p.stdout.strip() if not fail else p.stderr

    def data(self, *args, **kwargs):
        return json.loads(self.cli(*args, **kwargs))

    def state(self):
        return json.loads((self.folder / "state.json").read_text())

    def update(self, **changes):
        (self.folder / "state.json").write_text(json.dumps(self.state() | changes))

    def events(self):
        path = self.root / "events"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def sounds(self):
        return [event["argv"][-1] for event in self.events() if event["tool"] == "osascript"]

    def enable_pushcut(self):
        self.settings.mkdir(mode=0o700)
        marker = self.settings / "mobile.enabled"
        marker.write_text("on")
        marker.chmod(0o600)
        secret = self.settings / "pushcut.secret"
        secret.write_text("fixture-only")
        secret.chmod(0o600)

    def iphone_notifications(self):
        return [event["kind"] for event in self.events() if event["tool"] == "pushcut"]

    def background(self, *args):
        self.assertEqual(self.cli("background", self.id, *args, cwd=self.other), self.id)
        return plistlib.loads((self.root / "spec").read_bytes())

    def spawn(self, spec=None):
        args = spec["ProgramArguments"] if spec else [sys.executable, "-B", self.flow, "run", self.id, "--foreground"]
        env = spec["EnvironmentVariables"] if spec else self.env
        p = subprocess.Popen(args, cwd=self.repo, env=env, stderr=subprocess.PIPE, text=True)
        self.addCleanup(p.stderr.close)
        self.addCleanup(p.wait, 8)
        self.addCleanup(p.kill)
        return p

    def wait_started(self, p):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if p.poll() is not None:
                self.fail(p.stderr.read())
            path = self.repo / "started"
            if path.exists() and path.read_text():
                return int(path.read_text())
            time.sleep(.03)
        self.fail("role did not start")

    def test_background(self):
        head, index = self.git("rev-parse", "HEAD"), self.git("write-tree")
        (self.other / "answer file").write_text("確認内容")
        spec = self.background("--context", "answer file")
        self.assertTrue(spec["RunAtLoad"])
        self.assertFalse(spec["KeepAlive"])
        self.assertEqual(spec["EnvironmentVariables"]["DEV_FLOW_SPEAK"], "1")
        self.assertEqual(set(spec["EnvironmentVariables"]), {"PATH", "DEV_FLOW_SPEAK"})
        self.assertEqual(spec["WorkingDirectory"], str(self.repo))
        for secret in ("sentinel-secret", "確認内容", "依頼"):
            self.assertNotIn(secret, str(spec))
        self.assertEqual(next(self.folder.glob("*.context")).stat().st_mode & 0o777, 0o600)
        self.cli("background", self.id, fail=True)
        p = self.spawn(spec)
        self.assertEqual(p.wait(12), 0, p.stderr.read())
        self.assertIn("確認内容", (self.root / "intake.input").read_text())
        self.assertNotIn("確認内容", (self.root / "planner.input").read_text())
        self.assertEqual(self.state()["phase"], "awaiting-commit")
        self.assertEqual((self.root / "removed").read_text(), f"gui/{os.getuid()}/" + spec["Label"])
        self.assertFalse(list(self.folder.glob("*.context")))
        self.assertEqual((head, index), (self.git("rev-parse", "HEAD"), self.git("write-tree")))
        self.cli("background", self.id, fail=True)
        self.assertEqual(self.cli("stop", self.id), "実行なし")
        detail = self.data("handoff")
        self.assertEqual(detail["progress"], "awaiting-commit")
        self.assertEqual(detail["last_notification"], {"event": "awaiting-commit", "sequence": 1})
        self.assertEqual(self.data("status", self.id)["last_notification"], detail["last_notification"])
        if sys.platform == "darwin":
            waiting, speak, removed = self.events()
            self.assertEqual(waiting["argv"][-1], "Submarine")
            self.assertEqual((waiting["phase"], waiting["status"], waiting["locks"]),
                             ("awaiting-commit", "finished", []))
            self.assertEqual([speak["tool"], removed["tool"]], ["say", "bootout"])
            self.assertNotIn("確認内容", str(self.events()))
            self.assertNotIn("feature/test", str(self.events()))
            self.assertNotIn("sentinel-secret", str(self.events()))
            self.assertNotIn("notification tool", p.stderr.read())

    @unittest.skipUnless(sys.platform == "darwin", "macOS launchd default")
    def test_default_run_and_resume(self):
        self.env["DEV_FLOW_SPEAK"] = "0"
        (self.other / "answer").write_text("再開時の回答")
        self.assertEqual(self.cli("run", self.id), self.id)
        self.assertEqual(self.data("handoff", self.id)["progress"], "reserved")
        self.assertTrue(self.state()["execution"]["background"])
        self.cli("run", self.id, fail=True)
        self.cli("stop", self.id)
        self.assertEqual(self.cli("run", self.id, "--context", "answer", cwd=self.other), self.id)
        spec = plistlib.loads((self.root / "spec").read_bytes())
        self.assertEqual(spec["EnvironmentVariables"]["DEV_FLOW_SPEAK"], "0")
        p = self.spawn(spec)
        self.assertEqual(p.wait(12), 0, p.stderr.read())
        self.assertIn("再開時の回答", (self.root / "intake.input").read_text())
        self.assertNotIn("再開時の回答", (self.root / "planner.input").read_text())
        self.assertEqual(self.data("run", self.id)["phase"], "awaiting-commit")
        self.assertEqual(self.state()["execution"]["status"], "finished")
        self.assertEqual(self.sounds(), ["Submarine"])
        self.assertFalse(any(event["tool"] == "say" for event in self.events()))

    @unittest.skipUnless(sys.platform == "darwin", "macOS launchd default")
    def test_worker_defers_role_stop_until_parent_requests_input(self):
        (self.repo / "mode").write_text("stop")
        self.assertEqual(self.cli("run", self.id), self.id)
        spec = plistlib.loads((self.root / "spec").read_bytes())
        self.assertEqual(spec["EnvironmentVariables"]["DEV_FLOW_SPEAK"], "1")
        p = self.spawn(spec)
        self.assertNotEqual(p.wait(8), 0)
        self.assertNotIn("notification tool", p.stderr.read())
        self.assertEqual([e["tool"] for e in self.events()], ["bootout"])
        self.assertNotIn("last_notification", self.state())
        self.enable_pushcut()
        generation = self.data("status", self.id)["execution"]["generation"]
        self.cli("notify-decision", self.id, "0" * 32, fail=True)
        for _ in range(2):
            self.cli("notify-decision", self.id, generation)
        _, stopped, speak, push = self.events()
        self.assertEqual(stopped["argv"][-1], "Sosumi")
        self.assertIn(self.id, stopped["argv"][-3])
        self.assertEqual((stopped["status"], stopped["locks"]), ("blocked", []))
        self.assertEqual([speak["tool"], push["kind"]], ["say", "FlowStopped"])
        for command in (("status", self.id), ("list",), ("handoff", self.id), ("stats",)):
            self.cli(*command)
        self.assertEqual(self.sounds(), ["Sosumi"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS Pushcut and launchd")
    def test_pushcut_worker_and_foreground_wait_for_saved_state(self):
        self.enable_pushcut()
        self.assertEqual(self.cli("run", self.id), self.id)
        spec = plistlib.loads((self.root / "spec").read_bytes())
        self.assertNotIn("fixture-only", str(spec))
        self.assertEqual(set(spec["EnvironmentVariables"]), {"PATH", "DEV_FLOW_SPEAK"})
        worker = self.spawn(spec)
        self.assertEqual(worker.wait(12), 0, worker.stderr.read())
        events = self.events()
        self.assertEqual([entry["tool"] for entry in events[-4:]],
                         ["osascript", "say", "pushcut", "bootout"])
        self.assertEqual(events[-2], dict(tool="pushcut", kind="FlowApproval",
                                          locks=[], phase=["awaiting-commit"]))
        self.assertNotIn("fixture-only", json.dumps(self.state()) + str(events))
        self.assertEqual(self.data("run", self.id)["phase"], "awaiting-commit")
        for args in (("status", self.id), ("list",), ("stats",), ("handoff", self.id)):
            self.cli(*args)
        self.update(quality_version=0)
        self.cli("preview", self.id)
        self.assertEqual(self.iphone_notifications(), ["FlowApproval"])
        self.cli("replan", self.id)
        (self.root / "pushcut-fail").touch()
        self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "awaiting-commit")
        self.assertEqual(self.iphone_notifications(), ["FlowApproval", "FlowApproval"])
        self.assertEqual(self.sounds(), ["Submarine", "Submarine"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS Pushcut")
    def test_pushcut_blocked_retry_registration_failure_and_review_stop(self):
        self.enable_pushcut()
        (self.root / "fail").touch()
        for _ in range(2):
            self.cli("run", self.id, fail=True)
        self.assertEqual(self.iphone_notifications(), ["FlowStopped"])
        (self.root / "fail").unlink()
        (self.repo / "mode").write_text("short")
        for _ in range(2):
            self.cli("run", self.id, "--foreground", fail=True)
        self.assertEqual(self.iphone_notifications(), ["FlowStopped"])
        (self.repo / "mode").unlink()
        for _ in range(3):
            self.cli("run-role", self.id)
        self.git("config", "core.excludesfile", str(self.root / "ignore"))
        (self.root / "ignore").write_text("mode\n")
        (self.repo / "mode").write_text("review-fix")
        self.update(max_retries=1)
        self.assertEqual(self.data("run-role", self.id)["phase"], "builder")
        self.assertEqual(self.iphone_notifications(), ["FlowStopped"])
        self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "stopped")
        self.assertEqual(self.iphone_notifications(), ["FlowStopped"] * 2)

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("FLOW_TEST_REAL_LAUNCHD") == "1",
                         "requires opt-in and a macOS GUI launchd domain")
    def test_pushcut_real_launchd(self):
        self.enable_pushcut()
        (self.root / "real-launchd").touch()
        try:
            launch = subprocess.run([sys.executable, "-B", self.flow, "run", self.id],
                                    cwd=self.repo, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=90 if os.name == "nt" else 12)
            self.assertTrue((self.root / "lint-ok").exists(), launch.stderr)
            self.assertEqual((launch.returncode, launch.stdout.strip()), (0, self.id), launch.stderr)
            spec = self.root / "spec"
            subprocess.run(["/usr/bin/plutil", "-lint", str(spec)], check=True, capture_output=True)
            self.assertNotIn("fixture-only", str(plistlib.loads(spec.read_bytes())))
            job = self.state()["execution"]
            target = jobs.DOMAIN + "/" + job["label"]
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                present = subprocess.run(["/bin/launchctl", "print", target], capture_output=True).returncode == 0
                if not present and (self.root / "removed").exists():
                    break
                time.sleep(.05)
            else:
                self.fail("launchd did not remove the one-shot worker")
            self.assertEqual(self.state()["execution"]["status"], "finished")
            self.assertEqual(self.state()["phase"], "awaiting-commit")
            log = self.folder / (job["generation"] + ".log")
            self.assertNotIn("fixture-only", log.read_text())
            self.assertEqual([entry["tool"] for entry in self.events()[-4:]],
                             ["osascript", "say", "pushcut", "bootout"])
            self.assertEqual(self.events()[-2]["locks"], [])
            self.cli("replan", self.id)
            self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "awaiting-commit")
            self.assertEqual(self.iphone_notifications(), ["FlowApproval", "FlowApproval"])
        finally:
            spec = self.root / "spec"
            if spec.exists():
                target = jobs.DOMAIN + "/" + plistlib.loads(spec.read_bytes())["Label"]
                if subprocess.run(["/bin/launchctl", "print", target], capture_output=True).returncode == 0:
                    subprocess.run(["/bin/launchctl", "bootout", target], capture_output=True)

    @unittest.skipUnless(sys.platform == "darwin", "macOS launchd default")
    def test_default_registration_failure_does_not_start_foreground(self):
        (self.root / "fail").touch()
        self.assertIn("no GUI", self.cli("run", self.id, fail=True))
        self.assertEqual(self.data("status", self.id)["progress"], "failed")
        self.assertFalse((self.root / "intake.input").exists())
        _, stopped, speak = self.events()
        self.assertEqual((stopped["argv"][-1], stopped["status"], stopped["locks"]),
                         ("Sosumi", "failed", []))
        self.assertEqual(speak["tool"], "say")
        self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "awaiting-commit")

    @unittest.skipIf(sys.platform == "darwin", "non-macOS default")
    def test_default_run_waits_without_launchd(self):
        self.assertEqual(self.data("run", self.id)["phase"], "awaiting-commit")
        self.assertFalse(self.state()["execution"]["background"])

    def test_sync_and_stop(self):
        self.cli("run-role", self.id)
        self.cli("run-role", self.id)
        (self.repo / "mode").write_text("ignore")
        p = self.spawn()
        child = self.wait_started(p)
        for cmd in [("status", self.id), ("list",), ("handoff",)]:
            self.assertIn("running", self.cli(*cmd, cwd=self.other))
        self.cli("background", self.id, fail=True)
        self.cli("start", "--text", "x", "--branch", "another", fail=True)
        second = self.data("start", "--text", "other", "--branch", "second", cwd=self.other)["id"]
        self.cli("run-role", second, cwd=self.other)
        self.assertIsNone(p.poll())
        self.cli("stop", self.id, cwd=self.other)
        self.cli("stop", self.id)
        self.assertNotEqual(p.wait(8), 0)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)
        self.assertEqual(self.state()["execution"]["status"], "cancelled")
        if sys.platform == "darwin":
            self.assertNotIn("Sosumi", self.sounds())
        self.assertEqual(self.state()["phase"], "builder")
        self.assertEqual((self.repo / "edit").read_text(), "preserved")
        (self.repo / "mode").unlink()
        self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "awaiting-commit")
        self.assertEqual(len(list(self.folder.glob("builder*.log"))), 2)

    def test_stop_during_snapshot(self):
        self.cli("run-role", self.id)
        self.cli("run-role", self.id)
        # Pause Builder after its Codex response, before publishing the tree.
        git = self.root / "git"
        git.write_text("#!" + sys.executable + "\n" + """
import os, sys, time
from pathlib import Path
if sys.argv[1] == "write-tree":
    Path("started").write_text("1")
    deadline = time.monotonic() + 8
    while not Path("release").exists() and time.monotonic() < deadline:
        time.sleep(.03)
os.environ["PATH"] = os.environ["PATH"].split(os.pathsep, 1)[1]
os.execvp("git", ["git", *sys.argv[1:]])
""")
        git.chmod(0o700)
        p = self.spawn(self.background())
        self.wait_started(p)
        self.assertEqual(self.cli("stop", self.id), "停止要求中")
        (self.repo / "release").touch()
        self.assertNotEqual(p.wait(8), 0)
        self.assertEqual(self.state()["phase"], "builder")
        self.assertNotIn("builder", self.state()["artifacts"])
        self.assertFalse((self.folder / "builder-1.md").exists())
        self.assertFalse((self.root / "reviewer.input").exists())
        self.assertEqual(self.state()["execution"]["status"], "cancelled")
        if sys.platform == "darwin":
            self.assertEqual(self.sounds(), [])

    def test_parallel_registration(self):
        children = [subprocess.Popen([sys.executable, "-B", self.flow, "background", self.id],
                                     cwd=tree, env=self.env, text=True, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE) for tree in (self.other, self.repo)]
        outputs = [p.communicate(timeout=10) for p in children]
        self.assertEqual(sorted(p.returncode for p in children), [0, 1])
        self.assertEqual(sum(out.strip() == self.id for out, err in outputs), 1)
        self.cli("stop", self.id)

    def test_reserved_and_stale(self):
        (self.root / "fail").touch()
        (self.other / "answer").write_text("回答")
        self.cli("background", self.id, "--context", "answer", cwd=self.other, fail=True)
        self.assertFalse(list(self.folder.glob("*.context")))
        self.assertFalse(list(self.folder.glob("*.plist")))
        self.assertEqual(self.state()["execution"]["status"], "failed")
        (self.root / "fail").unlink()
        old = self.background()
        self.cli("stop", self.id)
        self.background()
        self.assertNotEqual(self.spawn(old).wait(5), 0)
        self.assertEqual(self.state()["execution"]["status"], "reserved")
        self.cli("stop", self.id)
        if sys.platform == "darwin":
            self.assertEqual(self.sounds(), ["Sosumi"])

    def test_resolved_stop_does_not_notify_or_allow_stale_decision(self):
        (self.repo / "mode").write_text("stop")
        self.cli("run", self.id, "--foreground", fail=True)
        generation = self.state()["execution"]["generation"]
        (self.repo / "mode").unlink()
        self.assertEqual(self.data("run-role", self.id)["phase"], "planner")
        self.cli("notify-decision", self.id, generation, fail=True)
        self.assertNotIn("last_notification", self.state())
        self.assertEqual(self.events(), [])

    def test_decision_respects_original_mute_and_rejects_incomplete_reports(self):
        self.env["DEV_FLOW_SPEAK"] = "0"
        for mode in ("short", "stop"):
            (self.repo / "mode").write_text(mode)
            self.cli("run", self.id, "--foreground", fail=True)
            generation = self.state()["execution"]["generation"]
            if mode == "short":
                self.cli("notify-decision", self.id, generation, fail=True)
                self.assertNotIn("last_notification", self.state())
        self.env.pop("DEV_FLOW_SPEAK")
        self.cli("notify-decision", self.id, generation)
        self.assertEqual(self.state()["last_notification"], {"event": "stopped", "sequence": 1})
        if sys.platform == "darwin":
            self.assertEqual([event["tool"] for event in self.events()], ["osascript"])

    def test_failures(self):
        for mode, status in (("fail", "failed"), ("bad", "failed"), ("stop", "blocked"),
                             ("short", "report-error")):
            (self.repo / "mode").write_text(mode)
            self.cli("run", self.id, "--foreground", fail=True)
            self.assertEqual(self.data("handoff")["progress"], status)
            self.assertEqual(self.state()["phase"], "intake")
        self.update(role_timeout=1)
        (self.repo / "mode").write_text("wait")
        self.assertIn("timed out", self.cli("run", self.id, "--foreground", fail=True))
        if sys.platform == "darwin":
            self.assertEqual(self.sounds(), ["Sosumi"])

    def test_replan_and_manual_commit_prep_notify_for_each_wait(self):
        self.enable_pushcut()
        (self.root / "notify-fail").touch()
        self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "awaiting-commit")
        self.cli("replan", self.id)
        for _ in range(3):
            self.cli("run-role", self.id)
        report = self.folder / "commit-prep-1.md"
        self.assertEqual(self.data("record", self.id, "commit-prep", str(report))["phase"], "awaiting-commit")
        self.cli("record", self.id, "commit-prep", str(report), fail=True)
        self.assertEqual(self.data("run", self.id)["phase"], "awaiting-commit")
        self.update(quality_version=0)
        self.assertTrue(self.data("preview", self.id)["title"])
        if sys.platform == "darwin":
            self.assertEqual(self.sounds(), ["Submarine", "Submarine"])
            self.assertEqual(self.iphone_notifications(), ["FlowApproval"] * 2)
            manual = [event for event in self.events() if event["tool"] == "osascript"][-1]
            self.assertEqual((manual["phase"], manual["locks"]), ("awaiting-commit", []))

    def test_zero_retries_and_model_fallback(self):
        settings = self.state()["model_settings"]
        settings["roles"]["intake"] = "light"
        self.update(model_settings=settings)
        (self.root / "fallback").touch()
        self.cli("run-role", self.id)
        (self.root / "fallback").unlink()
        for _ in range(2):
            self.cli("run-role", self.id)
        self.git("config", "core.excludesfile", str(self.root / "ignore"))
        (self.root / "ignore").write_text("mode\n")
        (self.repo / "mode").write_text("fix")
        self.update(max_retries=0)
        self.assertEqual(self.data("run-role", self.id)["phase"], "stopped")
        self.assertEqual(self.state()["retries"], 0)
        self.assertTrue(self.state()["role_models"][0]["fallback"])
        if sys.platform == "darwin":
            self.assertEqual(self.sounds(), ["Sosumi"])

    def test_failed_finish_save_suppresses_notification(self):
        owner = jobs.Owner(self.folder, "test")
        run = self.state() | {"phase": "awaiting-commit", "execution": {"status": "running"}}
        lease = Mock()
        with patch.object(owner, "current", return_value=run), patch.object(notifications, "emit") as emit, \
                patch.object(jobs, "save", side_effect=OSError("save failed")):
            with self.assertRaisesRegex(OSError, "save failed"):
                owner.finish(None, lease)
        emit.assert_not_called()

    def test_legacy_writer(self):
        code = """
import fcntl, sys
with open(sys.argv[1], 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    print('ready', flush=True)
    sys.stdin.readline()
"""
        with subprocess.Popen([sys.executable, "-B", "-c", code, self.directory / "lock"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as writer:
            self.assertEqual(writer.stdout.readline().strip(), "ready")
            for row in (self.data("status", self.id), self.data("handoff"),
                        self.data("list")["runs"][0]):
                self.assertEqual(row["progress"], "unknown")
                self.assertNotIn("再開", row["next_action"])
            writer.stdin.close()
        self.assertEqual(self.data("handoff")["progress"], "idle")

    def test_stop_during_other_audit(self):
        second = self.data("start", "--text", "other", "--branch", "second", cwd=self.other)["id"]
        (self.repo / "mode").write_text("wait")
        worker = self.spawn(self.background())
        child = self.wait_started(worker)
        code = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import flow
def audit(folder, run, context):
    print('ready', flush=True)
    sys.stdin.readline()
flow.audit = audit
flow.main()
"""
        with subprocess.Popen([sys.executable, "-B", "-c", code, str(self.flow.parent), "audit", second],
                              cwd=self.other, env=self.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as audit:
            self.assertEqual(audit.stdout.readline().strip(), "ready")
            self.assertEqual(self.cli("stop", self.id, cwd=self.other), "停止要求中")
            self.assertNotEqual(worker.wait(8), 0)
            self.assertEqual(self.state()["execution"]["status"], "cancelled")
            with self.assertRaises(ProcessLookupError):
                os.kill(child, 0)
            self.assertIsNone(audit.poll())
            audit.stdin.close()
            self.assertEqual(audit.wait(5), 0)

    def test_report_handoff_and_replan(self):
        artifacts = dict(intake="intake.md", builder="builder.md", reviewer="review.md")
        self.update(phase="stopped", artifacts=artifacts)
        (self.folder / "builder.md").write_text("## テスト結果\n2件成功\n## 未確認事項\n実機")
        (self.folder / "review.md").write_text("指摘の根拠")
        detail = self.data("handoff", cwd=self.other)
        self.assertIn("2件成功", detail["reports"]["builder.md"])
        self.assertIn("実機", detail["reports"]["builder.md"])
        self.assertIn("intake.md", detail["report_errors"][0])
        self.cli("replan", self.id)
        detail = self.data("handoff", self.id, cwd=self.other)
        self.assertEqual(detail["reports"][detail["previous_review"]], "指摘の根拠")
        self.assertNotIn("reviewer", detail["artifacts"])

    def test_published_handoff(self):
        self.update(phase="published")
        history = []
        for status, decision, action in (("pending", None, "レビュー待ち"),
                                         ("changes-requested", "FIX", "revise"),
                                         ("needs-input", "STOP", "回答"),
                                         ("approved", "APPROVE", "マージ可否は未照合")):
            if decision:
                name = f"claude-review-{len(history)+1}.md"
                history.append(dict(file=name, decision=decision, commit="abc", response="private"))
                (self.folder / name).write_text(decision + "の根拠")
            self.update(audit_status=status, audits=history)
            self.assertEqual(self.data("handoff")["runs"], [])
            row = self.data("handoff", self.id, cwd=self.other)
            self.assertIn(action, row["next_action"])
            if decision:
                latest = row["audits"][-1]
                self.assertNotIn("response", latest)
                self.assertEqual(row["reports"][latest["file"]], decision + "の根拠")

    def test_legacy(self):
        self.assertEqual(self.data("handoff")["id"], self.id)
        for bad in ("..", "0"*12):
            self.cli("handoff", bad, fail=True)
        second = self.data("start", "--text", "other", "--branch", "second", cwd=self.other)["id"]
        self.assertEqual(len(self.data("handoff")["runs"]), 2)
        self.update(phase="published", issue=3, pr_url="example")
        self.assertEqual(self.data("handoff")["id"], second)
        self.assertEqual(self.data("handoff", self.id)["issue"], 3)
        self.cli("background", self.id, fail=True)
        (self.folder / "state.json").write_text("{")
        result = self.data("list")
        self.assertEqual(result["runs"][0]["id"], second)
        self.assertTrue(result["errors"])

    def test_checkout_and_review(self):
        self.update(branch="wrong")
        self.assertIn("branch", self.cli("run", self.id, "--foreground", fail=True))
        baseline = self.state()["baseline"]
        self.update(branch="feature/test", baseline="different")
        self.assertIn("HEAD", self.cli("run", self.id, "--foreground", fail=True))
        self.update(baseline=baseline)
        for _ in range(3):
            self.cli("run-role", self.id)
        (self.repo / "edit").write_text("other")
        self.assertIn("snapshot", self.cli("run", self.id, "--foreground", fail=True))
        (self.repo / "edit").write_text("preserved")
        # Keep test controls outside the reviewed snapshot.
        self.git("config", "core.excludesfile", str(self.root / "ignore"))
        (self.root / "ignore").write_text("mode\n")
        before_retry = self.events()
        (self.repo / "mode").write_text("fix")
        self.assertEqual(self.data("run-role", self.id)["phase"], "builder")
        self.assertEqual(self.events(), before_retry)
        (self.repo / "mode").unlink()
        self.cli("run-role", self.id)
        (self.repo / "mode").write_text("fix")
        self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "stopped")
        if sys.platform == "darwin":
            self.assertEqual(self.sounds(), ["Sosumi"] * 3)
        self.assertIn("replan", self.data("handoff")["next_action"])
        self.cli("replan", self.id)
        (self.repo / "mode").unlink()
        for _ in range(2):
            self.cli("run-role", self.id)
        (self.repo / "mode").write_text("stop")
        self.assertEqual(self.data("run", self.id, "--foreground")["phase"], "stopped")

    def test_orphan_and_conflict(self):
        second = self.data("start", "--text", "new", "--branch", "second")["id"]
        self.background()
        self.cli("run-role", second, fail=True)
        self.cli("stop", self.id)
        self.git("switch", "-q", "feature/test")
        (self.repo / "mode").write_text("wait")
        p = self.spawn()
        child = self.wait_started(p)
        p.kill()
        p.wait(5)
        self.assertEqual(self.data("handoff", self.id)["progress"], "interrupted")
        self.assertIn("子プロセス", self.cli("run-role", self.id, fail=True))
        os.kill(child, signal.SIGTERM)
        (self.repo / "mode").unlink()
        deadline = time.monotonic() + 5
        group = self.state()["execution"]["group"]
        while time.monotonic() < deadline:
            try:
                os.killpg(group, 0)
            except ProcessLookupError:
                break
            except PermissionError:
                pass
            time.sleep(.03)
        self.assertEqual(self.data("run-role", self.id)["phase"], "planner")
        if sys.platform == "darwin":
            self.assertEqual(self.sounds().count("Sosumi"), 0)
