"""Opt-in, repository-bound Codex rule for a pinned dev-flow launcher."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def linked(path):
    if os.name == "nt" and os.path.lexists(path):
        return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return path.is_symlink()


def identity(root):
    git = root / ".git"
    require(git.is_dir() and not linked(git), "Use a trusted Git checkout root with its own .git directory.")
    info = git.stat()
    require(info.st_ino and not (os.name == "nt" and str(root).startswith("\\\\")),
            "Use a local checkout with stable filesystem identifiers.")
    return [str(root), info.st_dev, info.st_ino]


def locations(home, root):
    key = hashlib.sha256(os.fsencode(root)).hexdigest()[:24]
    return home / "dev-flow-access" / key, home / "rules" / f"dev-flow-{key}.rules"


def rule_text(prefix):
    return ('# Managed by dev-flow. Revoke with install_global.py --revoke-project.\n'
            f'prefix_rule(pattern={json.dumps(prefix, ensure_ascii=False)}, decision="allow", '
            'justification="Approved project: dev-flow through Commit Prep only")\n')


def read_grant(home, root):
    folder, rule = locations(home, root)
    require(not linked(folder) and not linked(rule) and not linked(folder / "grant.json"), "Unexpected link in dev-flow access settings.")
    settings = json.loads((folder / "grant.json").read_text(encoding="utf-8"))
    require(settings["project"][0] == str(root) and rule.read_text(encoding="utf-8") == rule_text(settings["prefix"]),
            "Modified dev-flow access settings. Inspect them before proceeding.")
    return settings


def describe(home, root):
    folder, rule = locations(home, root)
    if not rule.exists() and not folder.exists():
        return "No dev-flow approval for this project."
    settings = read_grant(home, root)
    require(settings["project"] == identity(root), "Checkout changed. Review the project again.")
    if os.name == "nt":
        from windows_approval import command_line
        return command_line(settings["prefix"])
    return shlex.join(settings["prefix"])


def revoke(home, root):
    folder, rule = locations(home, root)
    read_grant(home, root)
    # Invalidate cached rules before removing the on-disk rule. Keep the old snapshot.
    (folder / "grant.json").unlink()
    rule.unlink()
    folder.rename(folder.with_name(folder.name + ".revoked-" + os.urandom(6).hex()))
    return "Revoked. Restart Codex to reload its rules."


def approve(home, root, source):
    require(os.name in ("posix", "nt"), "Unsupported operating system.")
    project = identity(root)
    require(not home.is_relative_to(root), "CODEX_HOME must be outside the approved worktree.")
    folder, rule = locations(home, root)
    for directory in (home, folder.parent, rule.parent):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not linked(directory), f"Unexpected link: {directory}")
        if os.name == "nt":
            from windows_approval import verify_directory
            verify_directory(directory)
        else:
            require(directory.stat().st_uid == os.getuid() and not directory.stat().st_mode & 0o022,
                    f"Unsafe settings directory: {directory}")
    if folder.exists() or rule.exists():
        return describe(home, root)
    for path in (folder, rule):
        require(not linked(path), f"Unexpected symlink: {path}")
    search = [p for p in os.get_exec_path() if os.path.isabs(p) and not Path(p).resolve().is_relative_to(root)]
    path = os.pathsep.join(search)
    if os.name == "nt":
        from operations import provider_command
        codex = provider_command(["codex"], search=search)
    else:
        codex = [shutil.which("codex", path=path)]
        require(codex[0], "Codex CLI is required for project approval.")
    python = str(Path(sys.executable).resolve())
    require(not Path(python).is_relative_to(root), "Use Python outside the project.")
    prefix = [python, "-I", "-S", "-B"]
    if os.name == "nt":
        from windows_approval import python_path
        prefix[0] = python_path(Path(python))
        prefix.extend(["-X", "utf8"])
    prefix.extend([str(folder / "scripts/project_access.py"), "prepare"])
    settings = dict(project=project, prefix=prefix, path=path)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        staging = Path(temp) / "snapshot"
        staging.mkdir(mode=0o700)
        for pattern in ("scripts/*.py", "roles/*/SKILL.md", "roles/common.md", "models.toml"):
            for item in source.glob(pattern):
                require(item.is_file() and item.resolve() == item, f"Unexpected skill resource: {item}")
                dest = staging / item.relative_to(source)
                dest.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(item, dest)
        (staging / "grant.json").write_text(json.dumps(settings), encoding="utf-8")
        candidate = Path(temp) / "candidate.rules"
        candidate.write_text(rule_text(prefix), encoding="utf-8")
        result = subprocess.run([*codex, "execpolicy", "check", "--rules", candidate, "--", *prefix,
                                 "fix/example", "request.md"], check=True, capture_output=True, timeout=20)
        require(json.loads(result.stdout).get("decision") == "allow", "Codex rejected the command rule.")
        staging.rename(folder)
        try:
            os.link(candidate, rule)
        except OSError:
            folder.rename(staging)
            raise
    return describe(home, root)


def prepare(argv):
    # Prefix rules allow trailing arguments. Never forward arbitrary options to flow.py.
    scripts = Path(__file__).resolve().parent
    grant = json.loads((scripts.parent / "grant.json").read_text(encoding="utf-8"))
    root = Path.cwd()
    require(identity(root) == grant["project"], "This checkout has not been approved.")
    require(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode, "Use the installed command.")
    require(len(argv) in (3, 4) and argv[0] == "prepare", "Expected prepare BRANCH REQUEST.md or prepare BRANCH --text TEXT.")
    branch = argv[1]
    require(re.fullmatch(r"(feature|fix|chore)/[a-z0-9][a-z0-9-]{0,100}", branch), "Invalid branch.")
    if len(argv) == 3:
        file = Path(argv[2])
        require(not file.anchor and file.suffix == ".md" and not argv[2].startswith("-")
                and (os.name != "nt" or (":" not in argv[2] and not file.is_reserved()))
                and ".." not in file.parts and ".git" not in (part.lower() for part in file.parts) and file.is_file()
                and file.resolve() == root / file, "Expected a project-local Markdown request.")
        text = file.read_text(encoding="utf-8")
    else:
        require(argv[2] == "--text", "Unsupported argument.")
        text = argv[3]
    require(text.strip() and len(text) <= 65536, "Empty or oversized request.")
    # Never import from the caller's checkout or inherit Git directory overrides.
    for key in list(os.environ):
        if key.startswith(("GIT_", "PYTHON", "DEV_FLOW_")):
            del os.environ[key]
    os.environ.update(PATH=grant["path"], CODEX_HOME=str(scripts.parents[2]), GIT_TERMINAL_PROMPT="0")
    sys.path.insert(0, str(scripts))
    import flow
    # Inline requests normally discover images under docs/request. Do not attach other files.
    sys.argv = ["flow.py", "start", "--text=" + text, "--branch", branch, "--run"]
    return flow.main(approved=True)


if __name__ == "__main__":
    try:
        sys.exit(prepare(sys.argv[1:]))
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None
