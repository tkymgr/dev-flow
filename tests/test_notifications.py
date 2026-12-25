import subprocess
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import notifications

RUN = "abcdef012345"


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(notifications.ntfy, "enabled", return_value=False))
        platform = patch.object(notifications.sys, "platform", "darwin")
        platform.start()
        self.addCleanup(platform.stop)
        command = patch.object(notifications.subprocess, "run")
        self.command = command.start()
        self.addCleanup(command.stop)
        environment = patch.dict(notifications.os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def test_event_sounds_and_speech(self):
        expected = {
            "awaiting-commit": ("Submarine", True), "awaiting-publish": ("Glass", True),
            "awaiting-merge": ("Glass", True), "stopped": ("Sosumi", True),
            "cleanup-complete": ("Glass", True),
        }
        self.assertEqual(notifications.EVENTS.keys(), expected.keys())
        for event, (sound, speak) in expected.items():
            with self.subTest(event=event):
                self.command.reset_mock()
                notifications.emit(event, RUN)
                first, *rest = self.command.call_args_list
                args, = first.args
                self.assertEqual(args[:4], ["osascript", "-e", notifications.APPLE_SCRIPT, "--"])
                self.assertIn("on run argv", args[2])
                self.assertNotIn(RUN, args[2])
                self.assertTrue(args[4].endswith(f"（{RUN}）"))
                self.assertEqual(args[5:], ["dev-flow", sound])
                self.assertEqual(first.kwargs["timeout"], 5)
                self.assertEqual(len(rest), int(speak))
                if speak:
                    argv, = rest[0].args
                    self.assertEqual(len(argv), 2)
                    self.assertEqual(argv[0], "say")
                    self.assertRegex(argv[1], "[ぁ-んァ-ン一-龠]")
                    self.assertNotIn(RUN, argv[1])
                    self.assertEqual(rest[0].kwargs["timeout"], 10)
                for call in self.command.call_args_list:
                    for stream in ("stdin", "stdout", "stderr"):
                        self.assertEqual(call.kwargs[stream], subprocess.DEVNULL)
                    self.assertTrue(call.kwargs["check"])
                    self.assertFalse(call.kwargs.get("shell", False))

    def test_only_exact_zero_disables_speech(self):
        for value in (None, "", "0", "1", "00", " 0"):
            with self.subTest(value=value):
                self.command.reset_mock()
                if value is not None:
                    notifications.os.environ["DEV_FLOW_SPEAK"] = value
                notifications.emit("stopped", RUN)
                self.assertEqual([c.args[0][0] for c in self.command.call_args_list],
                                 ["osascript"] if value == "0" else ["osascript", "say"])

    def test_invalid_ids_unknown_events_and_non_mac(self):
        for bad in (None, 42, RUN[:-1], RUN + "0", RUN + "\n", 'abcdef01234"', RUN.upper()):
            notifications.emit("stopped", bad)
        notifications.emit("free-text", RUN)
        with patch.object(notifications.sys, "platform", "linux"):
            notifications.emit("stopped", RUN)
        self.command.assert_not_called()

    def test_each_command_failure_is_isolated(self):
        for command in ("osascript", "say"):
            for error in (FileNotFoundError(), subprocess.CalledProcessError(1, command),
                          subprocess.TimeoutExpired(command, 5)):
                with self.subTest(command=command, error=type(error)):
                    self.command.reset_mock()

                    def invoke(argv, **kwargs):
                        if argv[0] == command:
                            raise error

                    self.command.side_effect = invoke
                    notifications.emit("stopped", RUN)
                    self.assertEqual([c.args[0][0] for c in self.command.call_args_list],
                                     ["osascript", "say"])

    def test_same_saved_event_drives_chat_mac_and_pushcut_once(self):
        run = {"id": RUN}
        expected = {"awaiting-commit": "approval", "awaiting-publish": "approval",
                    "awaiting-merge": "approval", "stopped": "stopped", "cleanup-complete": "completed"}
        with patch.object(notifications.pushcut, "enabled", return_value=True), \
                patch.object(notifications.pushcut, "send") as send:
            for index, (event, kind) in enumerate(expected.items(), 1):
                self.command.reset_mock()
                send.reset_mock()
                saved = []
                with notifications.delivery():
                    for _ in range(2):
                        notifications.save_notice(lambda _, data: saved.append(data.copy()), None, run, event, (event,))
                    self.command.assert_not_called()
                    send.assert_not_called()
                self.assertEqual(saved[0]["last_notification"], {"event": event, "sequence": index})
                self.assertEqual(saved[0], saved[1])
                self.assertEqual([c.args[0][0] for c in self.command.call_args_list], ["osascript", "say"])
                send.assert_called_once_with(kind)

    def test_chat_event_does_not_require_mac_or_pushcut(self):
        run = {"id": RUN}
        with patch.object(notifications.sys, "platform", "linux"), \
                patch.object(notifications.pushcut, "send") as send, notifications.delivery():
            notifications.save_notice(lambda *_: None, None, run, "awaiting-merge", ("audit", "commit"))
        self.assertEqual(run["last_notification"], {"event": "awaiting-merge", "sequence": 1})
        self.command.assert_not_called()
        send.assert_not_called()

    def test_progress_and_automatic_revision_are_silent(self):
        run = {"id": RUN, "revision_parent": "previous"}
        with patch.object(notifications.pushcut, "enabled", return_value=True), \
                patch.object(notifications.pushcut, "send") as send, notifications.delivery():
            for event in ("branch-created", "issue-created", "pr-created", "pr-updated", "model-fallback",
                          "review-retry", "awaiting-commit", "awaiting-publish"):
                notifications.save_notice(lambda *_: None, None, run, event)
        self.assertNotIn("last_notification", run)
        self.command.assert_not_called()
        send.assert_not_called()
