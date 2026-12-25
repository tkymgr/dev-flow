"""Best-effort notifications for dev-flow events."""

from contextlib import contextmanager
from contextvars import ContextVar
import base64
import json
import os
import re
import subprocess
import sys

import ntfy
import pushcut
from operations import save

RUN_ID = re.compile("[a-f0-9]{12}")
TITLE = "dev-flow"
APPLE_SCRIPT = """on run argv
    display notification (item 1 of argv) with title (item 2 of argv) sound name (item 3 of argv)
end run"""
EVENTS = {
    "awaiting-commit": ("コミット承認待ち", "Submarine", "コミットの承認を待っています。", "approval"),
    "awaiting-publish": ("公開承認待ち", "Glass", "公開の承認を待っています。", "approval"),
    "awaiting-merge": ("マージ承認待ち", "Glass", "マージの承認を待っています。", "approval"),
    "stopped": ("判断が必要です", "Sosumi", "開発フローを続けるには判断が必要です。", "stopped"),
    "cleanup-complete": ("全工程完了", "Glass", "開発フローの全工程が完了しました。", "completed"),
}

_delivery = ContextVar("notification_delivery", default=None)


@contextmanager
def delivery():
    """Send after both repository and run locks have been released."""
    pending, callbacks = [], []
    token = _delivery.set((pending, callbacks))
    try:
        yield
    finally:
        _delivery.reset(token)
        try:
            for event, run_id, providers, speak in pending:
                emit(event, run_id, speak=speak)
                for provider in providers:
                    try:
                        provider.send(EVENTS[event][3])
                    except Exception:
                        # Each channel is independent and cannot replace the flow result.
                        pass
        finally:
            for callback in callbacks:
                callback()


def after_delivery(callback):
    delivery_state = _delivery.get()
    if delivery_state is None:
        callback()
    else:
        delivery_state[1].append(callback)


def save_notice(persist, folder, run, event=None, key=(), *, speak=True):
    """Commit a single event for chat, desktop and mobile with the transition."""
    if event not in EVENTS or (run.get("revision_parent") and event in ("awaiting-commit", "awaiting-publish")):
        persist(folder, run)
        return
    kind = EVENTS[event][3]
    # Keep the old identifiers so upgrades do not replay existing waits.
    identifier = [kind, *key]
    notices = run.get("pushcut_notices", [])
    if not isinstance(notices, list) or identifier in notices:
        persist(folder, run)
        return
    update = {"pushcut_notices": [*notices, identifier],
              "last_notification": {"event": event, "sequence": len(notices) + 1}}
    persist(folder, run | update)
    run.update(update)
    state = _delivery.get()
    if state is None:
        emit(event, run["id"], speak=speak)
    elif sys.platform in ("darwin", "win32"):
        providers = [provider for provider in (pushcut, ntfy) if provider.enabled()]
        state[0].append((event, run["id"], providers, speak))


def submodule_wait(run):
    return run["phase"] == "builder" and run.get("submodule", {}).get("status") in ("pending", "restored")


def role_completion(run):
    if run["phase"] == "awaiting-commit":
        return "awaiting-commit", ("commit-approval", run["attempt"], run["tree"])
    if run["phase"] == "stopped":
        return "stopped", ("reviewer-stop", run["attempt"])
    return None, ()


def speak_enabled():
    return os.environ.get("DEV_FLOW_SPEAK") != "0"


def _call(args, timeout):
    try:
        subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=timeout, check=True)
    except (OSError, subprocess.SubprocessError):
        pass


def emit(event, run_id, *, speak=True):
    if (sys.platform not in ("darwin", "win32") or not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id)
            or event not in EVENTS):
        return
    message, sound, speech, _ = EVENTS[event]
    if sys.platform == "win32":
        try:
            from windows_runtime import system_directory
            powershell = system_directory() / "WindowsPowerShell/v1.0/powershell.exe"
        except OSError:
            return
        windows_notice(str(powershell), message, run_id, speech if speak and speak_enabled() else "")
        return
    _call(["osascript", "-e", APPLE_SCRIPT, "--", f"{message}（{run_id}）", TITLE, sound], 5)
    if speak and speech and speak_enabled():
        _call(["say", speech], 10)


@contextmanager
def operation(run_id, folder, key):
    """Report an interruption after preflight has admitted an operation."""
    saving_failed = False

    def persist(saver, *args):
        nonlocal saving_failed
        try:
            saver(*args)
        except BaseException:
            saving_failed = True
            raise

    try:
        yield persist
    except Exception:
        if not saving_failed:
            try:
                # The operation might have changed its in-memory state before failing.
                current = json.loads((folder / "state.json").read_text(encoding='utf-8'))
                if isinstance(current, dict) and current.get("id") == run_id:
                    save_notice(save, folder, current, "stopped", key)
            except (OSError, ValueError):
                pass
        raise


def windows_notice(powershell, message, run_id, speech):
    """Only fixed event text and the validated hexadecimal ID enter PowerShell."""
    script = """
$ErrorActionPreference = 'Stop'
$icon = $null
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $icon = New-Object System.Windows.Forms.NotifyIcon
    $icon.Icon = [System.Drawing.SystemIcons]::Information
    $icon.Visible = $true
    $icon.ShowBalloonTip(5000, 'dev-flow', '%s（%s）', [System.Windows.Forms.ToolTipIcon]::Info)
} catch {}
""" % (message, run_id)
    if speech:
        script += """
try {
    $voice = New-Object -ComObject SAPI.SpVoice
    $voices = $voice.GetVoices('Language=411')
    if ($voices.Count -gt 0) {
        $voice.Voice = $voices.Item(0)
        [void]$voice.Speak('%s')
    }
} catch {}
""" % speech
    script += """
if ($null -ne $icon) {
    Start-Sleep -Seconds 5
    $icon.Dispose()
}
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    _call([powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
           "-EncodedCommand", encoded], 18)
