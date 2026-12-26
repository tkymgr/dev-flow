"""Install a linked checkout, or verify a copied or linked global dev-flow skill."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def verify(skill: Path) -> None:
    manifest = (skill / "SKILL.md").read_text(encoding="utf-8")
    parts = manifest.split("---", 2)
    if len(parts) != 3 or parts[0] or "name: dev-flow" not in parts[1].splitlines():
        raise ValueError("Expected name: dev-flow in SKILL.md")
    for role in ("intake", "planner", "builder", "reviewer", "commit-prep",
                 "committer", "artifact-reviewer", "merger", "releaser"):
        if not (skill / "roles" / role / "SKILL.md").is_file():
            raise ValueError(f"Missing instructions for {role}")
    if not (skill / "roles/common.md").is_file():
        raise ValueError("Missing roles/common.md")

    # Do not inherit the caller's repository, hooks, signing or index.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_TERMINAL_PROMPT="0", PYTHONUTF8="1")
    with tempfile.TemporaryDirectory(prefix="dev-flow check ") as folder:
        def run(*args):
            result = subprocess.run(args, cwd=folder, env=env, capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=30)
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or f"{args[0]} failed")
            return result.stdout

        run("git", "init", "--template=", "-b", "main")
        run("git", "-c", "user.name=dev-flow", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-m", "Installation check")
        flow = (sys.executable, "-B", skill / "scripts/flow.py")
        run(*flow, "models")
        started = json.loads(run(*flow, "start", "--text", "Installation check",
                                 "--branch", "chore/check"))
        state = json.loads(run(*flow, "status", started["id"]))
        if (state["id"] != started["id"] or state["phase"] != "intake"
                or Path(state["worktree"]) != Path(folder).resolve()):
            raise RuntimeError("Unexpected run state in the temporary repository")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="Verify this installation without creating a link")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--approve-project", type=Path, help="After informed consent, register one trusted checkout.")
    group.add_argument("--show-project", type=Path, help="Show the installed command for a checkout.")
    group.add_argument("--revoke-project", type=Path, help="Remove the approval for a checkout.")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 or newer is required")
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    if args.show_project or args.revoke_project:
        import project_access
        action = project_access.describe if args.show_project else project_access.revoke
        print(action(home.resolve(), (args.show_project or args.revoke_project).expanduser().resolve()))
        return
    if not shutil.which("git"):
        raise SystemExit("Git is required on PATH")
    print(f"Python {sys.version.split()[0]}, Git: {shutil.which('git')}")
    for tool in ("codex", "claude", "gh"):
        print(f"{tool}: {shutil.which(tool) or 'missing from PATH'}")

    source = Path(__file__).resolve().parents[1]
    target = home.absolute() / "skills" / "dev-flow"
    created = False
    if not args.check:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.symlink_to(source, target_is_directory=True)
            created = True
        except FileExistsError:
            pass
    if not target.is_dir() or not target.samefile(source):
        raise SystemExit(f"Expected this skill at {target}. No existing files were changed.")
    try:
        verify(target)
    except BaseException:
        if created and target.is_symlink() and target.readlink() == source:
            target.unlink()
        raise
    if args.approve_project:
        import project_access
        prefix = project_access.approve(home.resolve(), args.approve_project.expanduser().resolve(), source)
        print("Restart Codex to load the project rule. Command:", prefix)
    print(f"PASS: {target} -> {source} (models, start, status)")
    print("Provider sign-in and live AI/GitHub operations were not tested.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
