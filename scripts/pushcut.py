"""Personal macOS and Windows settings and delivery for fixed Pushcut notifications."""

from contextlib import contextmanager
import ctypes
import errno
import getpass
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid
import warnings

if os.name != "nt":
    import pwd

HOST = "https://api.pushcut.io"
NAMES = {"approval": "FlowApproval", "stopped": "FlowStopped", "completed": "FlowCompleted"}
SECRET = re.compile(r"[A-Za-z0-9._~-]+")
APPROVAL_URL = re.compile(r"https://api\.pushcut\.io/([A-Za-z0-9._~-]+)/notifications/FlowApproval")
FILENAME = "pushcut.secret"
CURL = (
    "/usr/bin/curl", "--disable", "--silent", "--proto", "=https",
    "--no-location", "--max-redirs", "0", "--retry", "0", "--proxy", "",
    "--connect-timeout", "2", "--max-time", "3", "--http1.1", "--globoff", "--request", "POST",
    "--header", "Content-Length: 0",
    "--output", "/dev/null", "--write-out", "%{http_code}", "--config", "-",
)


def valid_secret(value):
    return value not in (".", "..") and SECRET.fullmatch(value) is not None


def settings_parent():
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / "Library" / "Application Support"


def check_stat(info, mode, directory=False):
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    # A concurrent replacement can unlink the inode during either stat call.
    if (not expected_type(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != mode or (not directory and info.st_nlink > 1)):
        raise PermissionError("Unsafe Pushcut settings.")


def check_open(fd, mode, directory=False):
    check_stat(os.fstat(fd), mode, directory=directory)
    if os.uname().sysname == "Darwin":
        # macOS ACL entries can grant access beyond the POSIX mode bits.
        libc = ctypes.CDLL(None, use_errno=True)
        get_acl = libc.acl_get_fd_np
        get_acl.argtypes = (ctypes.c_int, ctypes.c_int)
        get_acl.restype = ctypes.c_void_p
        ctypes.set_errno(0)
        acl = get_acl(fd, 0x100)  # ACL_TYPE_EXTENDED
        if acl:
            libc.acl_free.argtypes = (ctypes.c_void_p,)
            libc.acl_free(acl)
        if acl or ctypes.get_errno() != errno.ENOENT:
            raise PermissionError("Unsafe Pushcut settings ACL.")


@contextmanager
def settings(create=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(settings_parent(), flags)
    try:
        if create:
            try:
                os.mkdir("dev-flow", 0o700, dir_fd=parent)
            except FileExistsError:
                pass
        directory = os.open("dev-flow", flags, dir_fd=parent)
        try:
            check_open(directory, 0o700, directory=True)
            yield directory
        finally:
            os.close(directory)
    finally:
        os.close(parent)


@contextmanager
def secret_file(directory, filename):
    check_stat(os.stat(filename, dir_fd=directory, follow_symlinks=False), 0o600)
    fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "r", encoding="ascii") as stream:
        check_open(stream.fileno(), 0o600)
        yield stream


def read_setting(filename):
    if sys.platform == "win32":
        import windows_credentials
        secret = windows_credentials.read(filename)
    else:
        with settings() as directory, secret_file(directory, filename) as stream:
            secret = stream.read()
    return secret


def read_secret():
    secret = read_setting(FILENAME)
    if not valid_secret(secret):
        raise ValueError("Invalid Pushcut settings.")
    return secret


def store(secret, filename=FILENAME):
    if sys.platform == "win32":
        import windows_credentials
        return windows_credentials.store(filename, secret)
    with settings(create=True) as directory:
        try:
            with secret_file(directory, filename):
                pass
        except FileNotFoundError:
            pass
        temporary = f".pushcut-{uuid.uuid4().hex}"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                     dir_fd=directory)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                os.fchmod(stream.fileno(), 0o600)
                check_open(stream.fileno(), 0o600)
                stream.write(secret)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, filename, src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException:
            os.unlink(temporary, dir_fd=directory)
            raise


def disable(filename=FILENAME):
    if sys.platform == "win32":
        import windows_credentials
        return windows_credentials.disable(filename)
    try:
        with settings() as directory, secret_file(directory, filename):
            os.unlink(filename, dir_fd=directory)
    except FileNotFoundError:
        pass


def paused(channel):
    # Separate markers keep the global switch independent of each destination.
    # No global opt-in (including older installations) means no mobile delivery.
    if channel == "mobile":
        try:
            return read_setting("mobile.enabled") != "on"
        except FileNotFoundError:
            return True
    try:
        read_setting(channel + ".paused")
    except FileNotFoundError:
        return False
    return True


