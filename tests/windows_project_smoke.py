"""Windows integration check: real Codex policy, PowerShell and Git, fixture AI reports."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from approval_chat import check_chat
import test_background as fixture

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "scripts"))
import project_access


def run(*args, cwd, env, success=True):
    proc = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True,
                          encoding="utf-8", errors="replace", timeout=120)
    if (proc.returncode == 0) != success:
        raise AssertionError((args, proc.returncode, proc.stdout[-1000:], proc.stderr[-1500:]))
    return proc.stdout.strip()


def setup(base, native):
    home = base / "codex 日本語"
    home.mkdir(mode=0o700)
    subprocess.run(["icacls.exe", str(home)], check=True)
    skill = home / "skills/dev-flow"
    repo = base / "example repo"
    repo.mkdir()
    for folder in ("scripts", "roles"):
        shutil.copytree(SOURCE / folder, skill / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("SKILL.md", "models.toml"):
        shutil.copyfile(SOURCE / name, skill / name)
    tools = base / "providers"
    tools.mkdir()
    (tools / "required").write_text(json.dumps(fixture.REQUIRED))
    (tools / "evidence").write_text(fixture.TEST_EVIDENCE, encoding="utf-8")
    for name, js in (("codex", "@openai/codex/bin/codex.js"), ("claude", "@anthropic-ai/claude-code/cli.js")):
        (tools / name).write_text(fixture.ROLE_CLI, encoding="utf-8")
        (tools / (name + ".cmd")).write_text("@exit /b 99")
        file = tools / "node_modules" / js
        file.parent.mkdir(parents=True)
        file.write_text(f"""
const args = process.argv.slice(2);
if (['login','auth'].includes(args[0])) process.exit(0);
const program = args[0] === 'execpolicy'
  ? [{json.dumps(str(native))}]
  : [{json.dumps(sys.executable)}, '-X', 'utf8', {json.dumps(str(tools / name))}];
const child = require('child_process').spawnSync(program[0], [...program.slice(1), ...args], {{stdio:'inherit'}});
process.exit(child.status ?? 1);
""")
    env = dict(os.environ, CODEX_HOME=str(home), PATH=str(tools) + os.pathsep + os.environ["PATH"],
               DEV_FLOW_SPEAK="0", PYTHONUTF8="1", GH_CONFIG_DIR=str(base / "no-auth"))
    for key in ("GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        env.pop(key, None)
    def call(*args, **kwargs):
        return run(*args, cwd=repo, env=env, **kwargs)
    call("git", "init", "-q", "-b", "main")
    (repo / "依頼 file.md").write_text("テスト実行", encoding="utf-8")
    call("git", "add", ".")
    call("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
    installer = [sys.executable, "-B", skill / "scripts/install_global.py"]
    print(call(*installer, "--check", "--approve-project", "."))
    command = call(*installer, "--show-project", ".")
    print("PowerShell command", command)
    folder, rule = project_access.locations(home.resolve(), repo.resolve())
    prefix = json.loads((folder / "grant.json").read_text())["prefix"]
    for arguments, expected in ((prefix + ["fix/example", "依頼 file.md"], "allow"),
                                (prefix[:1] + ["-c", "pass"], None),
                                (prefix[:-1] + ["publish"], None)):
        result = json.loads(call(native, "execpolicy", "check", "--rules", rule, "--", *arguments))
        assert result.get("decision") == expected, result
    for args in (["publish", "--approve", "x"], ["fix/out", "../outside.md"],
                 ["fix/a", "--builder-write-dir", "C:\\"], ["fix/a", "file.md:secret.md"]):
        call(*prefix, *args, success=False)
    assert not (repo / ".git/dev-flow").exists()
    return repo, env, command, prefix, installer, rule


def main():
    native = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="approval test ") as scratch:
        repo, env, command, prefix, installer, rule = setup(Path(scratch).resolve(), native)
        def call(*args, **kwargs):
            return run(*args, cwd=repo, env=env, **kwargs)
        for shell in ("powershell.exe", "pwsh.exe"):
            print("Checking", shell)
            args = [shell, "-NoProfile", "-NonInteractive", "-Command"]
            call(*args, command + " fix/bad --builder-write-dir C:\\; exit $LASTEXITCODE", success=False)
        baseline = call("git", "rev-parse", "HEAD")
        for branch, request in (("fix/example", "'依頼 file.md'"), ("feature/example", "--text '表示を変更してください'")):
            check_chat(native, repo, env, f"{command} {branch} {request}",
                       "デブフローを使って表示を変更し、コミット準備まで進めてください。")
            states = [json.loads(f.read_text(encoding="utf-8")) for f in (repo / ".git/dev-flow").glob("*/state.json")]
            state, = [s for s in states if s["branch"] == branch]
            print(state["phase"], [m["role"] for m in state["role_models"]])
            assert state["phase"] == "awaiting-commit"
            assert not call("git", "diff", "--cached", "--name-only")
            assert call("git", "rev-parse", "HEAD") == baseline
            (repo / "edit").unlink()
            call("git", "switch", "main")
        print(call(*installer, "--revoke-project", "."))
        assert not rule.exists()
        call(*prefix, "fix/no", "--text", "no", success=False)


if __name__ == "__main__":
    main()
