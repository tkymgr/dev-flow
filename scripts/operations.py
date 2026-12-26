"""Shared Git commands and atomic run-state persistence."""

import json
import os
from pathlib import Path
import subprocess
import time


def windows_paths():
    # CreateProcess otherwise searches the current checkout before PATH.
    return [Path(p) for p in os.get_exec_path() if os.path.isabs(p)]


def executable(name):
    if os.name != "nt":
        return name
    for directory in windows_paths():
        candidate = directory / (name + ".exe")
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError(f"{name}.exe が PATH にありません。")


def command(*args, env=None):
    data = None
    if os.name == "nt":
        # Avoid the Windows command line length limit for generated Markdown.
        if args[:3] in (("gh", "issue", "create"), ("gh", "pr", "create")) and "--body" in args:
            i = args.index("--body", args.index("--title") + 2)
            data = args[i + 1]
            args = (*args[:i], "--body-file", "-", *args[i + 2:])
        args = (executable(args[0]), *args[1:])
    result = subprocess.run(args, input=data, env=env, text=True, encoding="utf-8",
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip()
                           or f"{args[0]} exited with status {result.returncode}")
    return result.stdout.strip()


def git(*args, env=None):
    return command("git", *args, env=env)


def save(folder, run):
    temporary = folder / "state.tmp"
    temporary.write_text(json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Windows readers can briefly deny replacement while status is reading.
    for attempt in range(11):
        try:
            temporary.replace(folder / "state.json")
            return
        except PermissionError:
            if os.name != "nt" or attempt == 10:
                raise
            time.sleep(0.02)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def provider_command(args, *, search=None):
    """Resolve native binaries or standard npm entry points without cmd.exe."""
    if os.name != "nt":
        return args
    name, *rest = args
    entries = {"codex": "@openai/codex/bin/codex.js", "claude": "@anthropic-ai/claude-code/cli.js"}
    require(name in entries, f"Unsupported provider: {name}")
    paths = windows_paths() if search is None else [Path(item) for item in search]
    for directory in paths:
        exe = directory / (name + ".exe")
        if exe.is_file():
            return [str(exe), *rest]
        entry = directory / "node_modules" / entries[name]
        if (directory / (name + ".cmd")).is_file() and entry.is_file():
            node = next((d / "node.exe" for d in [directory, *paths] if (d / "node.exe").is_file()), None)
            if node:
                return [str(node), str(entry), *rest]
    raise RuntimeError(f"{name} の実行ファイルまたは npm 版と Node.js を PATH で確認してください。")
