#!/usr/bin/env python3
"""Persist a skill-driven development run and guard Git/GitHub mutations."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import uuid

import execution as jobs
import ntfy
import preflight
import pushcut
import submodule_update as modules
from notifications import delivery, operation, role_completion, save_notice, submodule_wait
from operations import command, git, require, save
from merger import merge
from artifact_review import MAX_REVIEWS, audit, fingerprint, materials
from publication import render
from quality import assemble_report, missing_publication_evidence, validate, validate_handoff, validate_publication
from role_runner import AI_ROLES, ROLES, execute, load_models, model_for

RECORDABLE_ROLES = ROLES[:-1]
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def snapshot(base):
    # Use a separate index so review never stages anyone's real changes.
    with tempfile.TemporaryDirectory(prefix="dev-flow-index-") as folder:
        env = os.environ | {"GIT_INDEX_FILE": str(Path(folder) / "index")}
        git("read-tree", base, env=env)
        git("add", "-A", "--", ".", env=env)
        return git("write-tree", env=env)


def check_checkout(run):
    require(Path.cwd().resolve() == Path(run["worktree"]),
            f"Resume in the original worktree: {run['worktree']}")
    require(git("branch", "--show-current") == run["branch"],
            f"Check out the run branch first: {run['branch']}")
    if run["phase"] in RECORDABLE_ROLES or run["phase"] == "stopped":
        require(git("rev-parse", "HEAD") == run["baseline"], "HEAD changed during the run.")
    modules.origin(run)
    if not run.get("submodule"):
        modules.ordinary(run["baseline"], run.get("tree"))


def checked_snapshot(run):
    if run.get("submodule"):
        return modules.gate(run, snapshot)
    tree = snapshot(run["baseline"])
    modules.ordinary(run["baseline"], tree)
    return tree


def update_submodule(folder, run, args):
    check_checkout(run)
    modules.update(folder, run, args, snapshot)


def request_images(request_path, explicit):
    if explicit:
        images = [Path(image).expanduser().resolve() for image in explicit]
        for image in images:
            require(image.is_file() and image.suffix.lower() in IMAGE_EXTENSIONS,
                    f"Invalid request image: {image}")
        return images
    if request_path.parent.is_dir() and request_path.is_relative_to(Path.cwd().resolve()):
        return sorted(path for path in request_path.parent.iterdir()
                      if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS)
    return []


def switch_for_start(args, baseline, original_branch, submodule):
    # A different reader can take the index between preflight and git switch.
    lock = Path(git("rev-parse", "--absolute-git-dir")) / "index.lock"
    deadline = time.monotonic() + preflight.INDEX_WAIT
    options = ["--no-recurse-submodules"] if submodule else []
    while True:
        require(preflight.wait_for_index(lock, deadline), preflight.LOCK_MESSAGE)
        require(git("rev-parse", "HEAD") == baseline and git("branch", "--show-current") == original_branch,
                "Checkout changed while preparing the run.")
        require(not git("--no-optional-locks", "status", "--porcelain", "--ignore-submodules=none"),
                "Worktree changed while preparing the run.")
        try:
            git("switch", *options, "-c", args.branch, env=os.environ | {"LC_ALL": "C"})
            return
        except RuntimeError as error:
            # Retry only Git's exclusive index acquisition failure, never hooks or other errors.
            if not re.search(r"^fatal: Unable to create '[^\n]*index\.lock': File exists", str(error)):
                raise
            require(time.monotonic() < deadline, preflight.LOCK_MESSAGE)
            time.sleep(0.1)


def start(directory, args):
    settings = load_models(args.models)
    request_path = Path(args.request or "docs/request/request.md").expanduser().resolve()
    if args.text is not None:
        require(args.request is None, "Specify either a request file or --text.")
        request = args.text.strip()
    else:
        request = request_path.read_text(encoding='utf-8').strip()
    require(request, "The request file is empty.")
    if args.learn_agents:
        require(Path("AGENTS.md").is_file(),
                "Copy or create the project's AGENTS.md before enabling --learn-agents.")
    images = [] if getattr(args, "approved", False) else request_images(request_path, args.image)
    builder_dirs = [str(Path(path).expanduser().resolve(strict=True))
                    for path in args.builder_write_dir]
    require(all(Path(path).is_dir() for path in builder_dirs),
            "--builder-write-dir must name an existing directory.")
    original_branch = git("branch", "--show-current")
    baseline = git("rev-parse", "HEAD")
    spec = modules.declare(args, builder_dirs, baseline)
    report = preflight.diagnose(settings, args, directory)
    for warning in report["warnings"]:
        print(f"preflight: {warning}", file=sys.stderr)
    require(report["ready"], "\n".join(report["errors"]))
    base = args.base or original_branch
    require(base, "Specify the target base branch explicitly with --base.")
    git("check-ref-format", "--branch", base)
    git("check-ref-format", "--branch", args.branch)
    require(base != args.branch, "The run branch must differ from the target base.")
    run_id = uuid.uuid4().hex[:12]
    folder = directory / run_id
    folder.mkdir()
    (folder / "request.md").write_text(request + "\n", encoding="utf-8")
    image_files = []
    for index, image in enumerate(images, start=1):
        target = f"reference-{index}{image.suffix.lower()}"
        shutil.copyfile(image, folder / target)
        image_files.append(target)
    switch_for_start(args, baseline, original_branch, spec)
    run = {"audit_status": "pending", "quality_version": 2, "id": run_id, "worktree": str(Path.cwd().resolve()),
           "branch": args.branch, "base": base, "baseline": baseline,
           "phase": "intake", "attempt": 1, "retries": 0, "max_retries": args.max_retries,
           "artifacts": {}, "model_settings": settings, "images": image_files,
           "builder_write_dirs": builder_dirs, "role_timeout": args.role_timeout,
           "learn_agents": args.learn_agents}
    if spec:
        run["submodule"] = spec
    save(folder, run)
    return folder, run


class ReportError(ValueError):
    """Only errors in the generated document are eligible for repair."""


def record(folder, run, args, owner=None):
    check_checkout(run)
    role = args.role
    require(run["phase"] == role, f"The current phase is {run['phase']}.")
    report = Path(args.report).read_text(encoding='utf-8').strip()
    require(report, "The role report is empty.")
    require(role == "reviewer" or args.verdict is None,
            "Only Reviewer accepts a verdict.")
    try:
        if owner:
            report = assemble_report(folder, run, role, args.verdict or "complete", report)
        if run.get("quality_version"):
            validate(role, report, args.verdict, run.get("quality_version", 1))
            validate_handoff(folder, run, role, report)
    except ValueError as error:
        raise ReportError(str(error)) from error
    if role == "builder":
        run["tree"] = checked_snapshot(run)
        require(run["tree"] != git("rev-parse", "HEAD^{tree}"), "Builder produced no Git changes.")
    if role in ("reviewer", "commit-prep"):
        require(checked_snapshot(run) == run["tree"],
                "The changes differ from Builder's recorded snapshot.")
    target = f"{role}-{run['attempt']}.md"
    if role == "planner" and args.difficulty:
        require(args.difficulty in run["model_settings"]["difficulty"]["levels"], "Unknown difficulty.")
        run["difficulty"] = args.difficulty
    if role == "reviewer":
        require(args.verdict, "Record Reviewer as approve, fix, or stop.")
        if args.verdict == "approve":
            run["phase"] = "commit-prep"
        elif args.verdict == "fix" and run["retries"] < run["max_retries"]:
            run["phase"] = "builder"
            run["attempt"] += 1
            run["retries"] += 1
        else:
            run["phase"] = "stopped"
    elif role == "commit-prep":
        run["phase"] = "awaiting-commit"
    else:
        run["phase"] = RECORDABLE_ROLES[RECORDABLE_ROLES.index(role) + 1]
    with owner.publishing() if owner else nullcontext():
        if owner and (folder / target).exists():
            target = f"{role}-{run['attempt']}-{owner.generation}.md"
        (folder / target).write_text(report + "\n", encoding="utf-8")
        if role == "planner":
            (folder / "instruction.md").write_text(report + "\n", encoding="utf-8")
        run["artifacts"][role] = target
        run.pop("blocked_report", None)
        run.pop("report_error", None)
        kind, key = role_completion(run)
        if owner:
            owner.completion = (kind, key)
            kind, key = None, ()
        if role == "planner" and submodule_wait(run):
            spec = run["submodule"]
            kind, key = "stopped", ("submodule-approval", spec["path"], spec["target"])
        save_notice(owner.persist if owner else save, folder, run, kind, key)


def execute_role(folder, run, role, context="", owner=None, *, persist=None, repair=0):
    response, selection = execute(folder, run, role, context, owner, repair=repair)
    if repair:
        selection["report_repair"] = repair
    if owner:
        owner.check()
    run.setdefault("role_models", []).append({"role": role, "attempt": run["attempt"],
                                              "difficulty": run.get("difficulty"),
                                              "decision": response["decision"], **selection})
    report = folder / f"{role}-{run['attempt']}.response.md"
    if report.exists() and owner:
        report = folder / f"{role}-{run['attempt']}-{owner.generation}.response.md"
    if repair:
        report = report.with_suffix(f".repair-{repair}.md")
    report.write_text(response["report"].strip() + "\n", encoding="utf-8")
    blocked = response["decision"] == "stop" and role != "reviewer"
    if blocked:
        run.pop("report_error", None)
        run["blocked_report"] = report.name
        if owner:
            owner.publish(run)
    if not owner:
        if persist is None:
            save(folder, run)
        else:
            persist(save, folder, run)
    if blocked:
        raise jobs.Blocked(f"{role} stopped. Read {report} before resuming.")
    return response, report


def run_role(folder, run, args, owner):
    owner.check()
    check_checkout(run)
    role = run["phase"]
    require(role in RECORDABLE_ROLES, f"No executable role at phase {role}.")
    if role in ("reviewer", "commit-prep"):
        require(checked_snapshot(run) == run["tree"],
                "The changes differ from Builder's recorded snapshot.")
    if role == "builder":
        if submodule_wait(run):
            raise jobs.Blocked("Planner 完了。対象と完全な ID の承認後に update-submodule を実行してください。")
        modules.gate(run, snapshot)
    context = Path(args.context).read_text(encoding='utf-8') if args.context else ""
    if run.get("blocked_report"):
        context += "\n" + run.get("report_error", "前回停止した工程を再開します。")
        context += "\n既存差分と前回報告を確認し、停止理由を解消できた場合は報告を補完してください。\n"
        context += (folder / run["blocked_report"]).read_text(encoding='utf-8')
    response, report = execute_role(folder, run, role, context, owner)
    original = response["decision"], response.get("difficulty")
    for repair in range(3):
        try:
            record(folder, run, argparse.Namespace(role=role, report=report,
                                                   difficulty=response.get("difficulty"),
                                                   verdict=response["decision"] if role == "reviewer" else None), owner)
            return
        except ReportError as error:
            run.update(blocked_report=report.name, report_error=str(error))
            owner.publish(run)
            if repair == 2:
                raise jobs.Blocked(str(error)) from error
        check_checkout(run)
        before = checked_snapshot(run)
        if role in ("reviewer", "commit-prep"):
            require(before == run["tree"], "The changes differ from Builder's recorded snapshot.")
        correction = (f"{context}\n報告書の不足: {run['report_error']}\n"
                      f"元の判定と難易度: {original}\n前回の報告書:\n{response['report']}")
        print(f"{role}: report repair {repair + 1}/2", file=sys.stderr, flush=True)
        response, report = execute_role(folder, run, role, correction, owner, repair=repair + 1)
        check_checkout(run)
        require(checked_snapshot(run) == before, "報告書の補正中に差分が変更されました。")
        if (response["decision"], response.get("difficulty")) != original:
            run.update(blocked_report=report.name, report_error="補正中に判定または難易度が変わりました。")
            owner.publish(run)
            raise jobs.Blocked(run["report_error"])


def replan(folder, run, args):
    check_checkout(run)
    require(run["phase"] in ("stopped", "awaiting-commit"), "The run cannot be replanned at this phase.")
    require(git("rev-parse", "HEAD") == run["baseline"], "HEAD changed during the run.")
    modules.gate(run, snapshot)
    review = run["artifacts"].get("reviewer")
    if review:
        run["previous_review"] = review
    run["artifacts"] = {"intake": run["artifacts"]["intake"]}
    run.update(phase="planner", attempt=run["attempt"] + 1, retries=0)
    run.pop("tree", None)
    run.pop("difficulty", None)
    run.pop("blocked_report", None)
    run.pop("report_error", None)
    save(folder, run)


def commit(folder, run, args):
    check_checkout(run)
    require(run["phase"] in ("awaiting-commit", "committing"), "Commit Prep must finish first.")
    require(args.approve == run["tree"], "Approval must identify the reviewed tree.")
    notification_key = ("commit-operation", run.get("attempt", 1), run["tree"])
    head = git("rev-parse", "HEAD")
    if run["phase"] == "committing" and head != run["baseline"]:
        require(git("show", "-s", "--format=%P%n%T", head)
                == f"{run['baseline']}\n{run['tree']}",
                "HEAD differs from the reviewed commit.")
    else:
        require(head == run["baseline"], "HEAD changed after review.")
        stage = "resume" if run["phase"] == "committing" else "before"
        modules.gate(run, snapshot, stage)
        require(snapshot(head) == run["tree"], "The working changes differ from the reviewed tree.")
        require(git("write-tree") in (git("rev-parse", "HEAD^{tree}"), run["tree"]),
                "There are unrelated staged changes.")
        if args.message:
            message = Path(args.message).read_text(encoding='utf-8').strip()
        else:
            context = Path(args.context).read_text(encoding='utf-8') if args.context else ""
            context = (f"制御スクリプトがコミットの承認と作業ツリーを照合済みです。"
                       f"ラン {run['id']}、承認されたツリー {run['tree']}。\n\n{context}")
            with operation(run["id"], folder, notification_key) as persist:
                response, _ = execute_role(folder, run, "committer", context, persist=persist)
            message = response["message"].strip()
            require(git("rev-parse", "HEAD") == head and snapshot(head) == run["tree"],
                    "The working changes differ from the reviewed tree.")
            require(git("write-tree") in (git("rev-parse", "HEAD^{tree}"), run["tree"]),
                    "There are unrelated staged changes.")
        require(message, "The commit message is empty.")
        run["phase"] = "committing"
        save(folder, run)
        with operation(run["id"], folder, notification_key):
            check_checkout(run)
            modules.gate(run, snapshot, stage)
            require(git("rev-parse", "HEAD") == head and git("write-tree") in
                    (git("rev-parse", "HEAD^{tree}"), run["tree"]), "HEAD or index changed.")
            git("read-tree", run["tree"])
            modules.gate(run, snapshot, "staged")
            git("commit", "-m", message)
            head = git("rev-parse", "HEAD")
            require(git("show", "-s", "--format=%P%n%T", head)
                    == f"{run['baseline']}\n{run['tree']}",
                    "The committed tree differs from approval. Publication is blocked.")
    check_checkout(run)
    modules.gate(run, snapshot, "committed")
    run.update(phase="awaiting-publish", commit=head)
    run.pop("blocked_report", None)
    run.pop("report_error", None)
    save_notice(save, folder, run, "awaiting-publish", ("publish-approval", run.get("attempt", 1), head))


def publication_copy(folder, run, args):
    require(run.get("tree"), "A recorded Builder snapshot is required.")
    files = git("-c", "core.quotePath=false", "diff", "--name-only", run.get("original_baseline", run["baseline"]), run["tree"]).splitlines()
    subject = git("show", "-s", "--format=%s", run["commit"]) if run.get("commit") else run["branch"]
    body = Path(args.body).read_text(encoding='utf-8') if args.body else None
    existing_path = getattr(args, "existing_body", None)
    require(not (existing_path and args.body), "Choose either --existing-body or --body.")
    existing = Path(existing_path).read_text(encoding='utf-8') if existing_path else None
    copy = render(folder, run, files, subject, args.title, body, existing)
    if run.get("quality_version") and body is None and existing is None:
        validate_publication(folder, run, files, copy)
    elif body is not None and run.get("quality_version", 1) >= 2 and "commit-prep" in run["artifacts"]:
        prep = (folder / run["artifacts"]["commit-prep"]).read_text(encoding='utf-8')
        missing = missing_publication_evidence(copy["body"], prep, run)
        if missing:
            raise ValueError("PR 本文に必要な項目がありません。" + "、".join(missing))
    return copy


def publish(folder, run, args):
    check_checkout(run)
    require(run["phase"] in ("awaiting-publish", "publishing"), "A reviewed commit is required.")
    require(args.approve == run["commit"] == git("rev-parse", "HEAD"),
            "Approval must identify the current reviewed commit.")
    require(not git("--no-optional-locks", "status", "--porcelain", "--ignore-submodules=none"),
            "The worktree has additional changes.")
    copy = publication_copy(folder, run, args)
    require(copy["body"] and copy["title"], "A PR title and body are required.")
    if args.issue is None and not args.no_issue and not args.create_issue and not run.get("issue"):
        if os.environ.get("DEV_FLOW_ISSUE_NUMBER"):
            args.issue = int(os.environ["DEV_FLOW_ISSUE_NUMBER"])
        else:
            args.no_issue = os.environ.get("DEV_FLOW_AUTO_ISSUE") == "0"
    require(args.issue is None or args.issue > 0, "Expected a positive Issue number.")
    remote_url = git("remote", "get-url", "--push", args.remote)
    repository = json.loads(command("gh", "repo", "view", remote_url,
                                     "--json", "url"))["url"]
    require(run.get("repository", repository) == repository, "The publication repository changed.")
    if run.get("revision_parent"):
        require(not args.issue or args.issue == run.get("issue"), "修正時に Issue は変更できません。")
        require(args.body, "修正済みの PR 本文を --body で指定してください。")
        current = json.loads(command("gh", "pr", "view", run["pr_url"], "--json",
                                     "state,headRefOid,baseRefName,headRefName"))
        require(current["state"] == "OPEN" and current["baseRefName"] == run["base"]
                and current["headRefName"] == run["branch"]
                and current["headRefOid"] in (run["revision_parent"], run["commit"]),
                "修正対象の PR が変わりました。")
    run.update(phase="publishing", repository=repository, remote=args.remote)
    save(folder, run)
    notification_key = ("publish-operation", run["commit"])
    with operation(run["id"], folder, notification_key):
        git("push", "--set-upstream", "--", args.remote, f"refs/heads/{run['branch']}:refs/heads/{run['branch']}")
    if run.get("revision_parent"):
        with operation(run["id"], folder, notification_key) as persist:
            body = copy["body"]
            if run.get("issue") and not re.search(rf"^Closes #{run['issue']}[ \t]*$", body, re.I | re.M):
                body += f"\n\nCloses #{run['issue']}"
            with tempfile.TemporaryDirectory() as tmp:
                updated = Path(tmp) / "body.md"
                updated.write_text(body, encoding="utf-8")
                command("gh", "pr", "edit", run["pr_url"], "--body-file", str(updated))
            run.pop("revision_parent")
            run.update(phase="published", audit_status="pending")
            persist(save, folder, run)
        audit(folder, run, run["revision_context"])
        return
    with operation(run["id"], folder, notification_key):
        found = json.loads(command("gh", "pr", "list", "--repo", repository,
                                   "--head", run["branch"], "--base", run["base"],
                                   "--state", "all", "--json", "url,headRefOid,isCrossRepository"))
        urls = [item["url"] for item in found
                if not item["isCrossRepository"] and item["headRefOid"] == run["commit"]]
        require(len(urls) <= 1, "Multiple matching pull requests need manual resolution.")
    require(urls or not run.get("pr_creation_started"),
            "A prior PR creation may have succeeded. Wait for GitHub to list it before resuming.")

    issue = run.get("issue")
    if args.issue:
        require(issue in (None, args.issue), "This run already has a different issue.")
        require(not urls or issue == args.issue, "The existing PR is missing the requested Issue.")
        with operation(run["id"], folder, notification_key) as persist:
            info = json.loads(command("gh", "issue", "view", str(args.issue),
                                      "--repo", repository, "--json", "number,url"))
            run.update(issue=info["number"], issue_url=info["url"])
            persist(save, folder, run)
    elif not issue and not urls and not args.no_issue:
        require(not run.get("issue_creation_started"),
                "A prior issue creation may have succeeded. Locate it and resume with --issue NUMBER.")
        with operation(run["id"], folder, notification_key) as persist:
            if args.issue_label is None:
                configured = os.environ.get("DEV_FLOW_ISSUE_LABELS", "dev-flow,auto-generated")
                args.issue_label = [label.strip() for label in configured.split(",") if label.strip()]
                if args.issue_label:
                    available = json.loads(command("gh", "label", "list", "--repo", repository,
                                                   "--limit", "1000", "--json", "name"))
                    names = {label["name"] for label in available}
                    args.issue_label = [label for label in args.issue_label if label in names]
            run["issue_creation_started"] = True
            persist(save, folder, run)
            labels = [arg for label in args.issue_label for arg in ("--label", label)]
            url = command("gh", "issue", "create", "--repo", repository,
                          "--title", copy["issue_title"], "--body", copy["issue_body"], *labels)
            run.update(issue=int(url.rstrip("/").rsplit("/", 1)[-1]), issue_url=url)
            persist(save, folder, run)
    require(not run.get("issue_creation_started") or run.get("issue"),
            "Locate the issue and resume with --issue NUMBER.")
    created = not urls
    with operation(run["id"], folder, notification_key) as persist:
        if created:
            body = copy["body"]
            if run.get("issue") and not re.search(rf"^Closes #{run['issue']}[ \t]*$", body, re.I | re.M):
                body += f"\n\nCloses #{run['issue']}"
            run["pr_creation_started"] = True
            persist(save, folder, run)
            urls.append(command("gh", "pr", "create", "--repo", repository,
                                "--head", run["branch"], "--base", run["base"],
                                "--title", copy["title"], "--body", body, *(["--draft"] if args.draft else [])))
        run.update(phase="published", pr_url=urls[0])
        persist(save, folder, run)
    if "audit_status" in run:
        audit(folder, run)


def revise(folder, run, args):
    check_checkout(run)
    require(run["phase"] == "published" and run.get("audit_status") == "changes-requested",
            "修正対象の指摘がありません。")
    require(len(run["audits"]) < MAX_REVIEWS, "修正回数が上限に達しました。")
    require(git("rev-parse", "HEAD") == run["commit"] and not git("--no-optional-locks", "status", "--porcelain"),
            "公開コミットのクリーンな作業ツリーで再開してください。")
    current = materials(folder, run)
    require(current["pr"]["state"] == "OPEN", "PR が開いていません。")
    require(run["audits"] and fingerprint(current) == run["audits"][-1]["digest"],
            "指摘後に成果物が変更されました。audit で再確認してください。")
    context = Path(args.context).read_text(encoding='utf-8').strip()
    require(context, "検証済みの修正指示を指定してください。")
    filename = f"revision-{run['attempt']}.md"
    (folder / filename).write_text(context + "\n", encoding="utf-8")
    run.setdefault("original_baseline", run["baseline"])
    run.update(phase="builder", attempt=run["attempt"] + 1, retries=0,
               baseline=run["commit"], revision_parent=run["commit"],
               revision_context=context, audit_status="revising")
    run["artifacts"].pop("commit-prep", None)
    run["artifacts"]["修正指示"] = filename
    run.pop("tree", None)
    save(folder, run)


def finalize(folder, run, args):
    require(run["phase"] in ("published", "finalized"), "Publish the run before finalizing it.")
    if run["phase"] == "finalized":
        return
    require(Path.cwd().resolve() == Path(run["worktree"]),
            f"Finalize in the original worktree: {run['worktree']}")
    pr = json.loads(command("gh", "pr", "view", run["pr_url"], "--json",
                            "state,headRefOid,baseRefName"))
    require((pr["state"], pr["headRefOid"], pr["baseRefName"])
            == ("MERGED", run["commit"], run["base"]),
            "The recorded PR has not merged the published commit into the expected base.")
    ref = f"refs/heads/{run['branch']}"
    local = git("for-each-ref", "--format=%(objectname) %(refname)", ref).splitlines()
    branch_exists = any(line.endswith(f" {ref}") for line in local)
    current = None
    if branch_exists:
        require(f"{run['commit']} {ref}" in local, "The local branch has changed since publication.")
        current = git("branch", "--show-current")
        require(current in ("", run["branch"]) and git("rev-parse", "HEAD") == run["commit"],
                "The original worktree is no longer at the published commit.")
        require(not git("--no-optional-locks", "status", "--porcelain", "--ignore-submodules=none"),
                "The worktree has additional changes.")
    with operation(run["id"], folder, ("finalize-operation", run["commit"])) as persist:
        if current:
            git("switch", "--detach", run["commit"])
        if branch_exists:
            git("branch", "-d", "--", run["branch"])
        run.update(phase="finalized")
        persist(save_notice, save, folder, run, "cleanup-complete", (run["commit"],))


def nonnegative_integer(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("Expected a nonnegative integer.")
    return number


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    mobile = commands.add_parser("mobile", help="Pause or resume all phone notifications without deleting settings.")
    mobile.add_argument("action", choices=("on", "off", "status"))
    for name, description in (("pushcut", "Pushcut (iPhone)"), ("ntfy", "ntfy.sh (Android and iOS)")):
        mobile = commands.add_parser(name, help=f"Manage optional {description} notifications on macOS or Windows.")
        settings = mobile.add_subparsers(dest=name, required=True)
        settings.add_parser("configure")
        settings.add_parser("status")
        settings.add_parser("on")
        settings.add_parser("off")
        settings.add_parser("disable")
        settings.add_parser("test").add_argument("kind", choices=pushcut.NAMES)
    models = commands.add_parser("models", help="Preview the selected CLI and model for each role.")
    models.add_argument("--models", help="TOML overrides for this run")
    models.add_argument("--difficulty")
    models.add_argument("--retries", type=nonnegative_integer, default=0)
    check = commands.add_parser("preflight", help="Check prerequisites without creating a run.")
    check.add_argument("--branch")
    check.add_argument("--base")
    create = commands.add_parser("start")
    for target in (check, create):
        target.add_argument("--max-retries", type=nonnegative_integer,
                            default=os.environ.get("DEV_FLOW_MAX_REVIEW_RETRIES", "1"))
        target.add_argument("--models", help="TOML overrides for this run")
        target.add_argument("--builder-write-dir", action="append", default=[],
                            help="Additional Builder write directory (repeatable).")
        target.add_argument("--check-auth", action="store_true", help="Check CLI sign-in status.")
        target.add_argument("--probe-write", action="store_true",
                            help="Create and remove a temporary file in the root and explicit Builder directories.")
        target.add_argument("--require-ai", action="store_true", help="Require AI tools for automated roles.")
    create.add_argument("--run", dest="start_and_run", action="store_true",
                        help="Preflight, start and run in the foreground through Commit Prep.")
    create.add_argument("request", nargs="?", help="Request file (default: docs/request/request.md).")
    create.add_argument("--text", help="Use an inline request instead of a request file.")
    create.add_argument("--branch", required=True,
                        help="New branch name, typically feature/<slug>, fix/<slug>, or chore/<slug>.")
    create.add_argument("--base")
    create.add_argument("--submodule-path")
    create.add_argument("--submodule-commit")
    update = commands.add_parser("update-submodule", allow_abbrev=False)
    update.add_argument("run")
    update.add_argument("--path", required=True)
    update.add_argument("--approve", required=True)
    create.add_argument("--image", action="append", default=[], help="Reference image (repeatable).")
    create.add_argument("--role-timeout", type=nonnegative_integer,
                        default=os.environ.get("DEV_FLOW_ROLE_TIMEOUT", "0"),
                        help="Maximum seconds per role invocation; 0 means unlimited.")
    create.add_argument("--learn-agents", action="store_true",
                        help="Allow verified project lessons to be included in the AGENTS.md diff.")
    commands.add_parser("list")
    commands.add_parser("handoff").add_argument("run", nargs="?")
    commands.add_parser("stop").add_argument("run")
    background = commands.add_parser("background", help="Start a background worker on macOS or Windows.")
    background.set_defaults(background=True)
    background.add_argument("run")
    background.add_argument("--context")
    worker = commands.add_parser("_worker")
    worker.add_argument("run")
    worker.add_argument("directory")
    worker.add_argument("generation")
    commands.add_parser("status").add_argument("run")
    decision = commands.add_parser("notify-decision", help="Notify when a blocked role needs a user answer.")
    decision.add_argument("run")
    decision.add_argument("generation")
    commands.add_parser("replan").add_argument("run")
    batch = commands.add_parser(
        "run", help="Continue through Commit Prep (background by default on macOS).",
        description="On macOS, queue a launchd job and return its run ID. Elsewhere, wait for completion.")
    batch.add_argument("--foreground", dest="background", action="store_false", default=sys.platform == "darwin",
                       help="Wait for completion and print the final state instead of queuing a job.")
    batch.add_argument("run")
    batch.add_argument("--context", help="Confirmed input for the first resumed role.")
    stats = commands.add_parser("stats")
    stats.add_argument("--limit", type=nonnegative_integer, default=30)
    role = commands.add_parser("run-role")
    role.add_argument("run")
    role.add_argument("--context", help="File containing additional confirmed user input")
    stage = commands.add_parser("record")
    stage.add_argument("run")
    stage.add_argument("role", choices=RECORDABLE_ROLES)
    stage.add_argument("report")
    stage.add_argument("--verdict", choices=("approve", "fix", "stop"))
    stage.add_argument("--difficulty")
    commit_args = commands.add_parser("commit")
    commit_args.add_argument("run")
    commit_args.add_argument("--approve", required=True)
    commit_args.add_argument("--message", help="Use an already approved message file")
    commit_args.add_argument("--context", help="File containing additional confirmed user input")
    pr = commands.add_parser("publish")
    pr.add_argument("run")
    pr.add_argument("--approve", required=True)
    pr.add_argument("--remote", default="origin")
    preview = commands.add_parser("preview", help="Preview Issue and PR text without publishing.")
    preview.add_argument("run")
    preview.add_argument("--existing-body", help="Enrich a saved PR body while keeping edits and checked items.")
    for target in (pr, preview):
        target.add_argument("--title", help="Override the Planner title.")
        target.add_argument("--body", help="Override the generated PR body with a file.")
    pr.add_argument("--draft", action="store_true", help="Create a draft instead of a regular PR.")
    pr.add_argument("--issue-label", action="append", help="Label for a new Issue (repeatable).")
    issue = pr.add_mutually_exclusive_group()
    issue.add_argument("--issue", type=int, help="Reuse this Issue instead of creating one.")
    issue.add_argument("--no-issue", action="store_true", help="Publish without creating an Issue.")
    issue.add_argument("--create-issue", action="store_true", help=argparse.SUPPRESS)
    review = commands.add_parser("audit", help="Review published artifacts with the selected CLI.")
    review.add_argument("run")
    review.add_argument("--context", help="Verified response to earlier findings.")
    revision = commands.add_parser("revise", help="Return to Builder for an in-scope correction.")
    revision.add_argument("run")
    revision.add_argument("--context", required=True)
    merger = commands.add_parser("merge", help="Inspect or merge the published PR and clean up its branches.")
    merger.add_argument("run")
    approval = merger.add_mutually_exclusive_group(required=True)
    approval.add_argument("--check", action="store_true")
    approval.add_argument("--approve", metavar="COMMIT")
    merger.add_argument("--method", choices=("merge", "squash", "rebase"))
    merger.add_argument("--merge-only", action="store_true")
    commands.add_parser("finalize", help="Delete the local run branch after its PR merges.").add_argument("run")
    return root


def show(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def run_jobs(directory, folder, args):
    worker = args.command == "_worker"
    background = getattr(args, "background", False)
    with (folder / "owner").open("a") as lease:
        # Serialize new reservations with repository mutations. A reserved
        # worker already owns its tree. Always take repository before run.
        shared = nullcontext() if worker else jobs.transaction(directory)
        with shared, jobs.transaction(folder):
            run = jobs.read(folder)
            if worker:
                job = run.get("execution", {})
                require(jobs.busy(run), "Expired reservation.")
                require(job["generation"] == args.generation and job["background"]
                        and job["status"] == "reserved", "Invalid reservation.")
            else:
                jobs.guard(directory, {Path(run["worktree"]).resolve()}, folder)
                run = jobs.read(folder)
                if args.command == "run" and run["phase"] not in RECORDABLE_ROLES:
                    show(run | {"directory": str(folder)})
                    return
                require(run["phase"] in RECORDABLE_ROLES, f"No executable role at phase {run['phase']}.")
                context = Path(args.context).read_text(encoding='utf-8') if background and args.context else ""
                if "model_settings" not in run:
                    run["model_settings"] = load_models(legacy=True)
                jobs.reserve(folder, run, background)
                job = run["execution"]
                if background:
                    jobs.register(folder, run, context)
                    print(run["id"])
                    return
            require(jobs.acquire(lease), "Worker already active.")
            owner = jobs.Owner(folder, job["generation"])
            job.update(status="running")
            save(folder, run)
        error = None
        try:
            if worker:
                source, _ = jobs.paths(folder, job)
                args.context = source if source.exists() else None
            if "model_settings" not in run:
                run["model_settings"] = load_models(legacy=True)
            while run["phase"] in RECORDABLE_ROLES:
                run_role(folder, run, args, owner)
                args.context = None
                if args.command == "run-role":
                    break
        except BaseException as exc:
            error = exc
            raise
        finally:
            result = owner.finish(error, lease)
        if not worker:
            show(result | {"directory": str(folder)})


def common_directory():
    return Path(git("rev-parse", "--git-common-dir")).resolve() / "dev-flow"


def main(*, approved=False):
    # Inherit this in role CLIs too. Git still takes mandatory locks for writes.
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    args = parser().parse_args()
    args.approved = approved
    if args.command == "preflight":
        try:
            os.chdir(git("rev-parse", "--show-toplevel"))
            report = preflight.diagnose(load_models(args.models), args, common_directory())
        except (ValueError, RuntimeError, OSError) as error:
            report = dict(ready=False, errors=[str(error)], warnings=[])
        show(report)
        return 0 if report["ready"] else 1
    if args.command == "models":
        os.chdir(git("rev-parse", "--show-toplevel"))
        settings = load_models(args.models)
        require(args.difficulty is None or args.difficulty in settings["difficulty"]["levels"], "Unknown difficulty.")
        show({role: model_for(settings, role, args.difficulty, args.retries) for role in AI_ROLES})
        return
    if args.command == "mobile":
        return pushcut.switch("mobile", args.action, {"Pushcut": pushcut.read_secret, "ntfy": ntfy.read})
    if args.command in ("ntfy", "pushcut") and getattr(args, args.command) in ("on", "off"):
        return pushcut.switch(args.command, getattr(args, args.command))
    if args.command == "ntfy":
        return ntfy.cli(args)
    if args.command == "pushcut":
        return pushcut.cli(args)
    if getattr(args, "background", False) and args.context:
        args.context = Path(args.context).expanduser().resolve(strict=True)
    if args.command == "_worker":
        directory = Path(args.directory)
        require(directory == common_directory(), "Repository changed.")
    else:
        os.chdir(git("rev-parse", "--show-toplevel"))
        directory = common_directory()
    if getattr(args, "run", None) is not None:
        require(jobs.ID.fullmatch(args.run), "Specify the exact run ID.")
        folder = directory / args.run
        require(not folder.is_symlink(), "Invalid run directory.")
    if args.command == "stop":
        args.generation = jobs.read(folder).get("execution", {}).get("generation")
    if args.command == "status":
        run = jobs.read(folder)
        show(run | jobs.describe(folder, run) | {"directory": str(folder)})
        return
    if args.command in ("list", "handoff"):
        if getattr(args, "run", None):
            show(jobs.summary(folder))
        else:
            show(jobs.listing(directory, args.command == "handoff"))
        return
    combined = args.command == "start" and args.start_and_run
    if combined:
        args.require_ai = args.check_auth = args.probe_write = True
        report = preflight.diagnose(load_models(args.models), args, directory)
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr, flush=True)
        require(report["ready"], "事前診断に失敗しました。ランは開始していません。")
        # start rechecks the checkout under the lock without repeating external calls.
        args.check_auth = args.probe_write = False
    directory.mkdir(exist_ok=True)
    # Legacy writers take LOCK_EX. New workers share this lock and serialize
    # repository mutations separately from per-run state updates.
    with delivery(), (directory / "lock").open("a") as lock:
        jobs.lock(lock, shared=True)
        if args.command in ("run", "run-role", "background", "_worker"):
            return run_jobs(directory, folder, args)
        if args.command == "stop":
            with jobs.transaction(folder):
                print(jobs.stop(folder, jobs.read(folder), args.generation))
            return
        with jobs.transaction(directory):
            folder = mutate(directory, args)
        if combined:
            print(f"run: {folder.name}", file=sys.stderr, flush=True)
            return run_jobs(directory, folder, argparse.Namespace(command="run", context=None))


def mutate(directory, args):
    if args.command == "stats":
        states = sorted(directory.glob("*/state.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        groups = {}
        for path in states[:args.limit]:
            state = json.loads(path.read_text(encoding='utf-8'))
            for entry in state.get("role_models", []):
                key = (entry["role"], entry.get("provider", "codex"), entry["model"], entry["effort"])
                group = groups.setdefault(key, {"runs": 0, "fix": 0, "stop": 0,
                                                "fallback": 0, "durations": []})
                group["runs"] += 1
                for field, count in entry.items():
                    if field.endswith("_tokens") and type(count) is int:
                        group[field] = group.get(field, 0) + count
                if entry["decision"] in ("fix", "stop"):
                    group[entry["decision"]] += 1
                group["fallback"] += int(entry.get("fallback", False))
                if "elapsed_seconds" in entry:
                    group["durations"].append(entry["elapsed_seconds"])
        for (role, provider, model, effort), group in sorted(groups.items()):
            times = group.pop("durations")
            average = round(sum(times) / len(times), 2) if times else None
            print(json.dumps(dict(role=role, provider=provider, model=model, effort=effort,
                                  mean_seconds=average, **group)))
        return
    trees = {Path.cwd().resolve()}
    if args.command == "start":
        jobs.guard(directory, trees)
        folder, run = start(directory, args)
        if args.start_and_run:
            return folder
    else:
        folder = directory / args.run
        run = jobs.read(folder)
        trees.add(Path(run["worktree"]).resolve())
        jobs.guard(directory, trees, exclusive=args.command == "merge")
        # An active owner may have finished between the first read and guard.
        # No new reservation can enter while we hold the repository lock.
        run = jobs.read(folder)
        if args.command == "notify-decision":
            job = run.get("execution", {})
            require(job.get("status") == "blocked" and job.get("generation") == args.generation
                    and run.get("blocked_report") and not run.get("report_error") and not submodule_wait(run),
                    "対象の停止報告がありません。status で現在の状態を確認してください。")
            save_notice(save, folder, run, "stopped", ("role-blocked", args.generation),
                        speak=job.get("speak", True))
            return
        run.pop("execution", None)
        if args.command == "audit":
            audit(folder, run, Path(args.context).read_text(encoding='utf-8').strip() if args.context else "")
        if args.command == "merge":
            print(json.dumps(merge(folder, run, args), ensure_ascii=False, indent=2))
            return
        if args.command == "preview":
            print(json.dumps(publication_copy(folder, run, args), ensure_ascii=False, indent=2))
            return
        actions = {"update-submodule": update_submodule, "revise": revise, "record": record, "replan": replan,
                   "commit": commit, "publish": publish, "finalize": finalize}
        if args.command in actions:
            if "model_settings" not in run:
                run["model_settings"] = load_models(legacy=True)
            actions[args.command](folder, run, args)
    show(run | {"directory": str(folder)})


if __name__ == "__main__":
    if os.name == "nt":
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
