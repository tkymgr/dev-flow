"""Inspect a project without executing its tools, tests or setup scripts."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

from operations import executable, git, provider_command, require
from role_runner import ROLES, model_for


CONFIG = Path("docs/prompts/preflight.toml")
MANIFESTS = {
    "pyproject.toml": None, "requirements.txt": None,
    "package.json": "node", "pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn",
    "package-lock.json": "npm", "bun.lock": "bun", "uv.lock": "uv",
    "poetry.lock": "poetry", "go.mod": "go", "Cargo.toml": "cargo",
    "Gemfile": "bundle", "composer.json": "composer", "pom.xml": "java",
    "build.gradle": "java", "build.gradle.kts": "java", "Package.swift": "swift",
    "pubspec.yaml": "dart", "Dockerfile": "docker", "compose.yaml": "docker",
    "docker-compose.yml": "docker",
}


def project_config():
    if not CONFIG.is_file():
        return {}
    with CONFIG.open("rb") as stream:
        data = tomllib.load(stream)
    fields = {"tools", "env", "files", "write_dirs"}
    require(data.keys() <= fields | {"network"}, f"{CONFIG}: unknown setting")
    require(isinstance(data.get("network", False), bool), f"{CONFIG}: network must be boolean")
    for field in fields:
        entries = data.get(field, [])
        require(isinstance(entries, list) and all(isinstance(item, str) and item.strip()
                and item.isprintable() for item in entries), f"{CONFIG}: invalid {field} list")
    for name in data.get("env", []):
        require(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name), f"{CONFIG}: invalid env name")
    for name in data.get("tools", []):
        require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", name), f"{CONFIG}: invalid tool name")
    return data


def providers_for(settings, retries):
    # The difficulty is unknown before planning. Include each reachable escalation tier.
    providers, builders = set(), set()
    for role in ROLES[:-1]:
        limit = min(retries, len(settings["difficulty"]["escalation"])) if role == "builder" else 0
        for level in [None, *settings["difficulty"]["levels"]]:
            for retry in range(limit + 1):
                name = model_for(settings, role, level, retry)["provider"]
                providers.add(name)
                if role == "builder":
                    builders.add(name)
    return sorted(providers), sorted(builders)


def auth_status(cmd):
    # Do not let a repository executable or project settings handle sign-in checks.
    with tempfile.TemporaryDirectory() as cwd:
        binary = shutil.which(cmd[0])
        paths = [binary, *cmd[1:-2]]
        if not binary or any(Path(path).resolve().is_relative_to(Path.cwd()) for path in paths):
            return "unverified"
        cmd[0] = str(Path(binary).absolute())
        try:
            result = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return "unverified"
        return "ok" if not result.returncode else "unverified"


def mac_sandbox_probe():
    """An outer Seatbelt policy may prevent even read-only child commands."""
    binary = shutil.which("codex")
    if not binary or Path(binary).resolve().is_relative_to(Path.cwd()):
        return "unverified"
    with tempfile.TemporaryDirectory() as cwd:
        try:
            result = subprocess.run(
                [str(Path(binary).absolute()), "sandbox", "-c", 'sandbox_mode="read-only"', "--", "/usr/bin/true"],
                cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return "unverified"
    if result.returncode == 0:
        return "ok"
    return "denied" if b"sandbox_apply" in result.stderr else "unverified"


INDEX_WAIT = 3.0
LOCK_MESSAGE = ("index.lock: 3 秒待っても Git のロックが解消しません。"
                "他の Git 操作が完了したか確認してください。ロックは削除していません。")


def wait_for_index(lock, deadline):
    while os.path.lexists(lock):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.1, remaining))
    return True


def check_git(args, errors):
    git_dir = Path(git("rev-parse", "--absolute-git-dir"))
    lock = git_dir / "index.lock"
    deadline = time.monotonic() + INDEX_WAIT
    while True:
        unlocked = wait_for_index(lock, deadline)
        dirty = git("--no-optional-locks", "status", "--porcelain", "--ignore-submodules=none")
        if not unlocked or (os.path.lexists(lock) and time.monotonic() >= deadline):
            errors.append(LOCK_MESSAGE)
            break
        if not os.path.lexists(lock):
            break
    if dirty:
        errors.append("Start from a clean checkout or a fresh worktree. 既存変更を保持してください。")
    if any((git_dir / item).exists() for item in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD",
                                                 "rebase-merge", "rebase-apply", "sequencer")):
        errors.append("進行中の Git 操作を確認して完了してから再試行してください。")
    try:
        git("rev-parse", "--verify", "HEAD")
    except RuntimeError:
        errors.append("HEAD がありません。最初のコミットを確認してください。")
    for branch in (args.branch, args.base):
        if branch:
            try:
                git("check-ref-format", "--branch", branch)
            except RuntimeError:
                errors.append("無効な branch 名です。")
                return git_dir
    if args.branch and (args.branch == args.base or git("branch", "--list", args.branch)):
        errors.append("既存またはベースと同名の branch です。新しいブランチ名を指定してください。")
    if not args.base and not git("branch", "--show-current"):
        errors.append("detached HEAD: start に --base を指定してください。")

    return git_dir


def check_paths(config, args, directory, git_dir, errors):
    root = Path.cwd()

    def writable(path):
        if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
            errors.append(f"ディレクトリの存在と書き込み権限を確認してください: {path}")

    grants = [Path(item).expanduser().resolve() for item in args.builder_write_dir]
    protected = (git_dir, directory.parent, root / ".git", root / ".agents", root / ".codex")
    for path in dict.fromkeys([root, git_dir, directory.parent, *grants]):
        writable(path)
    if directory.exists():
        writable(directory)
    for path in grants:
        if any(path.is_relative_to(base) for base in protected):
            errors.append(f"Builder の保護領域を作業先にできません: {path}")
    for entry in config.get("write_dirs", []):
        path = Path(entry).expanduser().resolve()
        writable(path)
        if any(path.is_relative_to(base) for base in protected):
            errors.append(f"Builder の保護領域を作業先にできません: {path}")
        elif not any(path.is_relative_to(parent) for parent in [root, *grants]):
            errors.append(f"作業領域外の書き込み先です。必要性を確認後 --builder-write-dir で指定: {path}")

    # Never create files in paths supplied only by repository configuration.
    probes = []
    if args.probe_write and not errors:
        for path in dict.fromkeys([root, *grants]):
            try:
                with tempfile.NamedTemporaryFile(dir=path, prefix=".dev-flow-check-") as check:
                    check.write(b"test")
                    check.flush()
                probes.append(str(path))
            except OSError as error:
                errors.append(f"一時ファイルの作成・書き込み・削除に失敗しました: {path}: {error}")
    return probes


def check_project(config, errors, warnings):
    root = Path.cwd()
    for key in config.get("env", []):
        if not os.environ.get(key):
            errors.append(f"環境変数 {key} を実行環境に設定してください。")
    for entry in config.get("files", []):
        path = Path(entry)
        require(not path.is_absolute() and path.resolve().is_relative_to(root),
                f"{CONFIG}: files must be inside the worktree")
        if not path.is_file() or not os.access(path, os.R_OK):
            errors.append(f"必須ファイルを準備してください: {entry}")
    if config.get("network"):
        warnings.append("ネットワークが必要です。接続許可やオフライン用の依存関係を確認してください。")

    detected = {name: tool for name, tool in MANIFESTS.items() if Path(name).is_file()}
    if "pyproject.toml" in detected or "requirements.txt" in detected:
        if not (os.getenv("VIRTUAL_ENV") or Path(".venv").is_dir()):
            warnings.append("Python の依存関係と使用する仮想環境を確認してください。")
    if "package.json" in detected and not (Path("node_modules").is_dir() or Path(".pnp.cjs").is_file()):
        warnings.append("Node.js の依存関係が未確認です。必要なら事前にインストールしてください。")
    required = set(config.get("tools", []))
    for tool in sorted(set(filter(None, detected.values())) | required):
        if not shutil.which(tool):
            (errors if tool in required else warnings).append(f"{tool} を導入するか PATH を確認してください。")

    return sorted(detected)


def diagnose(settings, args, directory):
    config = project_config()
    errors, warnings = [], []
    providers, builders = providers_for(settings, args.max_retries)
    if os.name == "nt" and "claude" in builders:
        errors.append("Windows では Builder に Codex を指定してください。")
    manifests = check_project(config, errors, warnings)
    auth = {}
    for name in [*providers, "gh"]:
        issues = errors if args.require_ai and name != "gh" else warnings
        try:
            action = "login" if name == "codex" else "auth"
            cmd = [executable(name), action, "status"] if name == "gh" else provider_command([name, action, "status"])
            available = bool(shutil.which(cmd[0]))
        except RuntimeError:
            available = False
        if not available:
            auth[name] = "missing"
            issues.append(f"{name} CLI がありません。PATH またはモデル設定を確認してください。")
        elif args.check_auth:
            auth[name] = auth_status(cmd)
            if auth[name] != "ok":
                issues.append(f"{name} の認証を確認できません。ログイン状態を確認してください。")
        else:
            auth[name] = "not_checked"
    sandbox = "not_checked"
    if sys.platform == "darwin" and args.probe_write and "codex" in providers:
        sandbox = mac_sandbox_probe()
        if sandbox == "denied":
            errors.append("macOS が子 Codex のサンドボックス起動を拒否しました。"
                          "実行内容を確認し、start --run の一回分だけ親の実行許可を取得してください。")
        elif sandbox != "ok":
            warnings.append("子 Codex のサンドボックスを事前確認できませんでした。")
    git_dir = check_git(args, errors)
    probes = check_paths(config, args, directory, git_dir, errors)
    # Describe scope for the host's permission dialog. Never grant paths from project data.
    locations = [Path.cwd(), git_dir, directory.parent,
                 *(Path(d).expanduser().resolve() for d in args.builder_write_dir)]
    permissions = dict(
        host_write=list(dict.fromkeys(map(str, locations))),
        builder_write=[str(Path.cwd()), *map(str, locations[3:])],
        requested_write=config.get("write_dirs", []),
        auth_and_api=providers, project_network=config.get("network", False),
        child_sandbox=sandbox,
        stop_before="commit",
    )
    return dict(ready=not errors, errors=errors, warnings=warnings, providers=providers,
                permissions=permissions,
                builders=builders, auth=auth, manifests=manifests, write_probes=probes,
                config=str(CONFIG) if config else None)
