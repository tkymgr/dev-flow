# dev-flow

**English** | [日本語](README.ja.md)

dev-flow is a Python CLI that guides a change through a Git repository, from the initial request to release. Choose Codex CLI or Claude Code for each role, including planning, implementation, testing, and review.

**An automated run stops before it commits.** Review the diff and test results, then give separate approvals to commit, push and open a pull request (PR), merge, and release. After the PR opens, a separate AI session reviews the published changes.

- [Workflow diagram and nine roles](docs/dev-flow-overview.md)
- [Install dev-flow](#install-dev-flow) · [Start your first run](#start-your-first-run) · [Run on Windows](#run-on-windows)
- [Choose models and review approvals](#models-and-approvals) · [Set up phone notifications](#phone-notifications)
- [Agent instructions and approval rules (Japanese)](SKILL.md) · [Verification examples](docs/verification-evidence.md)

These language links switch the documentation. Role instructions, validation labels, and some CLI messages remain in Japanese.

## Ask Codex to install dev-flow

Send this request to Codex.

> Install https://github.com/tkymgr/dev-flow as a global skill.

**For Codex installing this repository** — Follow [AGENTS.md](AGENTS.md). If Python or Git is missing, start with the [macOS/Linux](scripts/bootstrap.sh) or [Windows](scripts/bootstrap.ps1) bootstrap. Report the installed `scripts/install_global.py --check` result even when the skill was already copied.

Setup installs missing Python 3.11+, Git, GitHub CLI, Codex CLI and Claude Code. It uses Node.js and npm for missing AI CLIs. Add “Codex only” to skip Claude Code. Supported package sources are Homebrew on macOS (setup runs the official installer if missing), apt on Debian/Ubuntu, dnf on Fedora and WinGet on Windows. Use an OS providing compatible packages, network access and curl, wget or PowerShell.

Start with normal permissions. Approve requested network or write access, administrator prompts, Apple developer tools, license terms or sign-ins as appropriate, then retry. Keep your usual Codex and Claude permission settings.

The check loads model settings, starts a run and reads its status in a temporary Git repository. It sends no development task to an AI and makes no GitHub changes. Try `$dev-flow` on your next turn.

### Approve one trusted checkout at installation

On Windows, macOS and Linux, open a trusted Git project in local Codex and send the following request.

> Install https://github.com/tkymgr/dev-flow as a global skill and offer one-time approval through Commit Prep for this checkout only.

Review the exact root and AI providers before opting in. A [Codex command rule](https://developers.openai.com/codex/rules/) lets future chats invoke the dedicated launcher outside the parent sandbox. This includes branch creation, sending requests, code and diffs to AI providers, editing and testing. Trust the checkout and its Git configuration first. Child role permissions remain in place. The launcher cannot commit, publish, merge or release.

For an existing global installation, run these commands at the project root. To create the global link and register together, use `python3 scripts/install_global.py --approve-project /absolute/project/path` from dev-flow.

```sh
INSTALL="${CODEX_HOME:-$HOME/.codex}/skills/dev-flow/scripts/install_global.py"
python3 -B "$INSTALL" --check --approve-project "$PWD"
python3 -B "$INSTALL" --show-project "$PWD"
```

On Windows, use PowerShell from the project root. The commented command revokes the registration.

```powershell
$CodexDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$Installer = Join-Path $CodexDir 'skills/dev-flow/scripts/install_global.py'
py -3 -B $Installer --check --approve-project .
py -3 -B $Installer --show-project .
# py -3 -B $Installer --revoke-project .
```

Use local NTFS, private Codex settings, native Windows Codex CLI and Codex as Builder. If the Python executable path contains spaces, setup checks for an equivalent short path. If unavailable, use a Python installation without spaces in its path. Retain per-run approval if registration is unavailable.

**Restart Codex**, open a new chat and ask “Use dev flow to fix the item count label and stop at Commit Prep.” The launcher only accepts a lowercase slug under `feature/`, `fix/` or `chore/` and a relative project Markdown request or inline text. It excludes automatic image attachments, extra write access and arbitrary flags.

Approval binds to a checkout with its own .git directory. Other clones, linked worktrees and pinned copies retain the existing workflow. Authentication, managed policies or unresolved decisions can still stop a run. Codex rules are experimental and stricter rules take priority.

Revoke with `python3 -B "$INSTALL" --revoke-project "$PWD"`. The launcher uses a snapshot in `$CODEX_HOME/dev-flow-access/`. Revoke and register again after changing Python paths or updating that snapshot, then restart Codex. Revocation removes the rule and registration and archives the old copy.

### Permissions during development

The installation check does not exercise project builds, tests or live model access. dev-flow explicitly requests Codex `workspace-write` for Builder and `read-only` for other roles. Claude Code uses `acceptEdits` with a Bash sandbox for Builder and `dontAsk` otherwise. A denied operation can fail without prompting.

Prepare dependencies and test services first. If the build requires a cache outside the workspace, pass only the necessary existing directory to `start --builder-write-dir`. This does not grant network access. Check `status RUN_ID` and the role log after a stop. Commit, publication, merge and release still require separate approvals.

## Why I built dev-flow

I wanted to make AI-assisted development easier to try and take some of the routine work off developers’ hands.

Whether you work alone or on a team, adapt the workflow to fit your project. I hope the improvements you discover along the way help other developers too.

## Prerequisites

- Install Git, Python 3.11 or later, GitHub CLI (`gh`), and the AI CLIs you plan to use. Sign in to each service you need. The defaults use both Codex CLI and Claude Code. [Adjust the configuration](#change-the-model-mix) to match your access.
- Set up the build and test tools for the project that will use dev-flow (the **parent repository**). GitHub operations require permission to push and manage issues and PRs in that repository.
- AI CLIs receive information including your request and code changes. Check your project’s data policies and provider settings before starting.

<a name="新しいプロジェクトに導入する"></a>

## Install dev-flow

[日本語の導入手順](README.ja.md#新しいプロジェクトに導入する)

### Use one checkout across projects

Run once from the root of a trusted dev-flow checkout.

```sh
python3 scripts/install_global.py
```

This links `$CODEX_HOME/skills/dev-flow` (default `~/.codex/skills/dev-flow`) to the checkout and leaves any other installation untouched. Windows requires symlink privileges. Changes affect every project using the link. Keep the checkout in place and avoid updating it during a run.

Open a new Codex chat in the target Git project and try the following request.

> $dev-flow Use the agreed request in docs/request/request.md and stop at Commit Prep.

For voice input, try “Use dev flow to add a login feature” or “デブフローを使って、ログイン機能を追加してください”.

No project files are required for installation. If Codex lists both copies, select the project's pinned copy for ordinary runs. In CLI examples, replace `.agents/skills/dev-flow` with the global installation path, e.g. `FLOW="${CODEX_HOME:-$HOME/.codex}/skills/dev-flow/scripts/flow.py"`. Continue to [Start your first run](#start-your-first-run).

### Pin a version for one project

Add dev-flow as a Git submodule so each project can pin its own version. From the parent repository root, run the following command.

```sh
git submodule add https://github.com/tkymgr/dev-flow.git .agents/skills/dev-flow
```

If you need a starter `AGENTS.md`, copy the template only when the parent has no file or symlink at that path. Edit and maintain the project instructions in the parent repository.

```sh
if [ ! -e AGENTS.md ] && [ ! -L AGENTS.md ]; then
  cp -n .agents/skills/dev-flow/templates/AGENTS.md AGENTS.md
fi
```

Review `git diff --cached -- .gitmodules .agents/skills/dev-flow`. Commit `.gitmodules` and the gitlink (the parent’s reference to the submodule commit) together. Before committing, check that the SHA after mode `160000` in `git ls-files --stage -- .agents/skills/dev-flow` matches the submodule’s `HEAD`.

## Open an existing project

For a fresh clone, set `PROJECT_URL` to the parent repository URL.

```sh
git clone --recurse-submodules "$PROJECT_URL"
```

For an existing checkout or a new worktree, initialize the submodule from each worktree root.

```sh
git submodule update --init --recursive
git ls-tree HEAD -- .agents/skills/dev-flow
git -C .agents/skills/dev-flow rev-parse HEAD
```

Compare the SHA after `160000 commit` in the `ls-tree` output with the last command’s output. If they differ, check both repositories for local changes before restoring the pinned version or planning an update.

## Update the pinned version

The parent’s committed gitlink determines which version the project uses. Set `FLOW` to `scripts/flow.py` in a **trusted copy of dev-flow outside the submodule being updated**. Use that same copy and its role definitions throughout the run, including when resuming.

Only the initialized submodule at `.agents/skills/dev-flow` is supported. Set `TARGET_SHA` to the full lowercase ID of a local commit. Fetch it separately if needed. The update command never fetches, initializes, or recursively updates submodules.

Stop other Git operations and edits. Check both repositories for unstaged, staged, untracked, and ignored files. Back up anything you need outside the worktree and start clean. Use Git with `check-attr --source` support. External filters, nested gitlinks, special files, per-checkout attributes in the child, and sparse checkouts are unsupported.

From the parent root, replace `REQUEST` with the path to your request file.

```sh
SUB=.agents/skills/dev-flow
git ls-tree HEAD -- "$SUB"
git --no-optional-locks status --short --ignored
git --no-optional-locks -C "$SUB" status --short --ignored
python3 "$FLOW" start REQUEST --branch chore/update-flow \
  --submodule-path "$SUB" --submodule-commit "$TARGET_SHA"
# Set RUN_ID to the id returned by start. Run Intake, then Planner.
python3 "$FLOW" run-role "$RUN_ID"
python3 "$FLOW" run-role "$RUN_ID"
python3 "$FLOW" status "$RUN_ID"
```

After Planner finishes, review the path and the full target ID. **Wait for explicit approval of both.** A normal `run` also stops before Builder for this approval. Text in requests, reports, or extra context cannot authorize an update.

```sh
python3 "$FLOW" update-submodule "$RUN_ID" --path "$SUB" --approve "$TARGET_SHA"
python3 "$FLOW" status "$RUN_ID"
```

When `submodule.status` is `verified`, resume with `python3 "$FLOW" run "$RUN_ID"`. If you see `restored`, follow the [recovery instructions](#recover-an-interrupted-update).

The controller rejects replacement refs in either repository. It checks the target in an isolated worktree with a temporary HEAD and index, and checks write, move, and delete permissions for affected files and symlinks. Backups must stay on the same filesystem. It stops before applying changes if it finds aliased names, type conflicts (including empty directories), paths through links, or attribute conversions that would rewrite unchanged files.

With the child index locked, the controller holds the parent directories open, backs up changed and deleted files, checks their identities before and after moves, and installs new files without overwriting existing ones. Unchanged files, links, and existing directories stay in place, even if a directory becomes empty.

At `verified`, the child HEAD, index, files, and proposed parent gitlink all match the target. The parent HEAD and actual index still point to the old version. Selecting the same ID creates no change by itself. Retries and replanning check the same target again. A different target requires a new decision.

After Commit Prep, `commit RUN_ID --approve TREE` applies the approved tree to the parent. Publishing requires separate approval. Ordinary runs reject additions, deletions, and changes to this gitlink. Do not grant Builder extra write access to the submodule or Git metadata.

### Update the submodule on Windows

Use Git for Windows with `git check-attr --source` support. Open PowerShell in the parent root. Set `$Flow` to the trusted copy **outside the submodule**.

```powershell
$Flow = 'C:\tools\dev-flow\scripts\flow.py'
$Sub = '.agents/skills/dev-flow'
$Target = Read-Host 'Full target commit ID'
git ls-tree HEAD -- $Sub
git --no-optional-locks status --short --ignored
git --no-optional-locks -C $Sub status --short --ignored
py -3 $Flow start --text 'Update dev-flow to the specified commit' --branch chore/update-flow --submodule-path $Sub --submodule-commit $Target
$RunId = Read-Host 'Run ID returned by start'
py -3 $Flow run $RunId
py -3 $Flow status $RunId
```

Once the user approves the plan, path, and full commit ID, run the following commands.

```powershell
py -3 $Flow update-submodule $RunId --path $Sub --approve $Target
py -3 $Flow status $RunId
```

Resume with `py -3 $Flow run $RunId` only if `submodule.status` is `verified`. The value `restored` means the old version was recovered and the new version still needs to be applied.

Windows holds directory handles to prevent directory swaps. It rejects paths through reparse points such as junctions, reserved device names, and names that collide under case folding. The controller checks executable bits in the Git index and compares file contents after Git’s line-ending conversions. With `core.symlinks=false`, it verifies the link text Git writes to ordinary files.

### Recover an interrupted update

1. In `status RUN_ID`, inspect `submodule` for the old and target IDs, original HEAD reference (`reference`), affected `paths`, exit code, and stderr. Interrupted runs may lack some fields. Investigate permissions and locks before taking action. Avoid raising privileges or forcibly deleting locks.
2. Back up both worktrees (including ignored files), their actual indexes, and HEADs elsewhere. In each repository check `git diff` and `git diff --cached`. Compare the recorded values with `git ls-tree HEAD -- "$SUB"` and `git ls-files --stage -- "$SUB"` in the parent, plus `git -C "$SUB" rev-parse HEAD` and `git -C "$SUB" ls-files --stage` in the child. An empty diff or exit code 0 alone cannot rule out leftover files.
3. Find the backup directory under the run using `submodule.backup` in `state.json`. It contains the old `index` and original files under child-relative paths such as `files/scripts/change`. An editor with an open handle can still modify a moved file, so backups survive successful updates. Recovery checks the original HEAD reference, SHA-256 of the backup index, every byte of the actual index, the parent gitlink, and the child files. Even an index format change prevents confirmation. The NUL-separated `absent-dirs` file records the first missing parent of each new path. If adding `new/sub/item` leaves even an empty `new/`, confirm ownership and move it outside the worktree to preserve any concurrent work.
4. If only temporary metadata advanced and the old state checks out, the status is `restored`. For `running` or `recovery`, preserve concurrent changes and coordinate with their owners to restore the old ID, HEAD reference, index, and files. Avoid bulk resets or deletions. Repeat the same update command to verify recovery, then obtain fresh approval before retrying. After a mismatch at `verified`, restore the target and recheck the interrupted stage. To roll back after a parent commit, start a new run targeting the old ID.

## Check readiness before development

Every `start` checks the environment before creating a run or branch. For automated development the skill also checks sign-in and write access first. To inspect a project without starting a run, use its root directory. Set `FLOW=.agents/skills/dev-flow/scripts/flow.py` for a pinned checkout.

```sh
FLOW="${CODEX_HOME:-$HOME/.codex}/skills/dev-flow/scripts/flow.py"
python3 "$FLOW" preflight --branch feature/example --require-ai --check-auth --probe-write
```

A nonempty JSON `errors` list means exit code 1. Resolve those issues and retry. Warnings do not block startup. Checks cover Git state, branch names, locks, permissions, selected AI providers and common root manifests. For example, missing Node dependencies trigger a warning.

| Option | Effect |
|---|---|
| `--require-ai` | Require all AI CLIs reachable through Commit Prep, including retry tiers. Without it, manual workflows receive warnings. |
| `--check-auth` | Run CLI login status checks. They may use the network. Discard output and limit each to 10 seconds. With `--require-ai`, unverified AI sign-in blocks startup. GitHub CLI issues remain warnings. |
| `--probe-write` | Create, write and remove a temporary file in the worktree root and each explicit `--builder-write-dir`. Otherwise only inspect OS permissions. |

All three options also work with `start`. Match the planned `--models`, `--base`, `--max-retries` and `--builder-write-dir` options. Plain `preflight` skips login and write probes.

Preflight and branch creation each wait up to three seconds for temporary index locks. If a lock persists, check for another Git operation. dev-flow never removes that lock. Monitor with `flow.py status RUN_ID` or `git --no-optional-locks status -sb`.

### Run through Commit Prep in one invocation

```sh
python3 "$FLOW" start docs/request/request.md --branch feature/example --run
```

This includes `--require-ai --check-auth --probe-write`, creates a branch after preflight and runs in the foreground until `awaiting-commit`. Read diagnostics and the run ID on stderr, and the final state on stdout. If interrupted after startup, check `status` and resume the same ID with `run`.

Review the `permissions` field in `preflight` for host and Builder writes, providers and project requirements. On macOS the write probe also tests whether Codex can start its own sandbox. If the host prevents this, request one-time approval for the exact invocation above, including the applicable options. It can run project tests and send code to AI providers. The host controls approval. No permissions are granted automatically.

Automated roles can repair invalid reports twice in read-only mode. The run keeps original responses and repair history. Python copies test evidence from Builder. Changed snapshots, stop decisions, changed verdicts and missing verification remain subject to checks. Manual `record` validation is unchanged.

### Project requirements

Optionally copy the [template](templates/preflight.toml) to the project's `docs/prompts/preflight.toml`. Include only requirements you need. Never put secrets in this file.

```toml
tools = ["node", "pnpm"]
env = ["TEST_DATABASE_URL"]
files = [".env.test"]
write_dirs = ["~/.cache/my-project"]
network = true
```

Listed tools, nonempty environment variables, readable project files and existing writable directories are required. For an external cache, review the scope before passing `--builder-write-dir "$HOME/.cache/my-project"`. The configuration grants no permissions. `network` adds a reminder. These checks cannot guarantee model access, child sandbox permissions, connectivity or a successful build.

## Start your first run

Open a Codex chat at the project root and try this request.

> $dev-flow Use the agreed request in `docs/request/request.md` and stop at Commit Prep.

To run the CLI directly, check the tools and model selection from the project root. Authenticate first as described in [Prerequisites](#prerequisites).

```sh
FLOW=.agents/skills/dev-flow/scripts/flow.py
python3 --version
codex --version
claude --version
python3 -B "$FLOW" models
python3 -B "$FLOW" --help
```

Start from a clean checkout. If you have local changes, create another worktree and initialize any required submodules. Choose a branch name and **one** of the following input methods.

To use a request file, run this command.

```sh
python3 "$FLOW" start docs/request/request.md --branch chore/example
```

To supply a short request directly, use this command.

```sh
python3 "$FLOW" start --text 'A short, agreed request' --branch chore/example
```

Omitting the input uses `docs/request/request.md`. Empty requests and combining a file with `--text` are errors. The base defaults to the current branch. Use `--base main` or another target if HEAD is detached or the request specifies a base. The new branch starts at the current `HEAD`.

`start` saves the request and creates the branch. Set `RUN_ID` to the returned `id`. By default, `run` works in the background on macOS and in the foreground on Linux and Windows. The shared skill includes these defaults, so you can leave `~/.codex/AGENTS.md` unchanged.

```sh
python3 "$FLOW" run "$RUN_ID"
```

### Run on Windows

Install and authenticate the tools on Windows itself. Put `git.exe`, `gh.exe`, and your AI CLIs on PATH. dev-flow supports `codex.exe` and `claude.exe`, or standard global npm installations with `node.exe`. Save requests and answers as UTF-8.

By default, Codex handles implementation and Claude Code handles intake and planning. Use Codex for Builder on native Windows because [Claude Code’s Bash sandbox](https://code.claude.com/docs/en/sandboxing) is unavailable there. For a Codex-only run, append `--models .agents/skills/dev-flow/templates/models-codex.toml` to the `start` command below.

Open PowerShell in the parent root after installing the submodule. You can replace `py -3` with `python` if it runs Python 3.11 or later.

```powershell
$Flow = '.agents/skills/dev-flow/scripts/flow.py'
py -3 -B $Flow models
py -3 -B $Flow start --text 'A short, agreed request' --branch chore/example
$RunId = Read-Host 'Run ID returned by start'
py -3 -B $Flow run $RunId
```

`run` stops for commit approval or a decision. To check or stop a running job, open another PowerShell window at the same root.

```powershell
$Flow = '.agents/skills/dev-flow/scripts/flow.py'
$RunId = Read-Host 'Run ID to inspect'
py -3 -B $Flow status $RunId
# Only to stop the run
py -3 -B $Flow stop $RunId
```

After stopping, check `status` and the worktree diff. Use `run` with the same ID to resume, or `run-role` to advance one stage. Commit, publication, and merge each require approval.

## Background runs and recovery

On Windows, use `background` instead of `run` to keep working after closing the terminal. The worker starts in a separate console and returns the run ID.

```powershell
py -3 -B $Flow background $RunId
py -3 -B $Flow status $RunId
```

The worker inherits the signed-in user’s environment. It does not register a persistent task or resume automatically after a reboot. After signing out or restarting, check `status` and the diff. If a run stays `reserved`, cancel the reservation with `stop` and resume using the same ID.

On macOS, sign in to a graphical session. The default `run` returns a run ID and sends a desktop notification when it needs a decision or commit approval. Check `status` before approving or resuming. If no stage can run, the command returns the current state. If scheduling fails, fix the cause and retry the same ID. Scripts that need the final JSON or exit code should wait for completion.

```sh
python3 "$FLOW" run "$RUN_ID" --foreground
```

On macOS, `run` and `background` register a one-time launchd job in the recorded worktree. It runs at most through Commit Prep. Make sure Git, AI CLIs, and test tools are available through absolute PATH entries at launch. Avoid relying on shell startup files or arbitrary environment variables. Work pauses during sleep. After logout or restart, check the saved state and any remaining processes.

### Desktop notifications and speech

Desktop alerts and speech on macOS and Windows, phone notifications, and proactive updates in the coordinating chat use the same criteria.

| Event | Trigger | Pushcut |
|---|---|---|
| Commit approval | Commit Prep finishes and needs approval | `FlowApproval` |
| Publication approval | The commit is ready to publish | `FlowApproval` |
| Merge approval | The published PR passes artifact review. Check CI and conflicts separately with `merge --check` | `FlowApproval` |
| Decision required | A requirement needs clarification, a retry limit is reached, a submodule update needs approval, or recovery needs help | `FlowStopped` |
| Complete | Post-merge cleanup finishes. `--merge-only` defers this notification | `FlowCompleted` |

Branch, issue, and PR updates, automatic model retries, revisions within the approved scope, automatic recovery, and user cancellations are silent. Revision runs still check the tree and commit.

The coordinating chat checks a role’s `blocked_report` against your request first. If existing instructions resolve the question, it resumes silently. Otherwise it takes `execution.generation` from `status RUN_ID`, runs `python3 "$FLOW" notify-decision RUN_ID GENERATION`, and asks for your input. Each stop triggers at most one notification. Old generation IDs expire on resume. When the chat is inactive, check `handoff RUN_ID` for these stops.

Compare `last_notification` in `status` or `handoff` with the current state. Its `event` and per-run `sequence` record history only. They cannot confirm delivery or grant approval. You can request a status update at any time. [codex exec](https://learn.chatgpt.com/docs/non-interactive-mode) writes to stdout. The [App Server](https://learn.chatgpt.com/docs/app-server) method `thread/inject_items` adds model history but may not update an open chat. launchd cannot post to the chat after the turn ends. Codex controls its own progress and tool displays.

Desktop alerts show the run ID and a fixed event name. Speech is on by default. Set `DEV_FLOW_SPEAK=0` when scheduling or starting a foreground run to mute speech only. These are alternative commands.

```bash
python3 "$FLOW" run "$RUN_ID"
DEV_FLOW_SPEAK=0 python3 "$FLOW" run "$RUN_ID"
DEV_FLOW_SPEAK=0 python3 "$FLOW" run "$RUN_ID" --foreground
```

**Windows** uses Windows PowerShell and taskbar notifications. Check notification settings and Do Not Disturb. Speech requires a Japanese SAPI voice. Desktop alerts still run if that voice is missing. Set `$env:DEV_FLOW_SPEAK = '0'` before launch to mute speech. Use `Remove-Item Env:DEV_FLOW_SPEAK` to restore the default for future runs.

**macOS** users can enable alerts and sounds in System Settings, check Focus and volume, and choose a Japanese system voice under Accessibility for `say`. If an alert is missed because of system settings, logout, or termination, check `python3 "$FLOW" status "$RUN_ID"`. Each event gets one delivery attempt. Status checks and repeated runs at the same wait point leave it silent. Linux skips desktop alerts.

### Check progress and resume

```sh
python3 "$FLOW" list
python3 "$FLOW" handoff
python3 "$FLOW" handoff "$RUN_ID"
python3 "$FLOW" status "$RUN_ID"
```

`list` shows run history. `handoff` returns reports for picking up work, and `status` shows the current stage and progress. With no ID, `handoff` returns details if exactly one unfinished candidate exists and all records are readable. Otherwise, match the request, branch, and worktree before specifying an ID.

```sh
python3 "$FLOW" stop "$RUN_ID"
python3 "$FLOW" status "$RUN_ID"
```

`stop` also works on foreground runs. Wait until `stopping` clears and confirm cancellation and child process exit. Review remaining changes and reports in the recorded worktree. Resume with `run` or `background` using the same ID. Add `--context "$ANSWERS"` to supply an answer file to the first resumed stage only. If Reviewer returned `stopped`, review the reason and use `python3 "$FLOW" replan "$RUN_ID"` if necessary. Stopping and replanning preserve changes and earlier reports.

State and reports live in `dev-flow` under the parent’s common Git directory, alongside a record of the worktree path. Worktrees of the same local clone share this history. Pushing and cloning do not transfer it to other computers.

## Phone notifications

**Phone notifications are off by default.** Run `mobile on` once even if you previously configured Pushcut. Phone settings leave desktop alerts and speech unchanged.

| Devices | Service | Setup |
|---|---|---|
| iPhone | Pushcut or ntfy | Configure your preferred service |
| Android | ntfy | Subscribe to a topic in the ntfy app |
| Both | ntfy alone or both services | Subscribe to one topic on both devices or configure both services |

Enabling both services sends each event to both. An iPhone subscribed to both will receive duplicates.

### Set the CLI path

These examples start in the dev-flow root. From a parent project, use `.agents/skills/dev-flow/scripts/flow.py` instead of `scripts/flow.py`.

```sh
# macOS
FLOW=scripts/flow.py
python3 "$FLOW" mobile status
```

```powershell
# Windows
$Flow = 'scripts/flow.py'
py -3 $Flow mobile status
```

The next examples use macOS syntax. On Windows replace `python3 "$FLOW"` with `py -3 $Flow`. Both platforms use the system copy of curl.

### Android and iPhone with ntfy

1. Install the [ntfy app](https://docs.ntfy.sh/subscribe/phone/) on each device and allow notifications.
2. Subscribe to the same topic on `ntfy.sh`. Anyone who knows a public topic’s name can read or post to it. Generate a long random name with a password manager. To restrict access, reserve a private topic and use a [publishing token](https://docs.ntfy.sh/publish/#access-tokens).
3. In an interactive terminal on the computer running dev-flow, enter the topic name and token at the hidden prompts. Enter only the name, up to 64 letters, digits, hyphens, or underscores. Without a token, use at least 22 random characters and press Enter at the token prompt.

```sh
python3 "$FLOW" ntfy configure
python3 "$FLOW" ntfy status
```

The destination is fixed at `https://ntfy.sh`. Messages use one of three Japanese phrases prefixed with `dev-flow:` meaning “Waiting for approval”, “Decision required”, or “All stages complete”.

### iPhone with Pushcut

1. Enable notifications in [Pushcut](https://www.pushcut.io/support/notifications) on your iPhone. Create `FlowApproval`, `FlowStopped`, and `FlowCompleted`. Set their titles and messages in the app.
2. Run the configuration command in an interactive terminal. Choose **Copy URL** on `FlowApproval` and paste the webhook URL into the hidden prompt.

```sh
python3 "$FLOW" pushcut configure
python3 "$FLOW" pushcut status
```

Pushcut receives a POST with an empty body for the fixed notification in the [event table](#desktop-notifications-and-speech). Neither service receives the run ID, request, repository name, or error details.

### Enable, pause, and test notifications

Check configured destinations with `mobile status`, then turn on the global switch. When the switch is already on, new destinations become active unless individually paused. **Each test sends a real notification.** Run only the tests for services you configured.

```sh
python3 "$FLOW" mobile on
python3 "$FLOW" mobile status
python3 "$FLOW" ntfy test approval
python3 "$FLOW" pushcut test approval
```

Use `approval` for approval requests, `stopped` for decisions, and `completed` for completed work.

| Action | macOS | Windows (PowerShell) |
|---|---|---|
| Check delivery settings | `python3 "$FLOW" mobile status` | `py -3 $Flow mobile status` |
| Pause all phone notifications | `python3 "$FLOW" mobile off` | `py -3 $Flow mobile off` |
| Resume phone notifications | `python3 "$FLOW" mobile on` | `py -3 $Flow mobile on` |
| Pause ntfy | `python3 "$FLOW" ntfy off` | `py -3 $Flow ntfy off` |
| Resume ntfy | `python3 "$FLOW" ntfy on` | `py -3 $Flow ntfy on` |
| Pause Pushcut | `python3 "$FLOW" pushcut off` | `py -3 $Flow pushcut off` |
| Resume Pushcut | `python3 "$FLOW" pushcut on` | `py -3 $Flow pushcut on` |

Turning the global switch off also blocks tests. Resuming keeps individual pauses in effect. Missed events are never replayed. dev-flow attempts delivery once after saving the state. Check `status RUN_ID` if you miss a notification.

Settings persist across terminal sessions and apply to all projects for the signed-in user. dev-flow stores them in `~/Library/Application Support/dev-flow/` on macOS or Windows Credential Manager on Windows. You can manage them entirely through the CLI. Keep webhook URLs, topic names, and tokens out of command arguments, chat, and tracked files.

`off` keeps your settings. To remove a destination, run `python3 "$FLOW" ntfy disable` or `python3 "$FLOW" pushcut disable`. Configuration, status checks, toggles, and deletion work offline.

## Models and approvals

### Default assignments

| Role | Default | Configuration key |
|---|---|---|
| Intake, Commit Prep, Committer | Claude Haiku 5.5 | `intake`, `commit-prep`, `committer` |
| Planner, Artifact Reviewer | Claude Opus 5.6 | `planner`, `artifact-reviewer` |
| Builder | Codex by difficulty and retry count | `builder` |
| Reviewer | Codex by difficulty | `reviewer` |

Planner assigns a difficulty. These are the default models and reasoning effort levels. Use the Japanese values shown in backticks with `--difficulty`.

| Difficulty | Builder (first attempt) | Reviewer (every attempt) |
|---|---|---|
| Simple (`単純`) | Terra / low | Sol / low |
| Light (`軽め`) | Sol / low | Sol / low |
| Standard (`通常`) | Sol / medium | Sol / medium |
| Heavy (`重め`) | Sol / high | Sol / medium |
| Complex (`難解`) | Astra / medium | Astra / medium |

Both default to Sol / medium until Planner assigns a difficulty. Each revision raises Builder by one tier. Reviewer keeps the original difficulty. Artifact Reviewer uses Opus 5.6 at every difficulty by default.

These settings leave the coordinating chat’s model unchanged. Committer drafts the commit message. The controller checks approvals and performs Git and GitHub operations, including merges and releases.

**Check where data will go before starting.** The defaults send requests, reports, and relevant changes to Claude Code before publication. Selected CLIs can read the worktree. Planner and Builder also receive reference images. Available models depend on the CLI and your account.

### Change the model mix

Preview settings from the parent root. `models` creates no branch or run and never invokes an AI. Try the [Claude-only](templates/models-claude.toml), [Codex-only](templates/models-codex.toml), or [Claude Builder with Codex Reviewer](templates/models-mixed.toml) presets. On native Windows, use the Codex-only preset instead of the mixed example below.

```sh
FLOW=.agents/skills/dev-flow/scripts/flow.py
CONFIG=.agents/skills/dev-flow/templates/models-mixed.toml
python3 "$FLOW" models --models "$CONFIG" --difficulty 通常 --retries 1
python3 "$FLOW" start docs/request/request.md --branch feature/example --models "$CONFIG"
```

To override only specific roles, use a TOML file like this one. Other roles keep their defaults. This example uses Claude for Builder and requires a supported sandbox.

```toml
[roles]
intake = "haiku"
planner = "opus"
builder = "sonnet"
reviewer = "deep"
artifact-reviewer = { provider = "claude", model = "claude-opus-5-6", effort = "high" }
```

- In [models.toml](models.toml), `haiku`, `sonnet`, and `opus` refer to Claude Haiku 5.5, Sonnet 5.6, and Opus 5.6. Check [Anthropic’s model availability](https://platform.claude.com/docs/en/about-claude/model-deprecations).
- `light`, `standard-low`, `standard`, `standard-high`, and `deep` use Codex. A legacy `[tiers.name]` entry without `provider` also uses Codex.
- Reviewer uses `default` in `[roles.reviewer]` for difficulties missing from `[roles.reviewer.levels]`. Overrides replace the entire role. The example fixes `reviewer = "deep"` at Astra / medium.
- If the role is in `difficulty.roles` and its tier is in `difficulty.escalation`, dev-flow maps Planner’s decision through `difficulty.levels`. Builder moves up one tier per retry. To pin a model, specify `provider` and `model` directly. `effort` is optional.
- Claude Code normally has Read, Glob, and Grep. Only Builder also gets Edit, Write, and sandboxed Bash. Reviews use recorded Git trees. Artifact review runs in a temporary directory with tools disabled for Claude Code, or read-only access and no shell for Codex.
- `python3 "$FLOW" stats` groups elapsed time and reported token counts for successful calls by role, CLI, and requested model. Cache accounting varies by CLI. These figures do not show costs or remaining quota.
- Configuration changes apply to new runs. Existing runs reuse saved settings. Legacy artifact reviews use Claude Code’s default model. Provider failures and usage limits never trigger an automatic switch to a different provider.

Settings load in order from the shared `models.toml`, optional `docs/prompts/models.toml` in the parent, and `start --models PATH`. Each run saves the merged result. At stage launch, `DEV_FLOW_<ROLE>_MODEL` and `DEV_FLOW_<ROLE>_EFFORT` override the corresponding values. Use TOML for background overrides.

### Approve each operation

Automatic execution stops at `awaiting-commit` or earlier. Review the diff and test results before approving the commit. Run `python3 "$FLOW" preview "$RUN_ID"` before publishing, then approve the destination and content separately. Requests and reports cannot authorize external actions.

New PRs record the baseline, final results, and verification methods separately. See [Recording verification results](docs/verification-evidence.md).

After publication, the selected artifact review CLI receives the issue title and body if present, PR details including title and body, the commit diff, and verification results. Follow-up reviews also receive prior feedback and confirmed answers. Check these materials before publication. If review fails, keep the PR unapproved and resume with `python3 "$FLOW" audit "$RUN_ID"` after recovery. Merging requires separate approval. See the [workflow guide](docs/dev-flow-overview.md).

## Supported platforms

- macOS uses launchd for background runs.
- Linux runs in the foreground without launchd or desktop and mobile alerts.
- Native Windows supports foreground runs, stopping, resuming, and Git and GitHub operations. Use `background` for a separate worker. See [Update the submodule on Windows](#update-the-submodule-on-windows). Desktop notifications and speech still need manual verification on Windows.

## Test dev-flow

From the root of this repository, run the command below. For the parent project’s tests, follow that project’s `AGENTS.md`.

```sh
python3 -m unittest discover -s tests -v
```

On Windows, use `py -3 -X utf8 -m unittest discover -s tests -v`. Integration tests use real Git repositories in temporary directories and simulate AI CLI responses.

Platform-specific tests skip unsupported environments. To include the live launchd test on macOS, sign in to a graphical session and set `FLOW_TEST_REAL_LAUNCHD=1`.

### GitHub Actions

The [Tests workflow](.github/workflows/tests.yml) runs on pushes, pull requests, and manual dispatches. It tests Python 3.11 and 3.14 on Ubuntu, macOS, and Windows. It needs neither write access to the GitHub repository nor AI credentials.

The tests cover filesystem operations, approval checks, and recovery on each platform. Verify live AI connections, phone delivery, desktop alerts, and speech separately.

## License

dev-flow is available under the [MIT License](LICENSE).

Copyright (c) 2026 tkymgr
