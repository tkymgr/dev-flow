import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import errno
import getpass
import io
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
if os.name != "nt":
    import pty
    import termios
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import execution
import flow
import notifications
from operations import save
import pushcut

SECRET = "fictional-test-value_~"
URL = f"https://api.pushcut.io/{SECRET}/notifications/FlowApproval"
RUN = "abcdef012345"


@unittest.skipIf(sys.platform == "win32", "POSIX fixtures")
class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(notifications.ntfy, "enabled", return_value=False))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        parent = self.home / "Library/Application Support"
        parent.mkdir(parents=True)
        self.directory = parent / "dev-flow"
        self.file = self.directory / "pushcut.secret"
        self.enterContext(patch.object(pushcut.sys, "platform", "darwin"))
        account = SimpleNamespace(pw_dir=str(self.home))
        self.account = self.enterContext(patch.object(pushcut, "pwd", SimpleNamespace(getpwuid=Mock(return_value=account))))
        self.curl = self.enterContext(patch.object(pushcut, "subprocess", SimpleNamespace(
            run=Mock(return_value=subprocess.CompletedProcess([], 0, "200")),
            PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL, SubprocessError=subprocess.SubprocessError,
        )))

    def cli(self, command, kind=None):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pushcut.cli(argparse.Namespace(pushcut=command, kind=kind))
        self.assertNotIn(SECRET, out.getvalue() + err.getvalue())
        return code, out.getvalue()

    def configure(self, url=URL):
        with patch.object(pushcut.getpass, "getpass", return_value=url) as prompt:
            code, _ = self.cli("configure")
        self.assertIn("非表示", prompt.call_args.args[0])
        return code

    def test_configure_status_replace_and_disable_are_offline(self):
        pushcut.store("on", "mobile.enabled")
        self.assertIn("未設定", self.cli("status")[1])
        self.assertEqual(self.configure(), 0)
        self.account.getpwuid.assert_called_with(os.getuid())
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file.read_text(), SECRET)
        self.assertIn("有効", self.cli("status")[1])
        self.assertEqual(self.configure(URL.replace(SECRET, "x")), 0)
        self.assertEqual(self.file.read_text(), "x")
        for _ in range(2):
            self.assertEqual(self.cli("disable")[0], 0)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.cli("test", "approval")[0], 1)
        self.curl.run.assert_not_called()

    def test_invalid_urls_do_not_replace_existing_value(self):
        self.assertEqual(self.configure(), 0)
        for url in (
            URL.replace(SECRET, ""), URL.replace(SECRET, "."), URL.replace(SECRET, ".."),
            URL + "/", URL + "?", URL + "#", URL + "\n", " " + URL,
            URL.replace("https://", "http://"), URL.replace("api.pushcut.io", "api.pushcut.io.example"),
            URL.replace("api.pushcut.io", "user@api.pushcut.io"), URL.replace(".io/", ".io:443/"),
            URL.replace(SECRET, "x/y"), URL.replace(SECRET, "x%2Fy"), URL.replace(SECRET, "x'y"),
            URL.replace(SECRET, 'x"y'), URL.replace(SECRET, "x\\y"), URL.replace(SECRET, "x\ty"),
            URL.replace("FlowApproval", "FlowStopped"),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.configure(url), 1)
                self.assertEqual(self.file.read_text(), SECRET)
        self.curl.run.assert_not_called()

    def test_noninteractive_cancel_eof_or_write_failure_keeps_settings(self):
        self.configure()

        def no_tty(*args):
            warnings.warn("fallback", getpass.GetPassWarning)
            self.fail("getpass proceeded to an echoed input")

        for error in (EOFError(), KeyboardInterrupt(), no_tty):
            with self.subTest(error=type(error)), patch.object(pushcut.getpass, "getpass", side_effect=error):
                self.assertEqual(self.cli("configure")[0], 1)
                self.assertEqual(self.file.read_text(), SECRET)
        with patch.object(pushcut.os, "replace", side_effect=OSError(SECRET)):
            self.assertEqual(self.configure(URL.replace(SECRET, "replacement")), 1)
        self.assertEqual(self.file.read_text(), SECRET)
        self.assertEqual(list(self.directory.iterdir()), [self.file])
        self.curl.run.assert_not_called()

    def test_atomic_read_and_replacement(self):
        self.configure()
        values = ("old_value", "new_value")
        pushcut.store(values[0])
        with ThreadPoolExecutor(max_workers=3) as pool:
            writers = [pool.submit(pushcut.store, values[index % 2]) for index in range(24)]
            readers = [pool.submit(pushcut.read_secret) for _ in range(24)]
            for writer in writers:
                writer.result()
            self.assertTrue(all(reader.result() in values for reader in readers))
        self.assertEqual(list(self.directory.iterdir()), [self.file])

    def test_unsafe_file_mode_contents_links_fifo_and_owner(self):
        pushcut.store("on", "mobile.enabled")
        self.configure()
        for mode in (0o644, 0o400, 0o660):
            with self.subTest(mode=mode):
                self.file.chmod(mode)
                self.assertEqual(self.cli("test", "approval")[0], 1)
        self.file.chmod(0o600)
        self.directory.chmod(0o755)
        self.assertIn("利用できません", self.cli("status")[1])
        self.directory.chmod(0o700)
        for value in ("", "bad\n", "x%2F", ".."):
            self.file.write_text(value)
            self.assertEqual(pushcut.send("approval"), "unavailable")
        self.file.write_text(SECRET)
        uid, real_stat = os.getuid(), os.stat

        def other_owner(path, *args, **kwargs):
            real = real_stat(path, *args, **kwargs)
            return SimpleNamespace(st_uid=uid + 1, st_mode=real.st_mode, st_nlink=real.st_nlink)

        with patch.object(pushcut.os, "stat", side_effect=other_owner):
            self.assertEqual(pushcut.send("approval"), "unavailable")
        target = self.home / "elsewhere"
        self.file.rename(target)
        self.file.symlink_to(target)
        self.assertEqual(pushcut.send("approval"), "unavailable")
        self.file.unlink()
        os.link(target, self.file)
        self.assertEqual(pushcut.send("approval"), "unavailable")
        self.file.unlink()
        os.mkfifo(self.file, 0o600)
        self.assertEqual(pushcut.send("approval"), "unavailable")
        self.file.unlink()
        moved = self.directory.with_name("moved")
        self.directory.rename(moved)
        self.directory.symlink_to(moved, target_is_directory=True)
        self.assertEqual(pushcut.send("approval"), "unavailable")
        self.curl.run.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended ACL")
    def test_macos_acl_can_grant_access_beyond_mode(self):
        pushcut.store("on", "mobile.enabled")
        self.configure()
        subprocess.run(["/bin/chmod", "+a", "everyone allow read", str(self.file)], check=True)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(pushcut.send("approval"), "unavailable")
        self.curl.run.assert_not_called()

    def test_fixed_post_requests_only_pass_url_on_stdin(self):
        pushcut.store("on", "mobile.enabled")
        self.configure()
        for kind, name in pushcut.NAMES.items():
            self.curl.run.reset_mock()
            self.assertEqual(self.cli("test", kind)[0], 0)
            self.curl.run.assert_called_once()
            command, = self.curl.run.call_args.args
            options = self.curl.run.call_args.kwargs
            self.assertEqual(command[:2], ("/usr/bin/curl", "--disable"))
            for flag, value in (("--proto", "=https"), ("--proxy", ""),
                                ("--retry", "0"), ("--max-redirs", "0"), ("--connect-timeout", "2"),
                                ("--max-time", "3"), ("--request", "POST"), ("--config", "-"),
                                ("--header", "Content-Length: 0"), ("--output", "/dev/null"),
                                ("--write-out", "%{http_code}")):
                self.assertEqual(command[command.index(flag) + 1], value)
            self.assertEqual(command.count("--header"), 1)
            self.assertIn("--no-location", command)
            self.assertIn("--http1.1", command)
            self.assertIn("--globoff", command)
            self.assertNotIn("--insecure", command)
            self.assertFalse(any(arg.startswith(("--data", "--form", "--json", "--upload-file"))
                                 or arg in ("-d", "-F", "-T") for arg in command))
            self.assertEqual(options["input"], f'url = "https://api.pushcut.io/{SECRET}/notifications/{name}"\n')
            self.assertEqual(options["env"], {})
            self.assertEqual(options["stderr"], subprocess.DEVNULL)
            self.assertEqual(options["timeout"], 4)
            self.assertNotIn(SECRET, str(command))

    def test_http_411_fails_once_for_each_notification(self):
        pushcut.store("on", "mobile.enabled")
        self.configure()
        self.curl.run.return_value = subprocess.CompletedProcess([], 0, "411")
        for kind in ("approval", "stopped"):
            with self.subTest(kind=kind):
                self.curl.run.reset_mock()
                self.assertEqual(self.cli("test", kind), (1, "Pushcut のテスト通知に失敗しました。\n"))
                self.curl.run.assert_called_once()

    def test_redirect_http_and_transport_failures_are_single_attempts(self):
        pushcut.store("on", "mobile.enabled")
        self.configure()
        for status in ("201", "200\n", "301", "307", "404", "429", "500", f"200\nLocation: {URL}"):
            self.curl.run.reset_mock()
            self.curl.run.return_value = subprocess.CompletedProcess([], 0, status)
            self.assertEqual(self.cli("test", "stopped")[0], 1)
            self.curl.run.assert_called_once()
        for code, status in ((6, "000"), (7, "000"), (28, "000"), (60, "000"), (1, "200")):
            self.curl.run.return_value = subprocess.CompletedProcess([], code, status)
            self.curl.run.reset_mock()
            self.assertEqual(self.cli("test", "approval")[0], 1)
            self.curl.run.assert_called_once()
        for error in (FileNotFoundError(SECRET), subprocess.TimeoutExpired(SECRET, 4, output=URL)):
            self.curl.run.side_effect = error
            self.curl.run.reset_mock()
            self.assertEqual(self.cli("test", "approval")[0], 1)
            self.curl.run.assert_called_once()

    def test_non_mac_and_cli_before_git_lookup(self):
        self.configure()
        with patch.object(sys, "argv", ["flow.py", "pushcut", "status"]), patch.object(flow, "git") as git:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(flow.main(), 0)
            git.assert_not_called()
        with patch.object(pushcut.sys, "platform", "linux"):
            self.assertIn("利用できません", self.cli("status")[1])
            self.assertEqual(pushcut.send("approval"), "unavailable")
        self.curl.run.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin", "macOS curl and terminal")
