"""Native checks and PowerShell formatting for the checkout-specific rule."""
import os
from pathlib import Path
import re
import subprocess


def command_line(prefix):
    # The command name must be a literal (not a PowerShell invocation expression).
    # Use single quotes for arguments, including non-ASCII paths and spaces.
    if not re.fullmatch(r"[A-Za-z]:\\[\w.\\~+-]+", prefix[0]):
        raise ValueError("A literal absolute python.exe path is required.")
    if any(any(c in s for c in "\r\n\u2018\u2019\u201a\u201b") for s in prefix):
        raise ValueError("Unsupported quotation mark or newline in the command path.")
    return " ".join([prefix[0], *("'" + arg.replace("'", "''") + "'" for arg in prefix[1:])])


def python_path(executable):
    import ctypes
    from ctypes import wintypes
    from windows_runtime import api

    path = str(executable)
    if re.fullmatch(r"[A-Za-z]:\\[\w.\\~+-]+", path):
        return path
    short_name = api("GetShortPathNameW", wintypes.DWORD, wintypes.LPCWSTR,
                     wintypes.LPWSTR, wintypes.DWORD)
    buf = ctypes.create_unicode_buffer(32768)
    size = short_name(path, buf, len(buf))
    if not 0 < size < len(buf) or not Path(buf.value).samefile(executable):
        raise ValueError("Use a local Python installation with a path without spaces.")
    command_line([buf.value])
    return buf.value


# An existing shared directory must never become a source of privileged commands.
# Inspect ACLs only. Never change ACLs, sandbox options or execution policies.
CHECK_ACL = r"""
$ErrorActionPreference = 'Stop'
$sid = [Security.Principal.SecurityIdentifier]
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$trusted = @($me, 'S-1-5-18', 'S-1-5-32-544')
$acl = [IO.Directory]::GetAccessControl($env:DEV_FLOW_CHECK_DIRECTORY)
if ($acl.GetOwner($sid).Value -notin $trusted) {
    [Console]::Error.WriteLine('The owner is not the current user, Administrators or SYSTEM.')
    exit 1
}
$rights = [Security.AccessControl.FileSystemRights]'Write,Delete,DeleteSubdirectoriesAndFiles,ChangePermissions,TakeOwnership'
foreach ($ace in $acl.GetAccessRules($true,$true,$sid)) {
    # CREATOR OWNER in an inherit-only entry grants rights to the creator of a new child.
    if ($ace.IdentityReference.Value -eq 'S-1-3-0' -and
        ($ace.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly)) {continue}
    if ($ace.AccessControlType -eq 'Allow' -and ($ace.FileSystemRights -band $rights) -and
        $ace.IdentityReference.Value -notin ($trusted + "S-1-3-4")) {
        [Console]::Error.WriteLine('Additional write access detected: ' + $ace.FileSystemRights)
        exit 1
    }
}
exit 0
"""


def verify_directory(directory):
    from windows_runtime import system_directory
    system = system_directory()
    shell = system / "WindowsPowerShell/v1.0/powershell.exe"
    check = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", CHECK_ACL],
                           cwd=system, env=dict(os.environ, DEV_FLOW_CHECK_DIRECTORY=str(directory)),
                           stdin=subprocess.DEVNULL, timeout=20)
    if check.returncode:
        raise ValueError(f"Use a private NTFS directory for Codex settings: {directory}")
