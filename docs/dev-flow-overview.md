# How dev-flow works

**English** | [日本語](dev-flow-overview.ja.md)

[README](../README.md) · [Agent instructions](../SKILL.md) · [Role definitions](../roles/) · [AGENTS.md template](../templates/AGENTS.md)

Choose Codex CLI or Claude Code for each AI role, from intake through review of the published pull request. You decide the requirements and approve what to commit, publish, merge, and release. The agent instructions, role definitions, and template are in Japanese.

## 1. From request to release

```mermaid
flowchart TD
    A["Submit a request"] --> B["Intake · Clarify the goal and scope"]
    B --> C["Planner · Investigate and plan the work and tests"]
    C --> D["Builder · Implement and test"]
    D --> E{"Reviewer · Check the diff independently"}
    E -->|Fix required| D
    E -->|Revisit requirements| Q["Ask the user"]
    Q -->|Replan| C
    E -->|Approved| F["Commit Prep · Present the diff and test results"]
    F --> G{"Approve the commit?"}
    G -->|Yes| H["Committer · Commit locally"]
    H --> I{"Approve publication to GitHub?"}
    I -->|Yes| J["Push, create or reuse an issue, and open a PR"]
    J --> K{"Artifact Reviewer · Check the published PR"}
    K -->|Feedback| L["Codex · Evaluate findings and document the response"]
    L -->|Change code or tests| D
    L -->|Edit the description or respond| K
    L -->|Decision needed or review limit reached| S["Ask the user how to proceed"]
    K -->|Approved| M{"Approve the merge?"}
    M -->|Yes| N["Merger · Merge, update the base, and clean up branches"]
    N --> O["Development complete"]
    O -.->|Tag or release requested| P["Releaser · Check the target and release notes"]
    P -->|User approval| R["Create a tag or publish a GitHub Release"]
```

The workflow proceeds only as far as you authorize in chat. “Commit locally” stops before pushing. “Create the issue and PR” includes an independent review of the published PR. Merging requires a separate instruction.

## 2. Nine roles and their outputs

| Stage | Default | Responsibilities and output |
|---|---|---|
| 1. Intake | Haiku 5.5 | Summarize the goal, scope, observed facts, and open questions. |
| 2. Planner | Opus 5.6 | Compare the request with the code. Write instructions covering the approach, exclusions, completion criteria, tests, and device checks. |
| 3. Builder | Codex | Implement the change and report the diff, changed files, tests, results, and outstanding checks. |
| 4. Reviewer | Codex by difficulty | Inspect the actual diff with read-only access. Explain whether to approve, request fixes, or stop. |
| 5. Commit Prep | Haiku 5.5 | List files to commit, a proposed subject, impact, verification results, and manual checks. |
| 6. Committer | Haiku 5.5 and the controller | Draft a message. The controller commits the approved changes, pushes, and creates or links the issue and PR as authorized. |
| 7. Artifact Reviewer | Opus 5.6 and the coordinating chat | Claude Code reviews the published material. Codex records evidence and responses to findings. |
| 8. Merger | Codex and the controller | Merge on GitHub, update the local base, and clean up working branches. |
| 9. Releaser | Codex and the controller | Prepare a tag, a list of changes since the last stable release, and a GitHub Release if requested. |

