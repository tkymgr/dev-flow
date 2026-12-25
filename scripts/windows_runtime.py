"""Win32 locks and process trees for dev-flow (standard library only)."""

from contextlib import contextmanager
import ctypes as c
from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPVOID
import msvcrt
import os
import subprocess
import sys
import threading
import time

kernel = c.WinDLL("kernel32", use_last_error=True)


def api(name, result, *args):
    function = getattr(kernel, name)
    function.restype = result
    function.argtypes = args
    return function


class Overlapped(c.Structure):
    _fields_ = [("internal", c.c_size_t), ("high", c.c_size_t),
                ("offset", DWORD), ("offset_high", DWORD), ("event", HANDLE)]


class BasicLimits(c.Structure):
    _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", DWORD),
                ("minimum", c.c_size_t), ("maximum", c.c_size_t), ("active", DWORD),
                ("affinity", c.c_size_t), ("priority", DWORD), ("scheduling", DWORD)]


class ExtendedLimits(c.Structure):
    _fields_ = [("basic", BasicLimits), ("io_counters", c.c_uint64 * 6),
                ("memory_limits", c.c_size_t * 4)]


class Accounting(c.Structure):
    _fields_ = [("times", c.c_int64 * 4), ("faults", DWORD), ("total", DWORD),
                ("active", DWORD), ("terminated", DWORD)]


lock_file = api("LockFileEx", BOOL, HANDLE, DWORD, DWORD, DWORD, DWORD, LPVOID)
create_job = api("CreateJobObjectW", HANDLE, LPVOID, LPCWSTR)
open_job = api("OpenJobObjectW", HANDLE, DWORD, BOOL, LPCWSTR)
set_info = api("SetInformationJobObject", BOOL, HANDLE, DWORD, LPVOID, DWORD)
query_info = api("QueryInformationJobObject", BOOL, HANDLE, DWORD, LPVOID, DWORD, LPVOID)
assign = api("AssignProcessToJobObject", BOOL, HANDLE, HANDLE)
terminate = api("TerminateJobObject", BOOL, HANDLE, DWORD)
close = api("CloseHandle", BOOL, HANDLE)


def check(result):
    if not result:
        raise c.WinError(c.get_last_error())


def lock(stream, *, shared=False, blocking=True):
    # Lock the first byte even on empty files. Closing the handle releases it.
    flags = (0 if shared else 2) | (0 if blocking else 1)
    handle = msvcrt.get_osfhandle(stream.fileno())
    if not lock_file(handle, flags, 0, 1, 0, c.byref(Overlapped())):
        if not blocking and c.get_last_error() == 33:  # ERROR_LOCK_VIOLATION
            raise BlockingIOError("Lock held")
        raise c.WinError(c.get_last_error())


def job_name(pid):
    return f"Local\\dev-flow-{pid}"


def active(job):
    info = Accounting()
    check(query_info(job, 1, c.byref(info), c.sizeof(info), None))
    return bool(info.active)


def group_alive(pid):
    job = open_job(4, False, job_name(pid))  # JOB_OBJECT_QUERY
    if not job:
        if c.get_last_error() == 2:
            return False
        raise c.WinError(c.get_last_error())
    try:
        return active(job)
    finally:
        close(job)


# Keep the child behind the same one-byte gate as POSIX. No shell parsing.
GATE = """import os, subprocess, sys
if os.read(0, 1) != b'1':
    sys.exit(1)
sys.exit(subprocess.call(sys.argv[1:], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr))
"""


@contextmanager
def role_process(command, stdout, stderr):
    with subprocess.Popen([sys.executable, "-I", "-B", "-c", GATE, *command],
                          stdin=subprocess.PIPE, stdout=stdout, stderr=stderr) as process:
        c.set_last_error(0)
        job = create_job(None, job_name(process.pid))
        try:
            check(job)
            if c.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                raise RuntimeError("Windows Job Object 名が重複しています。")
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            check(set_info(job, 9, c.byref(limits), c.sizeof(limits)))
            check(assign(job, int(process._handle)))
            try:
                yield process
            finally:
                if active(job):
                    check(terminate(job, 1))
                    deadline = time.monotonic() + 5
                    while active(job):
                        if time.monotonic() >= deadline:
                            raise RuntimeError("子プロセスの回収を確認できません。")
                        time.sleep(0.03)
        finally:
            if job:
                close(job)
            if process.poll() is None:
                process.kill()
            process.wait()


def communicate(process, prompt, timeout, check_owner):
    # Windows communicate() may block writing a full stdin pipe before its
    # timeout starts. Poll cancellation independently of the writer.
    errors = []

    def write():
        try:
            with process.stdin:
                process.stdin.write(prompt.encode("utf-8"))
        except BrokenPipeError:
            pass
        except OSError as error:
            errors.append(error)

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    deadline = time.monotonic() + timeout if timeout else None
    while process.poll() is None:
        check_owner()
        if deadline and time.monotonic() >= deadline:
            raise subprocess.TimeoutExpired(process.args, timeout)
        time.sleep(0.1)
    if errors:
        raise errors[0]


def run_role(command, stdout, stderr, owner, prompt, timeout):
    process = None
    try:
        with role_process(command, stdout, stderr) as process:
            if owner:
                owner.launch(process, b"1")
            else:
                process.stdin.write(b"1")
                process.stdin.flush()
            communicate(process, prompt, timeout, owner.check if owner else lambda: None)
            return process.returncode
    finally:
        if owner and process and not group_alive(process.pid):
            owner.clear_group()


def start_worker(arguments, worktree, log):
    # A separate hidden console keeps the worker and its descendants independent
    # of the caller's terminal. The generation and owner lease govern admission.
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    with open(log, "xb") as output:
        subprocess.Popen(arguments, cwd=worktree, stdin=subprocess.DEVNULL,
                         stdout=output, stderr=subprocess.STDOUT, startupinfo=startup,
                         creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)


def system_directory():
    from pathlib import Path
    get_directory = api("GetSystemDirectoryW", DWORD, c.wintypes.LPWSTR, DWORD)
    buffer = c.create_unicode_buffer(32768)
    size = get_directory(buffer, len(buffer))
    if not 0 < size < len(buffer):
        raise OSError("Windows system directory unavailable.")
    return Path(buffer.value)