class MacBoundaryTests(unittest.TestCase):
    def test_system_curl_rejects_non_https_without_network(self):
        result = subprocess.run(pushcut.CURL, input='url = "file:///dev/null"\n', env={}, text=True,
                                capture_output=True, timeout=4)
        self.assertEqual((result.returncode, result.stdout), (1, "000"))

    def test_configure_uses_no_echo_and_refuses_no_terminal(self):
        code = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import pushcut
pushcut.settings_parent = lambda: Path(sys.argv[2])
sys.exit(pushcut.cli(type("Args", (), {"pushcut": "configure"})()))
"""
        with tempfile.TemporaryDirectory() as directory:
            argv = [sys.executable, "-B", "-c", code, str(Path(pushcut.__file__).parent), directory]
            result = subprocess.run(argv, input=URL + "\n", text=True,
                                    capture_output=True, start_new_session=True, timeout=4)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn(SECRET, result.stdout + result.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])
            master, slave = pty.openpty()
            try:
                child = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
                with child:
                    try:
                        ready, _, _ = select.select([master], [], [], 4)
                        self.assertTrue(ready)
                        output = os.read(master, 4096)
                        self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)
                        os.write(master, (URL + "\n").encode())
                        self.assertEqual(child.wait(4), 0)
                        while select.select([master], [], [], 0)[0]:
                            try:
                                output += os.read(master, 4096)
                            except OSError as error:
                                if error.errno != errno.EIO:
                                    raise
                                break
                        self.assertNotIn(SECRET.encode(), output)
                    finally:
                        if child.poll() is None:
                            child.kill()
            finally:
                os.close(slave)
                os.close(master)
            self.assertEqual((Path(directory) / "dev-flow/pushcut.secret").read_text(), SECRET)


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(notifications.ntfy, "enabled", return_value=False))
        self.enterContext(patch.object(sys, "platform", "darwin"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / RUN
        self.folder.mkdir()
        self.run = dict(id=RUN, phase="commit-prep", attempt=1, tree="reviewed", worktree=str(self.folder))
        save(self.folder, self.run)
        local = patch.object(notifications, "emit")
        local.start()
        self.addCleanup(local.stop)
        enabled = patch.object(pushcut, "enabled", return_value=True)
        self.enabled = enabled.start()
        self.addCleanup(enabled.stop)
        transport = patch.object(pushcut, "send")
        self.send = transport.start()
        self.addCleanup(transport.stop)

    def current(self):
        return execution.read(self.folder)

    def owner(self):
        self.run = self.current()
        execution.reserve(self.folder, self.run, False)
        self.run["execution"]["status"] = "running"
        save(self.folder, self.run)
        return execution.Owner(self.folder, self.run["execution"]["generation"])

    def test_disabled_event_is_not_replayed_after_enabling(self):
        self.enabled.return_value = False
        with notifications.delivery():
            notifications.save_notice(save, self.folder, self.run, "awaiting-commit", ("event", 1))
            self.enabled.return_value = True
        with notifications.delivery():
            notifications.save_notice(save, self.folder, self.current(), "awaiting-commit", ("event", 1))
        self.send.assert_not_called()

    def test_cancellation_and_expired_owner_have_no_approval(self):
        owner = self.owner()
        self.run["phase"] = "awaiting-commit"
        owner.completion = notifications.role_completion(self.run)
        self.run["execution"]["status"] = "stopping"
        save(self.folder, self.run)
        with notifications.delivery():
            owner.finish(RuntimeError("stop requested"), Mock())
        self.assertEqual(self.current()["execution"]["status"], "cancelled")
        with notifications.delivery(), self.assertRaises(RuntimeError):
            owner.finish(None, Mock())
        self.send.assert_not_called()

    def test_automatic_recovery_is_silent(self):
        for _ in range(2):
            self.owner()
            with notifications.delivery(), execution.transaction(self.folder):
                self.assertTrue(execution.recover(self.folder, self.current()))
        self.send.assert_not_called()
        notifications.emit.assert_not_called()

    def test_operation_preserves_disk_state_and_original_error(self):
        memory = self.run | {"phase": "uncommitted"}
        failure = RuntimeError("private details")
        self.send.side_effect = RuntimeError("provider error " + SECRET)
        for _ in range(2):
            with self.assertRaises(RuntimeError) as raised, notifications.delivery(), execution.transaction(self.folder):
                with notifications.operation(RUN, self.folder, ("merge-operation", "approved")):
                    self.assertNotEqual(memory["phase"], self.current()["phase"])
                    raise failure
            self.assertIs(raised.exception, failure)
        self.assertEqual(self.current()["phase"], self.run["phase"])
        self.assertNotIn("private details", (self.folder / "state.json").read_text())
        self.send.assert_called_once_with("stopped")

    def test_failed_business_or_notification_save_does_not_send(self):
        with patch.object(notifications, "save", side_effect=OSError), notifications.delivery():
            with self.assertRaisesRegex(RuntimeError, "original"):
                with notifications.operation(RUN, self.folder, ("merge-operation", "approved")):
                    raise RuntimeError("original")
            with self.assertRaises(OSError):
                with notifications.operation(RUN, self.folder, ("merge-operation", "approved")) as persist:
                    persist(Mock(side_effect=OSError), self.folder, self.run)
        self.assertNotIn("pushcut_notices", self.current())
        self.send.assert_not_called()

    def test_committer_state_save_failure_suppresses_unsaved_event(self):
        self.run.update(phase="awaiting-commit", baseline="base", artifacts={})
        save(self.folder, self.run)
        args = argparse.Namespace(approve="reviewed", message=None, context=None)
        with patch.object(flow, "check_checkout"), patch.object(flow.modules, "gate"), \
                patch.object(flow, "git", side_effect=["base", "base-tree", "base-tree"]), \
                patch.object(flow, "snapshot", return_value="reviewed"), \
                patch.object(flow, "execute", return_value=(dict(decision="complete", report="report"), {})), \
                patch.object(flow, "save", side_effect=OSError("state write failed")):
            with self.assertRaisesRegex(OSError, "state write failed"), notifications.delivery():
                flow.commit(self.folder, self.run, args)
        notifications.emit.assert_not_called()
        self.assertEqual(self.current()["phase"], "awaiting-commit")
        self.send.assert_not_called()

    def test_parallel_state_transactions_queue_one_delivery(self):
        def record():
            with notifications.delivery(), execution.transaction(self.folder):
                notifications.save_notice(save, self.folder, self.current(), "awaiting-commit", ("same",))
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(record) for _ in range(2)]
            for future in futures:
                future.result()
        self.send.assert_called_once_with("approval")


if __name__ == "__main__":
    unittest.main()
