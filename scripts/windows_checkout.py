"""Win32 filesystem primitives for the guarded submodule checkout."""

from contextlib import ExitStack, contextmanager
import ctypes as c
from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPVOID
import msvcrt
import os
from pathlib import Path
import stat

from operations import require
from windows_runtime import api, check, close

create_file = api("CreateFileW", HANDLE, LPCWSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE)
set_info = api("SetFileInformationByHandle", BOOL, HANDLE, DWORD, LPVOID, DWORD)
get_info = api("GetFileInformationByHandleEx", BOOL, HANDLE, DWORD, LPVOID, DWORD)
OPEN_REPARSE_POINT = 0x00200000
BACKUP_SEMANTICS = 0x02000000
DELETE = 0x10000


def open_handle(path, access, share, disposition, flags=0):
    handle = create_file(str(path.absolute()), access, share, None, disposition,
                         flags | OPEN_REPARSE_POINT, None)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    return handle


def regular(handle, directory):
    tag = (DWORD * 2)()
    check(get_info(handle, 9, c.byref(tag), c.sizeof(tag)))  # FileAttributeTagInfo
    require(not tag[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and bool(tag[0] & stat.FILE_ATTRIBUTE_DIRECTORY) == directory,
            "Windows の再解析ポイントまたはファイル型の変更を検出しました。")


def pin(stack, path, expected=None):
    # Do not share DELETE. Hold ancestors open as well as the immediate parent.
    handle = open_handle(path, 0x81, 3, 3, BACKUP_SEMANTICS)
    stack.callback(close, handle)
    regular(handle, True)
    info = path.lstat()
    require(info.st_ino and (not expected or os.path.samestat(info, expected)),
            f"親が変更されました: {path}")
    return info


def pin_chain(stack, path):
    absolute = path.absolute()
    for parent in reversed(absolute.parents):
        if parent != Path(parent.anchor):
            pin(stack, parent)
    pin(stack, absolute)


def stream_for(handle, flags, mode):
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | flags)
    except BaseException:
        close(handle)
        raise
    return os.fdopen(fd, mode)


def read_bytes(path, expected):
    handle = open_handle(path, 0x80000000, 1, 3)  # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
    with stream_for(handle, os.O_RDONLY, "rb") as stream:
        regular(handle, False)
        require(os.path.samestat(expected, os.fstat(stream.fileno())), f"検査中に変更: {path}")
        return stream.read()


def move(source, destination):
    # CPython uses MoveFileExW without REPLACE_EXISTING for os.rename on Windows.
    os.rename(source, destination)


def probe(directory, expected, name):
    with ExitStack() as stack:
        pin_chain(stack, directory)
        require(os.path.samestat(expected, directory.lstat()), f"親が変更されました: {directory}")
        path = directory / name
        with path.open("xb") as stream:
            info = os.fstat(stream.fileno())
        try:
            move(path, directory / (name + "-moved"))
            path = directory / (name + "-moved")
        finally:
            if os.path.samestat(info, path.lstat()):
                path.unlink()


class RenameInfo(c.Structure):
    _fields_ = [("replace", DWORD), ("root", HANDLE), ("length", DWORD), ("name", c.c_wchar * 1)]


def publish_index(stream, destination):
    # Rename the open, exclusively owned index.lock without closing it first.
    name = str(destination.absolute()).encode("utf-16le")
    buffer = c.create_string_buffer(c.sizeof(RenameInfo) + len(name))
    info = RenameInfo.from_buffer(buffer)
    info.replace = 1
    info.length = len(name)
    c.memmove(c.addressof(buffer) + RenameInfo.name.offset, name, len(name))
    check(set_info(msvcrt.get_osfhandle(stream.fileno()), 3, buffer, len(buffer)))  # FileRenameInfo


@contextmanager
def index_lock(path):
    handle = open_handle(path, 0x40000000 | DELETE, 1, 1)  # GENERIC_WRITE, CREATE_NEW
    with stream_for(handle, os.O_WRONLY, "wb") as stream:
        try:
            yield stream
        finally:
            if path.exists() and os.path.samestat(path.lstat(), os.fstat(stream.fileno())):
                delete = c.c_ubyte(1)
                check(set_info(handle, 4, c.byref(delete), 1))  # FileDispositionInfo
