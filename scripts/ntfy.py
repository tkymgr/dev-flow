"""Opt-in ntfy.sh delivery for Android and iOS. Never send run data."""

import getpass
import re
import sys
import warnings

import pushcut

FILENAME = "ntfy.secret"
MESSAGES = {"approval": "承認を待っています。", "stopped": "判断が必要です。", "completed": "全工程が完了しました。"}


def parse(value):
    topic, sep, token = value.partition(":")
    if (not sep or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic)
            or (not token and len(topic) < 22)
            or (token and not re.fullmatch(r"tk_[A-Za-z0-9_-]{1,200}", token))):
        raise ValueError("Invalid ntfy settings.")
    return topic, token


def read():
    return parse(pushcut.read_setting(FILENAME))


def enabled():
    if sys.platform in ("darwin", "win32"):
        try:
            return not pushcut.muted("ntfy") and bool(read())
        except (OSError, ValueError, KeyError):
            pass
    return False


def send(kind):
    if kind not in MESSAGES or sys.platform not in ("darwin", "win32"):
        return "unavailable"
    try:
        if pushcut.muted("ntfy"):
            return "paused"
        topic, token = read()
    except FileNotFoundError:
        return "unset"
    except (OSError, ValueError, KeyError):
        return "unavailable"
    config = f'url = "https://ntfy.sh/{topic}"\n'
    if token:
        config += f'header = "Authorization: Bearer {token}"\n'
    return pushcut.post(config + f'data = "dev-flow: {MESSAGES[kind]}"\n', body=True)


def cli(args):
    if sys.platform not in ("darwin", "win32"):
        print("ntfy はこの OS では利用できません。")
        return 1
    try:
        if args.ntfy == "configure":
            if sys.platform == "win32" and not sys.stdin.isatty():
                raise EOFError
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                topic = getpass.getpass("ntfy.sh トピック名（非表示）: ")
                token = getpass.getpass("アクセストークン（非表示、未使用なら空欄）: ")
            value = f"{topic}:{token}"
            if parse(value) != (topic, token):
                raise ValueError
            pushcut.store(value, FILENAME)
            print("ntfy を設定しました。配信状態は mobile status で確認してください。")
        elif args.ntfy == "disable":
            pushcut.disable(FILENAME)
            print("ntfy の設定を解除しました。")
        elif args.ntfy == "test":
            result = send(args.kind)
            if result == "paused":
                print("ntfy は通知停止中です。")
                return 1
            if result != "sent":
                print("ntfy のテスト通知に失敗しました。設定と接続を確認してください。")
                return 1
            print("ntfy がテスト通知を受け付けました。")
        else:
            read()
            print("ntfy は通知停止中です。" if pushcut.muted("ntfy") else "ntfy は有効です。")
    except FileNotFoundError:
        print("ntfy は未設定です。")
        return int(args.ntfy != "status")
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning, OSError, ValueError, KeyError):
        print("ntfy の設定を確認してください。トークンなしの場合は 22 文字以上のランダムなトピック名が必要です。")
        return 1
    return 0