The first seven stages use separate CLI sessions according to your [model settings](../README.md#models-and-approvals). Planner rates difficulty on five levels. Builder and Reviewer select their models and reasoning effort independently. By default, Reviewer uses Sol with low effort for the two easiest levels, Sol with medium effort for the next two, and Astra with medium effort for the hardest. The controller performs changes to Git and GitHub.

## 3. What each review checks

### Reviewer before publication

Reviewer compares the request, plan, and actual diff. It looks for missing requirements, out-of-scope edits, data compatibility issues, regressions, and gaps in testing.

- **Approve** moves the run to Commit Prep.
- **Request changes** sends the work back to Builder for a fix, another test run, and another review. The default allows one automatic retry. Only Builder moves up a model tier.
- **Stop** means the environment needs attention or a requirement needs clarification. If the sandbox cannot run a required test, run it against the same diff on the host and pass the results back.

### Artifact Reviewer after publication

For new runs, opening the PR starts an independent review in a temporary directory. The reviewer receives the issue and PR titles and descriptions, commit diff, and recorded verification results. Later rounds include earlier findings and your answers. The run stores the review result.

| Result | Next step |
|---|---|
| `APPROVE` | Check merge readiness. Recheck if the commit or description changes. |
| `FIX` | Codex compares the findings with the code and documents which findings apply and why. |
| `STOP` | Ask the user to clarify a requirement or the scope. |
| CLI failure | Keep the PR unapproved. Retry the review on the same PR after recovery. |

Codex handles findings according to what needs to change.

1. For code or test defects, return to Builder. Repeat implementation, testing, independent review, and Commit Prep. Additional commits and updates to the same branch and PR must stay within the original authorization.
2. For errors in the issue or PR description, correct the affected text while retaining manual additions and completed checklist items.
3. If a finding does not apply, record why and ask the independent reviewer to reconsider it.

There are up to three rounds, including the initial review. Unresolved findings after the second follow-up require a user decision. The controller starts reviews and checks the state before merging. Codex in the coordinating chat evaluates findings and chooses how to address them.

## 4. When to give approval

| When | What to check | Example instruction |
|---|---|---|
| Request | Goal, scope, and stopping point | “Use dev-flow to implement only configuration loading. Stop at Commit Prep.” |
| Before committing | Files, test results, and outstanding device checks | “I approve this diff. Commit it locally.” |
| Before publishing | Destination, issue and PR text, and materials sent for review | “Open a PR linked to issue #123.” |
| Before merging | Both reviews, responses, CI, conflicts, and device checks | “Merge PR #124.” |
| Before releasing | Commit, tag, build number, comparison base, and release notes | “Create only the tag this time.” |

If you send a request from your phone to a Mac, the Mac runs the build and tests and must stay awake and connected. Desktop notifications appear on the host. With phone notifications enabled on macOS or Windows, you can also receive approval requests, stops requiring decisions, and completion notices on iPhone or Android.

## 5. What appears on GitHub

- **Issue.** By default, the controller creates an issue with Planner’s complete instructions after a successful push and just before opening the PR. You can reuse an existing issue or skip issue creation.
- **Pull request.** A regular PR is the default. It links the issue with `Closes #123` and records background, approach, implementation, compatibility, changed files, tests, expected results, review evidence, and device checks. New runs separate baseline results, final results, and verification methods. See [Recording verification results](verification-evidence.md).
- **Merge.** Squash is the default. The controller checks the approved commit, PR state, reviews, CI, and conflicts. After merging it fast-forwards the base and removes the relevant remote and local working branches. A dedicated worktree remains at a detached HEAD.
- **Release.** On request, compare against the previous stable release and publish a release or just a build tag. Specify app version and build number changes in the request. App Store distribution is a separate step.

## 6. Project layout

```text
sample-app/
├── AGENTS.md                           Project constraints and design decisions
├── docs/request/request.md             Default request
├── docs/prompts/models.toml            Project model overrides
└── .agents/skills/dev-flow/            Pinned Git submodule
    ├── SKILL.md                        Agent entry point
    ├── docs/dev-flow-overview.md       This guide
    ├── models.toml                     Default models
    ├── roles/                          Shared rules and nine roles
    ├── templates/AGENTS.md             Starter project instructions
    └── scripts/
        ├── flow.py                     Stages, commits, and publication
        ├── execution.py                Scheduling, stopping, launchd, and progress
        ├── notifications.py            Desktop and phone notification events
        ├── submodule_update.py         Submodule updates, validation, and recovery checks
        ├── windows_checkout.py         Windows overwrite protection and index updates
        ├── windows_runtime.py          Windows locks and process management
        ├── windows_credentials.py      Per-user Windows notification settings
        ├── ntfy.py                     Fixed messages for Android and iPhone
        ├── pushcut.py                  Personal settings and Pushcut delivery
        ├── role_runner.py              AI CLI sessions
        ├── quality.py                  Required report fields
        ├── publication.py              Issue and PR descriptions
        ├── artifact_review.py          Independent review of published changes
        ├── merger.py                   Merge and cleanup
        ├── release.py                  Tags and GitHub Releases
        └── operations.py               Git operations and run state
```

The parent repository pins dev-flow to a specific commit. In a new worktree, run `git submodule update --init --recursive` from the project root.

Use a [dedicated update run](../README.md#update-the-pinned-version) to change that commit. See also the [PowerShell instructions](../README.md#update-the-submodule-on-windows). The controller backs up the old files and checks the requested version before preparing a candidate commit. The parent index stays unchanged until you approve the commit.

Record project-specific lessons with verified reproduction steps and remedies. With `--learn-agents`, changes to the root `AGENTS.md` go through the same implementation, review, and approval stages. Keep shared workflow improvements in the submodule.

## 7. Resume an interrupted run

Each request creates a **run** with its own ID. State, instructions, reports, and logs live under `dev-flow/<RUN_ID>/` in Git’s common directory. All worktrees of the same clone can inspect them.

| State | Meaning and next step |
|---|---|
| `awaiting-commit` | Inspect the reviewed diff and decide whether to commit. |
| `awaiting-publish` | The commit exists. Check the destination and text before publishing. |
| `published` | Check `audit_status` for the independent review. |
| `pending` / `changes-requested` / `needs-input` | Awaiting review, a decision on changes, or answers to questions. |
| `approved` | Artifact review passed. Check merge conditions and user instructions. |
| `merged` / `merge-complete` | Merged on GitHub / cleanup complete. |
| `stopped` | Read Reviewer’s reason and replan if needed. |

From a phone, you can ask the coordinating chat to check a specific run ID and resume where it stopped. If only artifact review failed after publication, retry that review on the same PR.

### Background execution on macOS

Sign in to a graphical session, authenticate the selected CLIs, and start with a clean worktree. Replace `flow.py` with the path to the skill’s `scripts/flow.py`, `REQUEST` with a request file, and `RUN_ID` with the `id` from the first command.

```sh
python3 flow.py start REQUEST --branch feature/example
python3 flow.py run RUN_ID
python3 flow.py status RUN_ID
```

On macOS, `run` schedules a one-time launchd job and returns the ID. It stops at commit approval or earlier. Use `run RUN_ID --foreground` to wait for completion or `run-role RUN_ID` for one stage. The explicit `background` command also works. On Linux and Windows, `run` waits by default. See [Run on Windows](../README.md#run-on-windows).

Closing the terminal leaves a background job running in the recorded worktree. Include absolute PATH entries for Git and test tools. launchd receives PATH and the speech setting. Work pauses during sleep. Check state and remaining processes after logout or restart.

On macOS and Windows, dev-flow records each approval wait, stop requiring input, and completion before attempting one notification. The coordinating chat checks a role’s stop report and calls `notify-decision` only when it needs to ask you a question. Desktop notices show a fixed message and run ID. Mute speech with `DEV_FLOW_SPEAK=0 python3 flow.py run RUN_ID`. Check saved state and the target before approving each action. See [Desktop notifications and speech](../README.md#desktop-notifications-and-speech).

Phone notifications are off by default. Configure a destination, then run `mobile on`. Windows uses `background RUN_ID` for background execution. Phone alerts follow the same rules in both modes. See [Phone notifications](../README.md#phone-notifications) for Pushcut and ntfy. Routine progress, automatic retries, fixes, and recovery are silent.

### Inspect and resume

Use the same clone on the host, including from a linked worktree. If several runs are unfinished, match the request summary, branch, and worktree before selecting an ID.

```sh
python3 flow.py list
python3 flow.py handoff
python3 flow.py handoff RUN_ID
python3 flow.py status RUN_ID
```

`phase` identifies the stage and `progress` describes execution. Use `python3 flow.py stop RUN_ID` to stop just that run.

| Progress | What to do |
|---|---|
| `unknown` | A legacy lock is active. Check again when the older process exits. |
| `reserved` / `running` | Waiting to start or running. If still reserved after a reboot, use `stop` to clear the reservation. |
| `stopping` / `cancelled` | Wait for cancellation, then inspect partial changes and records. |
| `failed` / `interrupted` | Check logs and confirm child processes have exited before resuming. |
| `blocked` / `report-error` | Read `blocked_report` for questions or missing report details. |

In a detailed `handoff`, use filenames in `artifacts` to find Builder, Reviewer, and Commit Prep reports in `reports`. Check test results, reasons for findings, and outstanding checks. Use `previous_review` for the review before replanning, `blocked_report` for the stop report, and the last `audits` entry’s `file` for the latest artifact review. Check `report_errors` if a file could not be read.

For a published run, find its ID with `list` and inspect `handoff RUN_ID`. An `audit_status` of `pending` means review is due, `changes-requested` calls for a decision about fixes, and `needs-input` requires an answer. Even with `approved`, check current merge readiness using `python3 flow.py merge RUN_ID --check` and obtain separate merge approval.

Avoid starting another worker while a job is reserved, running, or stopping. Resume with `python3 flow.py run RUN_ID`. Add `--context ANSWERS` to pass an answer file to the first resumed stage only. If Reviewer stopped the run, review the decision and replan as needed.

Automatic execution goes no further than `awaiting-commit`. Complete any required device checks before deciding whether to commit. Publication, artifact review, merge, and release follow their usual approval rules.

## 8. Example: fixing a contact form

Suppose a web app accepts messages with an empty body.

| Stage | Work |
|---|---|
| Intake and planning | Ask whether whitespace counts as empty. Preserve valid submissions. |
| Implementation and testing | Add a test that reproduces the bug. Check both empty and valid input after the fix. |
| Review and Commit Prep | Compare [before and after results](verification-evidence.md) and list outstanding device checks. |

## 9. Changing the pinned version

Follow the [update procedure](../README.md#update-the-pinned-version) with the same trusted controller outside the target. Specify the path and full commit ID at the start. The user approves that pair between Planner and Builder. The controller checks the actual child files through `update-submodule`. The parent index stays at the old version until commit approval. On interruption or mismatch, preserve both repositories’ changes, check recovery, and avoid applying another update over a partial one. Approve commit and publication separately.
