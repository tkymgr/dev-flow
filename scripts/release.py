"""Preview or create a lightweight tag and a GitHub Release for a fixed commit."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from operations import executable, command, git, require


def project_version(commit, project):
    if not project:
        projects = [name for name in git("ls-tree", "--name-only", commit).splitlines()
                    if name.endswith(".xcodeproj")]
        require(len(projects) == 1, "対象の --project または --tag と --title を指定してください。")
        project = projects[0]
    content = git("show", f"{commit}:{project.rstrip('/')}/project.pbxproj")

    def setting(key, pattern):
        values = set(re.findall(rf"^\s*{key}\s*=\s*([^;]+);", content, re.M))
        require(len(values) == 1, f"{key} を一意に確定できません。")
        value = values.pop().strip().strip('"')
        require(re.fullmatch(pattern, value), f"{key} の形式を確認してください。")
        return value

    return setting("MARKETING_VERSION", r"\d+\.\d+\.\d+"), setting("CURRENT_PROJECT_VERSION", r"\d+")


def remote_tags(remote):
    tags = {}
    for line in git("ls-remote", "--tags", remote).splitlines():
        oid, ref = line.split()
        name = ref.removeprefix("refs/tags/")
        if name.endswith("^{}"):
            tags[name[:-3]] = oid
        else:
            tags.setdefault(name, oid)
    return tags


def api(repo, endpoint, *args):
    url = urlsplit(repo)
    return json.loads(command("gh", "api", "--hostname", url.hostname,
                              f"repos{url.path}/{endpoint}", *args))


def releases(repo):
    pages = api(repo, "releases?per_page=100", "--paginate", "--slurp")
    return [item for page in pages for item in page]


def previous_release(history, tags, commit, exclude=None):
    candidates = {}
    for release in history:
        name = release["tag_name"]
        if name != exclude and not release["draft"] and not release["prerelease"] and name in tags:
            candidates.setdefault(tags[name], name)
    if candidates:
        for sha in git("rev-list", "--topo-order", commit).splitlines():
            if sha in candidates:
                return candidates[sha]
    return None


def release(args):
    remote = args.remote
    urls = git("remote", "get-url", "--push", "--all", remote).splitlines()
    require(len(urls) == 1, "公開先を一意に指定してください。")
    repo = json.loads(command("gh", "repo", "view", urls[0], "--json", "url,defaultBranchRef"))
    url = repo["url"]
    branch = repo["defaultBranchRef"]["name"]
    tip = git("ls-remote", "--heads", urls[0], f"refs/heads/{branch}").split()
    require(len(tip) == 2, "既定ブランチが見つかりません。")
    commit = args.target or tip[0]
    require(re.fullmatch("[a-f0-9]{40}", commit), "対象は完全なコミット SHA で指定してください。")
    if args.approve:
        require(args.approve == commit, "承認されたコミットと対象が異なります。")
    if subprocess.run([executable("git"), "merge-base", "--is-ancestor", commit, tip[0]],
                      stderr=subprocess.DEVNULL).returncode:
        raise ValueError("既定ブランチの履歴に対象を確認できません。最新履歴を fetch して確認してください。")
    tags = remote_tags(urls[0])
    history = releases(url)
    previous = previous_release(history, tags, commit)
    tag, title = args.tag, args.title
    if not tag or (not args.tag_only and not title):
        version, build = project_version(commit, args.project)
        if not tag:
            version_build = f"{version}.{build}"
            if tags.get(version_build) == commit:
                tag = version_build
            elif tags.get(version) == commit:
                tag = version
            elif any(re.fullmatch(re.escape(version) + r"\.\d+", name) for name in tags):
                tag = version_build
            else:
                require(previous and re.fullmatch(r"\d+\.\d+\.\d+(?:\.\d+)?", previous),
                        "過去の命名形式を特定できません。--tag を指定してください。")
                tag = version_build if previous.count(".") == 3 else version
        title = title or f"ver {version}"
    require(not tag.startswith("-"), "タグ名を確認してください。")
    ref = f"refs/tags/{tag}"
    git("check-ref-format", ref)
    result = dict(repository=url, branch=branch, commit=commit, tag=tag,
                  tag_commit=tags.get(tag), mode="tag" if args.tag_only else "release")
    existing = next((item for item in history if item["tag_name"] == tag), None)
    if previous == tag and tags.get(tag) == commit:
        previous = previous_release(history, tags, commit, exclude=tag)
    if not args.tag_only:
        result.update(title=title, previous=previous)
    if tag in tags and tags[tag] != commit:
        result.update(status="conflict", reason="同名タグが別のコミットに存在します。")
        require(not args.approve, result["reason"])
        return result
    local = git("tag", "--list", tag)
    if local:
        require(git("rev-parse", f"{ref}^{{commit}}") == commit, "ローカルの同名タグが別コミットを指しています。")
    if existing:
        require(tag in tags, "既存 Release のタグを確認できません。")
        result.update(status="exists", release_url=existing["html_url"], title=existing["name"],
                      draft=existing["draft"], prerelease=existing["prerelease"])
        return result
    if not args.tag_only:
        fields = ["-f", f"tag_name={tag}", "-f", f"target_commitish={commit}"]
        if previous:
            fields.extend(["-f", f"previous_tag_name={previous}"])
        notes = api(url, "releases/generate-notes", *fields)["body"]
        if args.intro_file:
            notes = Path(args.intro_file).read_text(encoding='utf-8').strip() + "\n\n" + notes
        result["notes"] = notes
    if not args.approve:
        result["status"] = "preview"
        return result
    if tag not in tags:
        source = ref if local else commit
        git("push", "--", urls[0], f"{source}:{ref}")
    require(remote_tags(urls[0]).get(tag) == commit, "公開先のタグが対象コミットと一致しません。")
    if not local:
        git("fetch", "--no-tags", "--", urls[0], f"{ref}:{ref}")
    require(git("rev-parse", f"{ref}^{{commit}}") == commit, "ローカルタグを確認してください。")
    result.update(tag_commit=commit, status="tagged")
    if args.tag_only:
        return result
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "notes.md"
        path.write_text(notes, encoding="utf-8")
        command("gh", "release", "create", tag, "--repo", url, "--verify-tag",
                "--target", commit, "--title", title, "--notes-file", str(path))
    created = json.loads(command("gh", "release", "view", tag, "--repo", url,
                                 "--json", "tagName,name,url,isDraft,isPrerelease"))
    require(created["tagName"] == tag and created["name"] == title and
            not created["isDraft"] and not created["isPrerelease"] and remote_tags(urls[0]).get(tag) == commit,
            "公開結果を確認してください。")
    result.update(status="published", release_url=created["url"])
    return result


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--remote", default="origin")
    root.add_argument("--target", help="Full SHA, defaults to the remote default branch tip.")
    root.add_argument("--project", help="Repository-relative .xcodeproj path.")
    root.add_argument("--tag")
    root.add_argument("--title")
    root.add_argument("--intro-file")
    root.add_argument("--tag-only", action="store_true")
    root.add_argument("--approve", metavar="COMMIT", help="Explicitly authorize creation for this SHA.")
    return root


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(release(parser().parse_args()), indent=2, ensure_ascii=False))
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
