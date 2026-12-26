"""Merge a published run and reconcile its local and remote refs."""

import json
from pathlib import Path
from urllib.parse import urlsplit

from artifact_review import merge_blockers
from notifications import operation, save_notice
from operations import command, git, require, save


def blockers(pr):
    if pr["state"] == "MERGED":
        return []
    reasons = []
    if pr["state"] != "OPEN" or pr["isDraft"]:
        reasons.append("PR が公開中の通常 PR ではありません")
    if pr["reviewDecision"] not in ("", None, "APPROVED"):
        reasons.append(f"レビュー {pr['reviewDecision']}")
    if pr["mergeable"] != "MERGEABLE" or pr["mergeStateStatus"] != "CLEAN":
        reasons.append(f"マージ状態 {pr['mergeable']} / {pr['mergeStateStatus']}")
    for check in pr["statusCheckRollup"] or []:
        if check.get("__typename") == "CheckRun":
            if check.get("status") == "COMPLETED" and check.get("conclusion") in ("SUCCESS", "NEUTRAL", "SKIPPED"):
                continue
        elif check.get("state") == "SUCCESS":
            continue
        reasons.append(f"CI {check.get('name') or check.get('context')} "
                       f"{check.get('conclusion') or check.get('state') or check.get('status')}")
    return reasons


def inspect_pr(run):
    require(run["phase"] in ("published", "merging", "merged", "merge-complete"),
            "公開済みのランを指定してください。")
    repository = run["repository"].rstrip("/")
    require(run["pr_url"].startswith(repository + "/pull/"), "PR の公開先が一致しません。")
    pr = json.loads(command("gh", "pr", "view", run["pr_url"], "--json",
                            "url,state,isDraft,headRefName,headRefOid,baseRefName,isCrossRepository,"
                            "reviewDecision,mergeable,mergeStateStatus,statusCheckRollup,mergeCommit"))
    require(pr["url"] == run["pr_url"] and not pr["isCrossRepository"]
            and pr["headRefName"] == run["branch"] and pr["baseRefName"] == run["base"]
            and pr["headRefOid"] == run["commit"], "PR の対象、ブランチまたは公開コミットが変わりました。")
    return pr


def local_tip(branch):
    ref = "refs/heads/" + branch
    refs = git("for-each-ref", "--format=%(refname) %(objectname)", ref)
    return dict(line.split() for line in refs.splitlines()).get(ref)


def checkout(branch):
    for entry in git("worktree", "list", "--porcelain", "-z").split("\0\0"):
        fields = entry.split("\0")
        if f"branch refs/heads/{branch}" in fields:
            return fields[0].removeprefix("worktree ")
    return None


def require_clean(path):
    require(not git("--no-optional-locks", "-C", path, "status", "--porcelain", "--ignore-submodules=none"),
            f"未コミットの変更があります。{path}")


def cleanup(run, remote):
    branch, base, commit = run["branch"], run["base"], run["commit"]
    require(local_tip(branch) in (None, commit), "ローカルの作業ブランチが更新されています。")
    worktree = checkout(branch)
    if worktree:
        require(Path(worktree).resolve() == Path(run["worktree"]).resolve(), "作業ツリーが変更されています。")
        require_clean(worktree)
    base_path = checkout(base)
    if base_path:
        require_clean(base_path)
    tracking = f"refs/remotes/{remote}/{base}"
    git("fetch", "--no-tags", "--", remote, f"refs/heads/{base}:{tracking}")
    target = git("rev-parse", tracking)
    git("merge-base", "--is-ancestor", run["merge_commit"], target)
    previous = local_tip(base)
    require(previous, "ローカルにベースブランチがありません。")
    git("merge-base", "--is-ancestor", previous, target)
    if not base_path and worktree and Path(worktree, ".git").is_dir():
        git("-C", worktree, "switch", base)
        base_path = worktree
        worktree = None
    if base_path:
        require(git("-C", base_path, "branch", "--show-current") == base, "ベースの作業ツリーが変わりました。")
        git("-C", base_path, "merge", "--ff-only", target)
    elif previous != target:
        git("update-ref", f"refs/heads/{base}", target, previous)
    require(local_tip(base) == target, "ベースブランチの更新を確認できません。")
    ref = f"refs/heads/{branch}"
    remote_ref = git("ls-remote", "--heads", remote, ref)
    if remote_ref:
        require(remote_ref.split() == [commit, ref], "リモートの作業ブランチが更新されています。")
        git("push", f"--force-with-lease={ref}:{commit}", "--", remote, f":{ref}")
    if worktree:
        require_clean(worktree)
        require(git("-C", worktree, "rev-parse", "HEAD") == commit, "作業ツリーの HEAD が変わりました。")
        git("-C", worktree, "switch", "--detach", commit)
    if local_tip(branch):
        require(not checkout(branch), "別の作業ツリーがブランチを使用中です。")
        git("update-ref", "-d", ref, commit)
    require(not local_tip(branch) and not git("ls-remote", "--heads", remote, ref),
            "作業ブランチの削除を確認できません。")
    run.update(phase="merge-complete", base_commit=target)


def merge(folder, run, args):
    if not args.check:
        require(args.approve == run.get("commit"), "公開済みコミットの承認が必要です。")
    pr = inspect_pr(run)
    reasons = blockers(pr)
    if pr["state"] != "MERGED":
        reasons.extend(merge_blockers(folder, run))
    if args.check:
        return {"pr": pr, "blockers": reasons, "phase": run["phase"], "id": run["id"]}
    if run["phase"] == "merge-complete":
        return run
    require(not reasons, " / ".join(reasons))
    require(run["branch"] != run["base"] and run["branch"] not in ("main", "master"),
            "保護対象ブランチです。")
    remote = run.get("remote", "origin")
    push_url = git("remote", "get-url", "--push", "--all", remote)
    require(len(push_url.splitlines()) == 1, "公開先 remote を一意に特定できません。")
    for url in {push_url, git("remote", "get-url", remote)}:
        actual = json.loads(command("gh", "repo", "view", url, "--json", "url"))
        require(actual["url"] == run["repository"], "リポジトリが公開先と一致しません。")
    notification_key = ("merge-operation", run["commit"])
    if pr["state"] != "MERGED":
        require(run["phase"] in ("published", "merging"), "GitHub のマージ状態を再確認してください。")
        repo = urlsplit(run["repository"])
        number = pr["url"].rsplit("/", 1)[1]
        require(number.isdecimal(), "PR 番号が不正です。")
        method = args.method or run.get("merge_method", "squash")
        run.update(phase="merging", merge_method=method)
        save(folder, run)
        with operation(run["id"], folder, notification_key):
            command("gh", "api", "--hostname", repo.hostname, "--method", "PUT",
                    f"repos{repo.path}/pulls/{number}/merge", "-f", f"sha={run['commit']}",
                    "-f", f"merge_method={method}")
            pr = inspect_pr(run)
    with operation(run["id"], folder, notification_key) as persist:
        require(pr["state"] == "MERGED" and pr["mergeCommit"], "GitHub のマージ完了を確認できません。")
        run.update(phase="merged", merge_commit=pr["mergeCommit"]["oid"])
        persist(save, folder, run)
        if not args.merge_only:
            cleanup(run, remote)
            persist(save_notice, save, folder, run, "cleanup-complete", (run["commit"],))
    return run
