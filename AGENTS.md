# Installing dev-flow for a Codex user

Follow these steps only when the user asks to install this repository as a global skill.
Do not start a development run in the user's project. Reply in the user's language.

1. Locate Python 3.11+ (`python3`, `python` or Windows `py -3`) and run
   `git --version`. If either is missing, report the prerequisite and how to install it.
   Do not change system settings or install unrelated tools.
2. Resolve the user skill directory as `$CODEX_HOME/skills/dev-flow`, defaulting to
   `~/.codex/skills/dev-flow`. The repository root is the skill. Never install
   individual roles. If the destination exists, including a dangling link, preserve it.
   Verify a trusted existing dev-flow installation in place. If it is unrelated,
   broken, or lacks the checker, report the conflict and ask before replacing it.
3. For a fresh install use Codex's **skill-installer** helper with
   `--repo tkymgr/dev-flow --path . --name dev-flow`. If it has already copied
   this skill, continue directly to verification. If the helper is unavailable,
   clone `https://github.com/tkymgr/dev-flow.git` into the absent destination
   with `git clone`. Do not link a temporary checkout. For an explicitly requested
   link to a permanent checkout, run `python3 scripts/install_global.py` there.
4. Run the installed checker with the selected interpreter. In a POSIX shell:

   ```sh
   python3 -B "${CODEX_HOME:-$HOME/.codex}/skills/dev-flow/scripts/install_global.py" --check
   ```

   In PowerShell:

   ```powershell
   $HomeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
   py -3 -B (Join-Path $HomeDir 'skills/dev-flow/scripts/install_global.py') --check
   ```

   Require exit code 0 and PASS. The checker uses a disposable Git repository.
   It does not call AI services. If it fails, diagnose and retry when possible.
   Report a partial installation if files were copied but verification failed.
5. Check the available CLIs with `codex login status`, `claude auth status`,
   and `gh auth status` when permitted. Inspect exit codes only. Discard both
   output streams, never print credentials, and do not start interactive sign-in.
   Report unavailable or unverified services separately. Defaults require both
   AI CLIs. With only Codex, suggest `--models` with the installed
   `templates/models-codex.toml` for new runs. GitHub operations require gh.
6. Report the installed path, offline test result and any remaining prerequisites.
   Suggest trying `$dev-flow` on the next turn or in a new chat. Do not claim a
   live role, billing, model access or GitHub publication was tested.
