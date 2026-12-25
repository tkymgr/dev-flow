"""Local, per-user mobile notification secrets in Windows Credential Manager."""

import ctypes as c
from ctypes.wintypes import BOOL, DWORD, FILETIME, LPCWSTR, LPVOID, LPWSTR

TARGETS = {"pushcut.secret": "dev-flow:Pushcut:api.pushcut.io",
           "ntfy.secret": "dev-flow:ntfy:ntfy.sh",
           "mobile.enabled": "dev-flow:notifications:mobile:enabled",
           "pushcut.paused": "dev-flow:notifications:pushcut:paused",
           "ntfy.paused": "dev-flow:notifications:ntfy:paused"}
GENERIC = 1
LOCAL_MACHINE = 2
NOT_FOUND = 1168


class Credential(c.Structure):
    _fields_ = [
        ("Flags", DWORD), ("Type", DWORD), ("TargetName", LPWSTR), ("Comment", LPWSTR),
        ("LastWritten", FILETIME), ("CredentialBlobSize", DWORD), ("CredentialBlob", LPVOID),
        ("Persist", DWORD), ("AttributeCount", DWORD), ("Attributes", LPVOID),
        ("TargetAlias", LPWSTR), ("UserName", LPWSTR),
    ]


api = c.WinDLL("advapi32", use_last_error=True)
pointer = c.POINTER(Credential)
api.CredReadW.argtypes = (LPCWSTR, DWORD, DWORD, c.POINTER(pointer))
api.CredReadW.restype = BOOL
api.CredFree.argtypes = (LPVOID,)
api.CredFree.restype = None
api.CredWriteW.argtypes = (pointer, DWORD)
api.CredWriteW.restype = BOOL
api.CredDeleteW.argtypes = (LPCWSTR, DWORD, DWORD)
api.CredDeleteW.restype = BOOL


def read(key):
    entry = pointer()
    if not api.CredReadW(TARGETS[key], GENERIC, 0, c.byref(entry)):
        if c.get_last_error() == NOT_FOUND:
            raise FileNotFoundError
        raise c.WinError(c.get_last_error())
    try:
        item = entry.contents
        if not item.CredentialBlob or not 0 < item.CredentialBlobSize <= 2560:
            raise ValueError("Invalid notification credential.")
        return c.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("ascii")
    finally:
        api.CredFree(entry)


def store(key, secret):
    buf = c.create_string_buffer(secret.encode("ascii"))
    entry = Credential(Type=GENERIC, TargetName=TARGETS[key], UserName="dev-flow", Persist=LOCAL_MACHINE,
                       CredentialBlob=c.addressof(buf), CredentialBlobSize=len(buf) - 1)
    try:
        if not api.CredWriteW(c.byref(entry), 0):
            raise c.WinError(c.get_last_error())
    finally:
        c.memset(buf, 0, len(buf))


def disable(key):
    if not api.CredDeleteW(TARGETS[key], GENERIC, 0) and c.get_last_error() != NOT_FOUND:
        raise c.WinError(c.get_last_error())