def muted(channel):
    return paused("mobile") or paused(channel)


def switch(channel, action, readers=None):
    if sys.platform not in ("darwin", "win32"):
        print("この OS ではスマホ通知を利用できません。")
        return 1
    try:
        if channel == "mobile":
            if action == "on":
                store("on", "mobile.enabled")
            elif action == "off":
                disable("mobile.enabled")
        elif action == "off":
            store("off", channel + ".paused")
        elif action == "on":
            disable(channel + ".paused")
        state = "OFF" if paused(channel) else "ON"
        label = {"mobile": "スマホ通知全体", "pushcut": "Pushcut", "ntfy": "ntfy"}[channel]
        print(f"{label} のスイッチは {state} です。")
        if channel != "mobile" and paused("mobile"):
            print("スマホ通知全体が OFF のため、配信は停止中です。")
        for name, read in (readers or {}).items():
            try:
                read()
                setting = "設定済み"
            except FileNotFoundError:
                setting = "未設定"
            individual = paused(name.lower())
            active = state == "ON" and not individual and setting == "設定済み"
            print(f"{name} の配信は {'ON' if active else 'OFF'}（{setting}、個別停止{'あり' if individual else 'なし'}）")
    except (OSError, ValueError, KeyError):
        print("スマホ通知の設定を確認できませんでした。")
        return 1
    return 0


def configure():
    if sys.platform == "win32" and not sys.stdin.isatty():
        return False
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        url = getpass.getpass("FlowApproval Webhook URL（非表示）: ")
    match = APPROVAL_URL.fullmatch(url)
    if not match or not valid_secret(match[1]):
        return False
    store(match[1])
    return True


def enabled():
    if sys.platform in ("darwin", "win32"):
        try:
            return not muted("pushcut") and bool(read_secret())
        except (OSError, ValueError, KeyError):
            pass
    return False


def send(kind):
    """Return a fixed result, including when curl or a local setting fails."""
    if sys.platform not in ("darwin", "win32") or kind not in NAMES:
        return "unavailable"
    try:
        if muted("pushcut"):
            return "paused"
        secret = read_secret()
    except FileNotFoundError:
        return "unset"
    except (OSError, ValueError, KeyError):
        return "unavailable"
    return post(f'url = "{HOST}/{secret}/notifications/{NAMES[kind]}"\n')


def post(config, *, body=False):
    """Only validated provider settings and fixed messages may enter curl's stdin."""
    try:
        curl, env = CURL, {}
        if sys.platform == "win32":
            from windows_runtime import system_directory
            system = system_directory()
            curl = (str(system / "curl.exe"), *("NUL" if x == "/dev/null" else x for x in CURL[1:]))
            env = {"SystemRoot": str(system.parent)}
        if body:
            curl = tuple("Content-Type: text/plain; charset=utf-8" if x == "Content-Length: 0" else x
                         for x in curl)
        result = subprocess.run(curl, input=config, encoding="utf-8",
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "failed"
    return "sent" if result.returncode == 0 and result.stdout == "200" else "failed"


def cli(args):
    messages = {
        "paused": ("Pushcut は通知停止中です。", 0),
        "enabled": ("Pushcut は有効です。", 0),
        "unset": ("Pushcut は未設定です。", 0),
        "unavailable": ("Pushcut は利用できません。", 1),
        "saved": ("Pushcut を設定しました。", 0),
        "disabled": ("Pushcut の設定を解除しました。", 0),
        "invalid": ("FlowApproval の Webhook URL を確認してください。", 1),
        "cancelled": ("非表示入力を完了できませんでした。", 1),
        "sent": ("Pushcut がテスト通知を受け付けました。", 0),
        "failed": ("Pushcut のテスト通知に失敗しました。", 1),
    }
    result = "unavailable"
    if sys.platform in ("darwin", "win32"):
        try:
            if args.pushcut == "configure":
                result = "saved" if configure() else "invalid"
            elif args.pushcut == "disable":
                disable()
                result = "disabled"
            elif args.pushcut == "test":
                result = send(args.kind)
            else:
                read_secret()
                result = "paused" if muted("pushcut") else "enabled"
        except FileNotFoundError:
            if args.pushcut == "status":
                result = "unset"
        except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            result = "cancelled"
        except (OSError, ValueError, KeyError):
            pass
    message, code = messages[result]
    if result == "saved":
        message += " 配信状態は mobile status で確認してください。"
    print(message)
    return 1 if args.pushcut == "test" and result in ("unset", "paused") else code
