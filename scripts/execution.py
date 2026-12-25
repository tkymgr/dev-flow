"""Short state transactions, worker leases and one-shot GUI jobs."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid

from role_runner import ROLES, model_for
from submodule_update import RecoveryRequired, origin, update_stop_key
from operations import command, provider_command, require, save
from notifications import (RUN_ID as ID, after_delivery, role_completion, save_notice,
                           speak_enabled)

ACTIVE = ("reserved", "running", "stopping")
if os.name == "nt":
    from windows_runtime import lock, group_alive as windows_group_alive
    DOMAIN = None
else:
    import fcntl

    DOMAIN = f"gui/{os.getuid()}"

    def lock(stream, *, shared=False, blocking=True):
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(stream, mode if blocking else mode | fcntl.LOCK_NB)


class Blocked(RuntimeError):
    """A role needs clarification or a corrected report."""


@contextmanager
def transaction(directory):
    with (directory / "transactions").open("a") as stream:
        lock(stream)
        yield


def read(folder):
    require(ID.fullmatch(folder.name) and not folder.is_symlink(), "Specify the exact run ID.")
    run = json.loads((folder / "state.json").read_text(encoding='utf-8'))
    require(isinstance(run, dict) and run.get("id") == folder.name
            and isinstance(run.get("phase"), str)
            and isinstance(run.get("execution", {}), dict), f"Invalid state: {folder.name}")
    if busy(run):
        job = run["execution"]
        generation = job.get("generation")
        require(isinstance(generation, str) and re.fullmatch("[a-f0-9]{32}", generation)
                and job.get("label") == f"dev-flow.{folder.name}.{generation}"
                and isinstance(run.get("worktree"), str)
                and isinstance(job.get("group", 1), int) and job.get("group", 1) > 0,
                f"Invalid execution: {folder.name}")
    return run


def busy(run):
    return run.get("execution", {}).get("status") in ACTIVE


def group_alive(group):
    if not group:
        return False
    if os.name == "nt":
        return windows_group_alive(group)
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # An inaccessible group is not proof of exit.
        return True
    return True


def acquire(lease):
    try:
        lock(lease, blocking=False)
    except BlockingIOError:
        return False
    return True


def paths(folder, job):
    stem = folder / job["generation"]
    return stem.with_suffix(".context"), stem.with_suffix(".plist")


def cleanup(folder, job):
    for path in paths(folder, job):
        path.unlink(missing_ok=True)
    if DOMAIN and job.get("background") and shutil.which("launchctl"):
        # Self-bootout can terminate the worker. Publish final state first.
        target = DOMAIN + "/" + job["label"]
        result = subprocess.run(["launchctl", "bootout", target], capture_output=True)
        if result.returncode:
            print(f"登録解除を確認してください。{target}", file=sys.stderr)


def recover(folder, run):
    job = run["execution"]
    with (folder / "owner").open("a") as lease:
        if not acquire(lease):
            return False
        require(not group_alive(job.get("group")),
                "子プロセスの終了を確認できません。対象グループを手動確認してください。")
        job.update(status="failed", error="実行が中断されました。差分を確認してください。")
        save(folder, run)
        cleanup(folder, job)
        return True


def guard(directory, trees, resume=None, exclusive=False):
    for path in directory.glob("*/state.json"):
        folder = path.parent
        if not ID.fullmatch(folder.name):
            continue
        other = read(folder)
        if busy(other) and (exclusive or folder == resume or Path(other["worktree"]).resolve() in trees):
            if folder == resume and other["execution"]["status"] != "reserved" and recover(folder, other):
                continue
            raise RuntimeError(f"{folder.name} は実行中です。handoff で確認してください。")


def stop(folder, run, generation):
    if not busy(run) or run["execution"]["generation"] != generation:
        return "実行なし"
    job = run["execution"]
    if job["status"] == "reserved":
        job.update(status="cancelled")
        save(folder, run)
        cleanup(folder, job)
        return "停止済み"
    if recover(folder, run):
        return "中断を確認"
    job.update(status="stopping")
    save(folder, run)
    return "停止要求中"


def register(folder, run, context):
    job = run["execution"]
    source, plist = paths(folder, job)
    saving = False
    try:
        origin(run)
        settings = run["model_settings"]
        # A worker stops at commit approval. Committer and the audit run separately.
        remaining = ROLES[ROLES.index(run["phase"]):-1]
        providers = {model_for(settings, role, run.get("difficulty"), run["retries"])["provider"]
                     for role in remaining}
        for provider in sorted(providers):
            if os.name == "nt":
                provider_command([provider])  # Preflight the same resolver used by the worker.
                continue
            cli = shutil.which(provider)
            require(cli, f"{provider} CLI が PATH にありません。")
            job[provider] = os.path.abspath(cli)
        saving = True
        save(folder, run)
        saving = False
        if context:
            with open(source, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
                stream.write(context)
        search = [p for p in os.get_exec_path() if os.path.isabs(p)]
        log = str(plist.with_suffix(".log"))
        script = Path(__file__).with_name("flow.py").resolve()
        arguments = [os.path.abspath(sys.executable), "-B", str(script),
                     "_worker", run["id"], str(folder.parent), job["generation"]]
        if os.name == "nt":
            from windows_runtime import start_worker
            start_worker(arguments, run["worktree"], log)
            return
        spec = dict(Label=job["label"], RunAtLoad=True, KeepAlive=False,
                    WorkingDirectory=run["worktree"], StandardOutPath=log, StandardErrorPath=log,
                    EnvironmentVariables={
                        "PATH": os.pathsep.join(search + ["/usr/bin", "/bin"]),
                        "DEV_FLOW_SPEAK": "1" if speak_enabled() else "0",
                    },
                    ProgramArguments=arguments)
        plist.write_bytes(plistlib.dumps(spec))
        command("launchctl", "bootstrap", DOMAIN, str(plist))
    except BaseException as error:
        job.update(status="failed", error=str(error))
        kind = "stopped" if isinstance(error, Exception) and not saving else None
        save_notice(save, folder, run, kind, ("registration", run["phase"], run.get("attempt", 1)))
        cleanup(folder, job)
        raise


def reserve(folder, run, background):
    generation = uuid.uuid4().hex
    run["execution"] = dict(status="reserved", generation=generation, background=background,
                            label=f"dev-flow.{folder.name}.{generation}")
    if background:
        save(folder, run)


class Owner:
    def __init__(self, folder, generation):
        self.folder = folder
        self.generation = generation
        self.completion = (None, ())
        self.save_failed = False

    def current(self):
        run = read(self.folder)
        require(run["execution"]["generation"] == self.generation and busy(run),
                "実行世代が変更されました。")
        return run

    def check(self):
        require(self.current()["execution"]["status"] == "running", "停止要求を受けました。")

    @contextmanager
    def publishing(self):
        # Stop and role completion have a single ordering, including canonical
        # report files. Expensive checkout and snapshot checks precede this.
        with transaction(self.folder):
            self.check()
            yield

    def publish(self, run):
        with self.publishing():
            self.persist(self.folder, run)

    def persist(self, folder, run):
        try:
            save(folder, run)
        except Exception:
            self.save_failed = True
            raise

    def finish(self, error, lease):
        with transaction(self.folder):
            run = self.current()
            job = run["execution"]
            require(not group_alive(job.get("group")), "子プロセスの終了を手動確認してください。")
            if job["status"] == "stopping":
                job.update(status="cancelled")
            elif isinstance(error, Blocked):
                # The parent may resolve a role stop from existing instructions.
                # Keep the original speech preference for a later notify-decision.
                job.update(status="blocked", speak=speak_enabled())
            elif error:
                job.update(status="failed", error=str(error))
            else:
                job.update(status="finished")
            kind, key = None, ()
            if job["status"] == "finished" and self.completion[0] and self.completion == role_completion(run):
                kind, key = self.completion
            elif job["status"] == "failed" and isinstance(error, Exception) and not self.save_failed:
                if isinstance(error, RecoveryRequired):
                    if error.status == "running":
                        kind, key = "stopped", update_stop_key(run["submodule"])
                else:
                    kind, key = "stopped", ("execution", run["phase"], run.get("attempt", 1))
            save_notice(save, self.folder, run, kind, key)
            lease.close()
        if job.get("background"):
            after_delivery(lambda: cleanup(self.folder, job))
        else:
            cleanup(self.folder, job)
        return run

    def launch(self, process, token):
        # The wrapper cannot exec the role CLI until the group is durably recorded.
        # EOF before the go byte (including owner death) cancels the launch.
        with transaction(self.folder):
            run = self.current()
            self.check()
            run["execution"]["group"] = process.pid
            self.persist(self.folder, run)
            process.stdin.write(token)
            process.stdin.flush()

    def clear_group(self):
        with transaction(self.folder):
            run = self.current()
            run["execution"].pop("group", None)
            self.persist(self.folder, run)

    def communicate(self, process, prompt, timeout):
        try:
            self.launch(process, "1")
            deadline = time.monotonic() + timeout if timeout else None
            while True:
                self.check()
                try:
                    process.communicate(prompt, timeout=0.2)
                    return
                except subprocess.TimeoutExpired:
                    if deadline and time.monotonic() >= deadline:
                        raise
                    prompt = None
        finally:
            terminate_group(process)
            self.clear_group()


def terminate_group(process):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if not group_alive(process.pid):
            break
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            process.poll()
            if not group_alive(process.pid):
                break
            time.sleep(0.03)
    require(not group_alive(process.pid), "子プロセスの回収を確認できません。")
    process.wait()


def legacy_busy(directory):
    try:
        with (directory / "lock").open("r") as stream:
            lock(stream, shared=True, blocking=False)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def describe(folder, run):
    phase = run["phase"]
    job = run.get("execution", {})
    status = job.get("status", "idle")
    if not job and legacy_busy(folder.parent):
        return dict(progress="unknown", next_action="旧方式の排他中。実行対象は不明です。終了後に再確認してください。")
    if busy(run):
        action = "進捗確認または stop"
        if status == "reserved":
            action = "起動待ち。起動しない場合は stop 後に再開"
        else:
            with (folder / "owner").open("r") as lease:
                if acquire(lease):
                    status, action = "interrupted", "子の終了と差分を確認して再開"
    elif phase == "builder" and (spec := run.get("submodule")) and spec["status"] != "verified":
        status = "blocked"
        action = ("旧版への復旧と再照合が必要" if spec["status"] in ("running", "recovery")
                  else f"{spec['path']} と {spec['target']} の承認後に update-submodule")
    elif phase == "published":
        action = {
            "pending": "第三者レビュー待ち。監査の進捗と audit の要否を確認",
            "changes-requested": "第三者レビューの指摘を確認し revise の要否を判断",
            "needs-input": "第三者レビューの確認事項に回答し再監査の要否を判断",
            "approved": "第三者レビュー承認済み。マージ可否は未照合。merge --check で確認し別途承認を判断",
        }.get(run.get("audit_status"), "監査記録とマージ状況を確認")
    elif phase == "stopped":
        status, action = "stopped", "レビュー結果を確認し再計画する場合は replan"
    elif phase.startswith("awaiting-"):
        status, action = phase, "コミット承認待ち" if phase == "awaiting-commit" else "公開承認待ち"
    elif status == "cancelled":
        action = "差分を確認して再開"
    elif status == "failed":
        action = "失敗理由と差分を確認して再開"
    elif run.get("blocked_report"):
        status = "report-error" if run.get("report_error") else "blocked"
        action = ("報告の不足を補って再開" if run.get("report_error") else
                  "停止報告を確認し、ユーザーへの質問が必要な場合だけ notify-decision を実行")
    else:
        action = {"finalized": "完了",
                  "merge-complete": "完了", "merging": "マージ状況を確認",
                  "merged": "後処理を確認", "publishing": "公開状況を確認",
                  "committing": "コミット状況を確認"}.get(phase, "記録と差分を確認して再開")
    return dict(progress=status, next_action=action)


def with_reports(row):
    folder = Path(row["directory"])
    files = list((row["artifacts"] or {}).values())
    files.extend([row["previous_review"], row["blocked_report"]])
    files.extend(entry.get("file") for entry in row["audits"] or [])
    reports, errors = {}, []
    for name in files:
        if not name:
            continue
        try:
            path = folder / name
            require(path.name == name and path.suffix == ".md" and not path.is_symlink(),
                    "不正な報告参照")
            reports[name] = path.read_text(encoding='utf-8')
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            errors.append(f"{name}: {error}")
    return row | dict(reports=reports, report_errors=errors)


def summary(folder, detail=True):
    run = read(folder)
    request = folder / "request.md"
    fields = ("id", "phase", "branch", "worktree", "attempt", "retries", "artifacts",
              "role_models", "blocked_report", "report_error", "issue", "issue_url", "pr_url",
              "audit_status", "execution", "previous_review", "commit", "last_notification")
    audits = run.get("audits")
    require(isinstance(run.get("artifacts", {}), dict)
            and (audits is None or isinstance(audits, list) and all(isinstance(a, dict) for a in audits)),
            "Invalid report references")
    row = {key: run.get(key) for key in fields} | describe(folder, run) | dict(
        directory=str(folder), request=" ".join(request.read_text(encoding='utf-8').split())[:160] if request.exists() else None)

    row["audits"] = None if audits is None else [
        {key: entry.get(key) for key in ("commit", "decision", "file", "provider", "model")} for entry in audits]
    return with_reports(row) if detail else row


def listing(directory, handoff):
    rows, errors = [], []
    for folder in sorted(directory.glob("*")):
        if not ID.fullmatch(folder.name):
            continue
        try:
            row = summary(folder, detail=False)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as error:
            errors.append(f"{folder.name}: {error}")
            continue
        if not handoff or row["phase"] not in ("published", "finalized", "merge-complete"):
            rows.append(row)
    if handoff and len(rows) == 1 and not errors:
        return with_reports(rows[0])
    result = dict(runs=rows, errors=errors)
    if handoff:
        result["message"] = "ID を指定してください" if rows or errors else "候補なし"
    return result
