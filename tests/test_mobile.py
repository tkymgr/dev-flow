"""Offline delivery checks. Never read the user's destinations or send a notification."""

import argparse
import base64
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import flow
import notifications
import ntfy
import pushcut

TOPIC = "fixture-topic-0123456789abcdef"
TOKEN = "tk_fixture_only"
RUN = "abcdef012345"


class DeliveryTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "mobile settings")
    def test_switches_keep_credentials_and_do_not_replay(self):
        if os.name == "nt":
            import windows_credentials as credentials
            targets = {key: "dev-flow-test:" + uuid.uuid4().hex for key in credentials.TARGETS}
            self.enterContext(patch.object(credentials, "TARGETS", targets))
            for key in targets:
                self.addCleanup(credentials.disable, key)
        else:
            temp = self.enterContext(tempfile.TemporaryDirectory())
            self.enterContext(patch.object(pushcut, "settings_parent", return_value=Path(temp)))
        output = self.enterContext(redirect_stdout(io.StringIO()))
        desktop = self.enterContext(patch.object(notifications, "emit"))
        post = self.enterContext(patch.object(pushcut, "post", return_value="sent"))
        self.enterContext(patch.object(flow, "git", side_effect=AssertionError))

        def invoke(*args, code=0):
            with patch.object(sys, "argv", ["flow.py", *args]):
                self.assertEqual(flow.main(), code)

        invoke("mobile", "status")
        self.assertFalse(ntfy.enabled())
        pushcut.store("fixture_secret")
        pushcut.store(TOPIC + ":" + TOKEN, ntfy.FILENAME)
        invoke("mobile", "status")
        self.assertFalse(pushcut.enabled())
        self.assertFalse(ntfy.enabled())
        self.assertIn("スマホ通知全体 のスイッチは OFF", output.getvalue())
        invoke("pushcut", "test", "approval", code=1)
        invoke("ntfy", "test", "approval", code=1)
        invoke("mobile", "on")
        self.assertTrue(ntfy.enabled())
        invoke("ntfy", "off")
        self.assertTrue(pushcut.enabled())
        self.assertFalse(ntfy.enabled())
        invoke("mobile", "off")
        invoke("mobile", "off")
        self.assertFalse(pushcut.enabled())
        invoke("pushcut", "test", "approval", code=1)
        invoke("ntfy", "test", "stopped", code=1)
        state = {"id": RUN}
        with notifications.delivery():
            notifications.save_notice(lambda *_: None, None, state, "stopped", ("stop",))
        desktop.assert_called_once()
        invoke("mobile", "on")
        self.assertTrue(pushcut.enabled())
        self.assertFalse(ntfy.enabled())
        invoke("ntfy", "on")
        self.assertTrue(ntfy.enabled())
        self.assertEqual(ntfy.read(), (TOPIC, TOKEN))
        self.assertEqual(pushcut.read_secret(), "fixture_secret")
        with notifications.delivery():
            notifications.save_notice(lambda *_: None, None, state, "stopped", ("stop",))
        post.assert_not_called()
        with notifications.delivery():
            notifications.save_notice(lambda *_: None, None, state, "cleanup-complete", ("done",))
            invoke("mobile", "off")
        post.assert_not_called()
        for secret in ("fixture_secret", TOPIC, TOKEN):
            self.assertNotIn(secret, output.getvalue())

    def test_independent_channels_once_after_save(self):
        state = {"id": RUN}
        with patch.object(sys, "platform", "win32"), patch.object(notifications, "emit") as desktop, \
                patch.object(pushcut, "enabled", return_value=True), patch.object(ntfy, "enabled", return_value=True), \
                patch.object(pushcut, "send", side_effect=OSError) as iphone, patch.object(ntfy, "send") as phone:
            with notifications.delivery():
                for _ in range(2):
                    notifications.save_notice(lambda *_: None, None, state, "stopped", ("decision",))
                self.assertEqual(state["last_notification"], {"event": "stopped", "sequence": 1})
                desktop.assert_not_called()
                phone.assert_not_called()
            desktop.assert_called_once_with("stopped", RUN, speak=True)
            iphone.assert_called_once_with("stopped")
            phone.assert_called_once_with("stopped")

    def test_windows_desktop_uses_fixed_text_and_mute(self):
        with patch.dict(sys.modules, windows_runtime=SimpleNamespace(system_directory=lambda: Path("System32"))), \
                patch.object(sys, "platform", "win32"), patch("notifications._call") as call:
            notifications.emit("stopped", "bad-id")
            call.assert_not_called()
            for mute in ("0", "1"):
                with patch.dict(os.environ, DEV_FLOW_SPEAK=mute):
                    notifications.emit("awaiting-commit", RUN)
                argv, timeout = call.call_args.args
                self.assertIn("-NoProfile", argv)
                script = base64.b64decode(argv[-1]).decode("utf-16le")
                self.assertIn("ShowBalloonTip", script)
                self.assertIn("コミット承認待ち（" + RUN + "）", script)
                self.assertEqual("SAPI.SpVoice" in script, mute == "1")

    def test_topic_validation_and_invalid_settings(self):
        for value in ("short:", "a/b:" + TOKEN, TOPIC + ':bad', TOPIC + ':tk_x\nurl=bad',
                      TOPIC + '":', "a" * 65 + ":", "https://ntfy.sh/" + TOPIC):
            with self.assertRaises(ValueError):
                ntfy.parse(value)
        with patch.object(sys, "platform", "darwin"), patch.object(pushcut, "muted", return_value=False), \
                patch.object(pushcut, "read_setting", return_value="bad"), \
                patch.object(pushcut, "post") as post:
            self.assertFalse(ntfy.enabled())
            self.assertEqual(ntfy.send("approval"), "unavailable")
            post.assert_not_called()

    def test_windows_curl_takes_no_secrets_in_argv(self):
        runtime = SimpleNamespace(system_directory=lambda: Path("Windows/System32"))
        with patch.dict(sys.modules, windows_runtime=runtime), patch.object(sys, "platform", "win32"), \
                patch.object(pushcut, "muted", return_value=False), \
                patch.object(pushcut, "read_setting", side_effect=["fixture_secret", TOPIC + ":" + TOKEN]), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "200")) as run:
            self.assertEqual(pushcut.send("approval"), "sent")
            self.assertEqual(ntfy.send("completed"), "sent")
            first, second = run.call_args_list
            self.assertIn("Content-Length: 0", first.args[0])
            self.assertNotIn("Content-Length: 0", second.args[0])
            self.assertIn("Authorization: Bearer " + TOKEN, second.kwargs["input"])
            self.assertIn("https://ntfy.sh/" + TOPIC, second.kwargs["input"])
            self.assertIn("全工程が完了", second.kwargs["input"])
            for invocation in (first, second):
                self.assertEqual(Path(invocation.args[0][0]).name, "curl.exe")
                self.assertIn("NUL", invocation.args[0])
                self.assertIn("--no-location", invocation.args[0])
                for secret in ("fixture_secret", TOPIC, TOKEN):
                    self.assertNotIn(secret, str(invocation.args))
                    self.assertNotIn(secret, str(invocation.kwargs["env"]))

    def test_ntfy_cli_offline(self):
        with patch.object(sys, "platform", "darwin"), patch.object(flow, "git") as git, \
                patch.object(pushcut, "store") as store, patch.object(pushcut, "disable") as disable, \
                patch.object(pushcut, "muted", return_value=False), \
                patch.object(pushcut, "read_setting", return_value=TOPIC + ":"), \
                patch("getpass.getpass", side_effect=[TOPIC, ""]), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "200")) as run, \
                redirect_stdout(io.StringIO()) as output:
            for action in ("configure", "status", "disable"):
                with patch.object(sys, "argv", ["flow.py", "ntfy", action]):
                    self.assertEqual(flow.main(), 0)
            store.assert_called_once_with(TOPIC + ":", ntfy.FILENAME)
            disable.assert_called_once_with(ntfy.FILENAME)
            git.assert_not_called()
            run.assert_not_called()
            for kind in ntfy.MESSAGES:
                self.assertEqual(ntfy.cli(argparse.Namespace(ntfy="test", kind=kind)), 0)
                config = run.call_args.kwargs["input"]
                self.assertNotIn("Authorization", config)
                self.assertIn(ntfy.MESSAGES[kind], config)
            run.side_effect = OSError(TOPIC)
            self.assertEqual(ntfy.cli(argparse.Namespace(ntfy="test", kind="approval")), 1)
            self.assertNotIn(TOPIC, output.getvalue())

    @unittest.skipUnless(os.name == "nt", "Windows credential manager")
    def test_windows_credentials_are_independent(self):
        import windows_credentials as credentials
        targets = {key: "dev-flow-test:" + uuid.uuid4().hex for key in credentials.TARGETS}
        with patch.object(credentials, "TARGETS", targets):
            try:
                pushcut.store("fixture_secret")
                pushcut.store(TOPIC + ":" + TOKEN, ntfy.FILENAME)
                self.assertEqual(ntfy.read(), (TOPIC, TOKEN))
                pushcut.disable(ntfy.FILENAME)
                self.assertFalse(ntfy.enabled())
                self.assertEqual(pushcut.read_secret(), "fixture_secret")
            finally:
                for key in targets:
                    credentials.disable(key)

    @unittest.skipUnless(sys.platform == "darwin", "macOS settings")
    def test_mac_settings_are_independent(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(pushcut, "settings_parent", return_value=Path(temp)):
            pushcut.store("fixture_secret")
            pushcut.store("on", "mobile.enabled")
            pushcut.store(TOPIC + ":", ntfy.FILENAME)
            self.assertEqual(ntfy.read(), (TOPIC, ""))
            self.assertEqual((Path(temp) / "dev-flow/ntfy.secret").stat().st_mode & 0o777, 0o600)
            pushcut.disable()
            self.assertTrue(ntfy.enabled())
            pushcut.disable(ntfy.FILENAME)
            self.assertFalse(ntfy.enabled())
