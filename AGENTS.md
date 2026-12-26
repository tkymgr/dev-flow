# Installing dev-flow for a Codex user

Follow these steps only when the user asks to install this repository as a global skill.
Do not start a development run in the user's project. Reply in the user's language.

1. Check the OS, Python 3.11+, Git, gh, Codex CLI and Claude Code. On macOS
   and Linux include existing Homebrew bin directories and `~/.local/bin` in
   the session PATH. An explicit Codex-only request omits Claude. A request
   for verification only must never install packages.
2. The destination is `$CODEX_HOME/skills/dev-flow` (default
   `~/.codex/skills/dev-flow`). Preserve existing files and dangling links.
   Check that any existing installation is trusted before executing its code.
   Stop on conflicts. Never install roles separately or link a temporary folder.
3. If prerequisites are missing, **complete setup even when Python and Git are
   both absent**. Explain which packages will be installed. Use the following
   standalone entry point from this repository. For a fresh install, download
   to a temporary file over HTTPS, inspect it and run it. Do not pipe downloads
   into a shell. Use the local script if already available in a trusted checkout.

   macOS or Linux (use wget if curl is unavailable):

   ```sh
   (
     set -e
     file=$(mktemp)
     trap 'rm -f "$file"' EXIT
     url=https://raw.githubusercontent.com/tkymgr/dev-flow/main/scripts/bootstrap.sh
     if command -v curl >/dev/null; then curl -fsSL "$url" -o "$file"
     else wget -O "$file" "$url"; fi
     sh "$file"
   )
   ```

   Windows PowerShell:

   ```powershell
   $file = Join-Path ([IO.Path]::GetTempPath()) ("dev-flow-" + [guid]::NewGuid() + ".ps1")
   try {
       Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/tkymgr/dev-flow/main/scripts/bootstrap.ps1' -OutFile $file -ErrorAction Stop
       & $file
   } finally { Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue }
   ```

   For Codex-only use `--codex-only` or `-CodexOnly`. The bootstrap installs
   missing tools, calls the Codex skill-installer helper when available (otherwise
   Git), then runs the offline check. Require PASS. Still handle the optional
   project approval in step 4 if the user requested it. If approval, administrator access,
   developer tools, license acceptance or sign-in are required, tell the user
   what is blocked. Retry after approval. Never change execution policies,
   disable sandboxing, request passwords in chat or enable broad unattended AI access.

   On Windows, pass `-ApproveProject` with the trusted absolute project root to
   bootstrap.ps1 only after the user accepts the scope in step 4.
   After bootstrapping, refresh the session PATH (including the user npm prefix)
   before checking authentication. If all prerequisites are present, use the **skill-installer** helper with
   `--repo tkymgr/dev-flow --path . --name dev-flow` for a fresh install.
   If unavailable, clone `https://github.com/tkymgr/dev-flow.git` into the
   absent destination. For an existing trusted installation go to step 4.
4. For a trusted Windows, macOS or Linux checkout, offer optional per-project approval
   during installation. Before enabling, identify the exact repository root
   and explain that the dedicated command runs outside the parent sandbox,
   can create branches, send code to AI providers and run tests through Commit
   Prep. This is persistent for that checkout and can also be invoked by future
   chats. Never enable it without explicit consent to this scope. If accepted,
   append `--approve-project "/absolute/project/root"` to the installed checker
   below once. This uses the official Codex rules feature. Restart Codex after
   installing the rule. No full access or Claude bypass is needed. Do not
   register the skill checkout itself unless it is the user's selected project.
   If declined or unsupported, keep the normal per-run approval flow.

   Run the installed checker with the selected interpreter. In a POSIX shell:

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
