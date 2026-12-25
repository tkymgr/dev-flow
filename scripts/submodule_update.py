"""Guard the one supported gitlink. All paths are relative to the parent root."""

from contextlib import ExitStack, contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import unicodedata

from notifications import save_notice
from operations import executable, git, require, save

if os.name == "nt":
    import windows_checkout as win

PATH = ".agents/skills/dev-flow"
CHILD = Path(PATH)
SOURCE = Path(__file__).resolve().parents[1]


def raw(*args, cwd=CHILD, data=None, env=None):
    p = subprocess.run([executable("git"), "--no-replace-objects", "--no-optional-locks", *args], cwd=cwd, input=data,
                       capture_output=True, env=env)
    require(not p.returncode, p.stderr.decode(errors="replace") or str(args))
    return p.stdout


def entries(index=False, rev="HEAD", child=False, env=None):
    args = ["ls-files", "-s", "-z"] if index else ["ls-tree", "-rz", rev]
    if not child:
        args.extend(["--", PATH])
    result = {}
    for row in raw(*args, cwd=CHILD if child else ".", env=env).split(b"\0")[:-1]:
        info, name = row.split(b"\t", 1)
        mode, second, third = info.decode().split()
        require(not index or third == "0", f"未解決の index: {name!r}")
        result[os.fsdecode(name)] = (mode, second if index else third)
    return result


def link(**kwargs):
    item = entries(**kwargs).get(PATH)
    return item[1] if item and item[0] == "160000" else None


def ordinary(base, tree=None):
    old = link(rev=base)
    message = f"{PATH} の gitlink 変更には専用ランが必要です。"
    require(link(index=True) == old, message)
    if tree:
        require(link(rev=tree) == old, message)
    if old and (CHILD / ".git").exists():
        require(git("-C", PATH, "rev-parse", "HEAD") == old, message)
    elif old:
        require(CHILD.is_dir() and not any(CHILD.iterdir()), message)
    else:
        require(not (CHILD / ".git").exists(), message)


def origin(run):
    spec = run.get("submodule")
    if spec:
        require(spec["source"] == str(SOURCE) and spec["path"] == PATH
                and not SOURCE.is_relative_to(Path(run["worktree"]) / PATH),
                "更新対象外の開始時と同じ信頼済みスクリプトを使用してください。")


def layout(run):
    origin(run)
    require(not any(k in os.environ for k in (
        "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_REPLACE_REF_BASE")),
        "Git 管理領域の環境変数指定は使用できません。")
    root = CHILD.absolute()
    require(root.resolve(strict=True) == root and (root / ".git").is_file()
            and not (root / ".git").is_symlink(), f"{PATH} の初期化とリンクを確認してください。")
    for cwd in (".", CHILD):
        require(not raw("for-each-ref", "refs/replace/", cwd=cwd), "親子の Git 置換参照を確認してください。")
    modules = Path(".gitmodules")
    tracked = raw("show", "HEAD:.gitmodules", cwd=".")
    require(not modules.is_symlink() and not reparse(modules.lstat()), ".gitmodules のリンクを確認してください。")
    actual = modules.read_bytes()
    require(actual == tracked or (os.name == "nt" and b"\r" not in tracked
                                  and actual == tracked.replace(b"\n", b"\r\n")),
            ".gitmodules が変更されています。")
    rows = raw("config", "-z", "-f", ".gitmodules", "--get-regexp",
               r"^submodule\..*\.path$", cwd=".").split(b"\0")
    names = [os.fsdecode(row.split(b"\n", 1)[0])[10:-5] for row in rows
             if row.endswith(b"\n" + PATH.encode())]
    require(len(names) == 1 and all(re.fullmatch(r"[\w.-]+", part) and part not in (".", "..")
                                   for part in names[0].split("/")), "対象の登録が不正です。")
    parent = Path(git("rev-parse", "--absolute-git-dir"))
    common = Path(git("rev-parse", "--git-common-dir")).resolve()
    admin = parent / "modules" / names[0]
    require(admin.resolve(strict=True) == admin
            and Path(git("-C", PATH, "rev-parse", "--absolute-git-dir")) == admin
            and Path(git("-C", PATH, "rev-parse", "--path-format=absolute", "--git-common-dir")) == admin
            and Path(git("-C", PATH, "rev-parse", "--show-toplevel")) == root,
            "子の作業領域と Git 管理領域が一致しません。")
    if os.name == "nt":
        with ExitStack() as stack:
            for area in (root, parent, common, admin):
                win.pin_chain(stack, area)
            for path in (modules, root / ".git", admin / "HEAD", admin / "index", admin / "config"):
                require(not reparse(path.lstat()), f"管理領域の再解析ポイント: {path}")
    identity = [admin.stat().st_dev, admin.stat().st_ino, root.stat().st_dev, root.stat().st_ino]
    spec = run["submodule"]
    require(spec.setdefault("identity", identity) == identity, "開始時と異なる子の管理領域・作業領域です。")
    for directory in run["builder_write_dirs"]:
        extra = Path(directory).resolve(strict=True)
        for protected in (root, parent, common, admin):
            require(not (extra.is_relative_to(protected) or protected.is_relative_to(extra)),
                    "--builder-write-dir が保護領域と重複します。")
    require(not (admin / "info/attributes").exists() and not (admin / "info/sparse-checkout").exists()
            and not (admin / "config.worktree").exists(), "子の個別属性・sparse checkout・worktree 設定は非対応です。")
    for area in {parent, common, admin}:
        for name in ("HEAD", "index", "config", "objects", "refs", "logs", "logs/HEAD"):
            require((area / name).resolve() == area / name, f"管理領域のリンク: {area.name}/{name}")
        for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply",
                     "rebase-merge", "sequencer", "BISECT_LOG", "AUTO_MERGE"):
            require(not (area / name).exists(), f"Git 操作中: {name}")
        for lock in (*area.glob("*.lock"), *(area / "refs").rglob("*.lock")):
            raise RuntimeError(f"Git ロック: {lock.relative_to(area)}")
    return admin


def declare(args, dirs, base):
    if args.submodule_path is None and args.submodule_commit is None:
        return None
    target = args.submodule_commit
    require(args.submodule_path == PATH and target and re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", target),
            f"{PATH} と完全なコミット ID を指定してください。")
    old = link(rev=base)
    require(old and len(old) == len(target) and old == link(index=True), "親 gitlink が不正です。")
    spec = dict(path=PATH, old=old, target=target, source=str(SOURCE), status="pending")
    layout(dict(submodule=spec, worktree=str(Path.cwd()), builder_write_dirs=dirs))
    require(raw("cat-file", "-t", target).strip() == b"commit", "commit を指定してください。")
    manifest(old)
    manifest(target)
    return spec


def reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def windows_names(files):
    # Validate Git's slash-separated paths before converting any to a Windows path.
    aliases = {}
    for name in files:
        parent = ""
        for part in name.split("/"):
            key = unicodedata.normalize("NFD", part).casefold()
            require(part and not part.endswith((" ", ".")) and not re.search(r'[\x00-\x1f<>:"\\|?*]', part)
                    and not re.fullmatch(r"con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]",
                                         key.split(".")[0].rstrip())
                    and key != ".git" and not re.fullmatch(r"git~[0-9]+", key)
                    and aliases.setdefault((parent, key), part) == part,
                    f"Windows で使用できない名前または名前の衝突: {name!r}")
            parent += "/" + part


def manifest(oid):
    files = entries(child=True, rev=oid)
    if os.name == "nt":
        windows_names(files)
    for name, (mode, _) in files.items():
        require(mode in ("100644", "100755", "120000"), f"非対応の型: {name}")
    if files:
        names = b"".join(os.fsencode(name) + b"\0" for name in files)
        attrs = raw("check-attr", "--source=" + oid, "-z", "--stdin", "filter", data=names).split(b"\0")
        for name, value in zip(attrs[::3], attrs[2::3]):
            require(value in (b"unspecified", b"unset"), f"外部 filter: {name!r}")
    return files


def check_absent(root, names):
    for name in sorted(names):
        if os.name == "nt":
            with ExitStack() as stack:
                path = root
                try:
                    win.pin(stack, path)
                    for part in Path(name).parts[:-1]:
                        path /= part
                        win.pin(stack, path)
                    (root / name).lstat()
                except FileNotFoundError:
                    continue
                raise RuntimeError(f"不存在であるべき実ファイルのパスが残存: {name}")
        with ExitStack() as stack:
            try:
                fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                stack.callback(os.close, fd)
                parts = Path(name).parts
                for part in parts[:-1]:
                    fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    stack.callback(os.close, fd)
                os.lstat(parts[-1], dir_fd=fd)
            except FileNotFoundError:
                continue
            except OSError as error:
                raise RuntimeError(f"対象パスの不存在を確認できません: {name}: {error}") from error
            raise RuntimeError(f"不存在であるべき実ファイルのパスが残存: {name}")


def link_bytes(path):
    if os.name == "nt":
        return os.fsencode(os.readlink(path).replace("\\", "/"))
    return os.readlink(bytes(path))


def file_bytes(path, info):
    return win.read_bytes(path, info) if os.name == "nt" else path.read_bytes()


def physical(files, root=CHILD, env=None, *, absent=()):
    # Walk without following links, including ignored and deleted paths.
    check_absent(root, absent)
    remaining = set(files)

    def visit(directory):
        with ExitStack() as stack:
            if os.name == "nt":
                win.pin(stack, directory)
            inspect(directory)

    def inspect(directory):
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix()
            if name == ".git":
                continue
            info = path.lstat()
            mode = info.st_mode
            require(not reparse(info) or stat.S_ISLNK(mode), f"再解析ポイント: {name}")
            if stat.S_ISDIR(mode):
                visit(path)
                continue
            require(name in remaining, f"残存または未追跡: {name}")
            remaining.remove(name)
            kind, blob = files[name]
            if kind == "120000":
                target = raw("cat-file", "blob", blob)
                if os.name == "nt" and stat.S_ISREG(mode):
                    matches = (raw("config", "--bool", "--get", "core.symlinks", env=env).strip() == b"false"
                               and win.read_bytes(path, info) == target)
                else:
                    matches = stat.S_ISLNK(mode) and link_bytes(path) == target
            else:
                matches = (stat.S_ISREG(mode) and (os.name == "nt" or bool(mode & stat.S_IXUSR) == (kind == "100755"))
                           and file_bytes(path, info) == raw("cat-file", "--filters", "--path=" + name,
                                                              blob, cwd=root, env=env))
            require(matches, f"実ファイルの内容・型・モードが不一致: {name}")

    visit(root)
    require(not remaining, f"実ファイル欠落: {sorted(remaining)}")


def child_state(oid, env=None, *, other=None):
    head = raw("rev-parse", "HEAD", env=env).decode().strip()
    require(head == oid, f"子 HEAD={head} 期待={oid}")
    files = manifest(oid)
    actual = entries(index=True, child=True, env=env)
    require(files == actual, f"子 index 差異: {sorted(set(files.items()) ^ set(actual.items()))}")
    absent = entries(child=True, rev=other).keys() - files.keys() if other else ()
    physical(files, Path(env["GIT_WORK_TREE"]) if env else CHILD, env, absent=absent)


def verify(run, snapshot, stage="before"):
    spec = run["submodule"]
    layout(run)
    old = spec["target"] if run.get("revision_parent") else spec["old"]
    target = spec["target"]
    head = git("rev-parse", "HEAD")
    require(stage == "committed" or head == run["baseline"], f"親 HEAD={head}")
    require(git("branch", "--show-current") == run["branch"], "親ブランチが変わりました。")
    require(link(rev=head) == (target if stage == "committed" else old), f"親 HEAD gitlink={link()}")
    expected = {old} if stage == "before" else {old, target} if stage == "resume" else {target}
    require(link(index=True) in expected, f"親 index gitlink={link(index=True)}")
    child_state(target, other=spec["old"])
    candidate = snapshot(run["baseline"])
    require(link(rev=candidate) == target, f"候補 gitlink={link(rev=candidate)}")
    if stage in ("staged", "committed"):
        require(git("write-tree") == run["tree"] == candidate, "承認ツリーと親 index・実体が不一致です。")
    return candidate


class RecoveryRequired(RuntimeError):
    """Execution stopped at the guard for an unfinished update."""

    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def update_stop_key(spec):
    return ("submodule-update", spec["path"], spec["target"])


def gate(run, snapshot, stage="before"):
    spec = run.get("submodule")
    if not spec:
        return
    status = spec["status"]
    if status != "verified":
        if status in ("running", "recovery"):
            raise RecoveryRequired(recovery(run), status)
        raise RuntimeError(f"Planner 完了後に {PATH} の update-submodule 承認が必要です。")
    try:
        return verify(run, snapshot, stage)
    except (OSError, RuntimeError) as error:
        raise RuntimeError(f"{error}\n{recovery(run)}") from error


def probe(directory, expected):
    if os.name == "nt":
        return win.probe(directory, expected, ".flow-check-" + secrets.token_hex(16))
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(os.path.samestat(expected, os.fstat(fd)), f"親が変更されました: {directory}")
        name = ".flow-check-" + secrets.token_hex(16)
        stream = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
        try:
            move_exclusive(Path(name), Path(name + "-moved"), fd, fd)
            name += "-moved"
        finally:
            try:
                if os.path.samestat(os.lstat(name, dir_fd=fd), os.fstat(stream)):
                    os.unlink(name, dir_fd=fd)
            finally:
                os.close(stream)
    except OSError as error:
        raise RuntimeError(f"書込検査 {directory}: {error}") from error
    finally:
        os.close(fd)


def plan_paths(before, after):
    paths = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
    parents = {CHILD: CHILD.lstat()}
    device = parents[CHILD].st_dev
    aliases = {}
    for name in paths:
        path = CHILD
        for part in Path(name).parts:
            parent = path
            path /= part
            key = parent, unicodedata.normalize("NFD", part).casefold()
            require(aliases.setdefault(key, part) == part, f"名前の衝突: {name}")
            if path in parents:
                require(path != CHILD / name, f"型の衝突: {name}")
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                info = None
            if info:
                require(info.st_dev == device, f"別ファイルシステム: {name}")
                require(part in os.listdir(parent), f"名前の別名: {name}")
            if path != CHILD / name:
                require(not info or (stat.S_ISDIR(info.st_mode) and not reparse(info)), f"親の型・リンク衝突: {name}")
                parents[path] = info
            elif name in before:
                require(info and not getattr(info, "st_flags", 0) and info.st_nlink == 1
                        and (stat.S_ISLNK(info.st_mode) or os.access(path, os.W_OK)), f"書込制約: {name}")
            else:
                require(info is None, f"追加先の衝突: {name}")
    return paths, parents


def preflight(run, admin):
    spec = run["submodule"]
    old, new = spec["old"], spec["target"]
    require(git("rev-parse", "HEAD") == run["baseline"] and link() == link(index=True) == old,
            "親 HEAD または index が変更されました。")
    child_state(old)
    require(all(row.startswith(b"H ") for row in raw("ls-files", "-v", "-z").split(b"\0")[:-1]),
            "子 index の skip-worktree・assume-unchanged 等を確認してください。")
    require(not raw("status", "--porcelain", "--ignored", "-uall", "--ignore-submodules=none", cwd="."),
            "親の変更・未追跡・無視ファイルを退避してください。")
    before, after = manifest(old), manifest(new)
    paths, parents = plan_paths(before, after)
    directories = {admin, admin / "logs"} | {path for path, info in parents.items() if info}
    for name in ("HEAD", "index", "logs/HEAD"):
        item = admin / name
        if item.exists():
            info = item.lstat()
            require(stat.S_ISREG(info.st_mode) and not getattr(info, "st_flags", 0)
                    and info.st_nlink == 1 and os.access(item, os.W_OK), f"管理領域の書込制約: {name}")
    if sys.platform == "darwin":
        # A per-file deny-delete ACL can override a successful sibling probe.
        affected = [CHILD / p for p in paths if p in before]
        affected.extend(p for p in directories | {admin / "index", admin / "HEAD"} if p.exists())
        for item in affected:
            listing = subprocess.run(["/bin/ls", "-lde", item], capture_output=True)
            require(not listing.returncode and len(listing.stdout.splitlines()) == 1,
                    f"ACL を確認してください: {item}")
    for directory in directories:
        if directory.exists():
            require(not getattr(directory.stat(), "st_flags", 0), f"書込制約: {directory}")
            probe(directory, parents.get(directory) or directory.lstat())
    return paths, parents


def checkout(admin, spec, temporary):
    # Keep HEAD and index private until even a zero-exit checkout has been checked.
    work = Path(temporary) / "work"
    work.mkdir()
    env = dict(os.environ, GIT_DIR=temporary, GIT_WORK_TREE=str(work), GIT_NO_REPLACE_OBJECTS="1",
               GIT_OBJECT_DIRECTORY=str(admin / "objects"))
    temp = Path(temporary)
    (temp / "refs/heads").mkdir(parents=True)
    (temp / "objects").mkdir()
    (temp / "HEAD").write_text(spec["old"] + "\n")
    (temp / "config").write_bytes((admin / "config").read_bytes())
    (temp / "index").write_bytes((admin / "index").read_bytes())
    raw("checkout-index", "--all", "--index", cwd=work, env=env)
    child_state(spec["old"], env)
    p = subprocess.run([executable("git"), "-c", "core.hooksPath=/dev/null", "switch", "--no-recurse-submodules",
                        "--no-overwrite-ignore", "--detach", spec["target"]],
                       cwd=work, env=env, capture_output=True)
    spec.update(exit=p.returncode, stderr=p.stderr.decode(errors="replace"))
    require(not p.returncode, spec["stderr"] or "checkout failed")
    child_state(spec["target"], env, other=spec["old"])
    return (temp / "index").read_bytes()


def move_exclusive(source, destination, src_fd, dst_fd):
    # Never let a concurrent creation at the destination be replaced.
    if os.name == "nt":
        return win.move(source, destination)
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(source.name), os.fsencode(destination.name)
    if sys.platform == "darwin" and hasattr(libc, "renameatx_np"):
        result = libc.renameatx_np(src_fd, src, dst_fd, dst, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(src_fd, src, dst_fd, dst, 1)  # RENAME_NOREPLACE
    else:
        raise RuntimeError("上書き禁止の移動を利用できません。")
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


def identity(path, fd):
    info = path.lstat() if os.name == "nt" else os.lstat(path.name, dir_fd=fd)
    mode = info.st_mode
    if stat.S_ISLNK(mode):
        content = link_bytes(path) if os.name == "nt" else os.readlink(path.name, dir_fd=fd)
    elif os.name == "nt":
        require(stat.S_ISREG(mode) and not reparse(info), f"非対応の型: {path}")
        content = hashlib.sha256(win.read_bytes(path, info)).digest()
    else:
        require(stat.S_ISREG(mode), f"非対応の型: {path}")
        with os.fdopen(os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), "rb") as stream:
            require(os.path.samestat(info, os.fstat(stream.fileno())), f"検査中に変更: {path}")
            content = hashlib.sha256(stream.read()).digest()
    return info.st_dev, info.st_ino, mode, info.st_mtime_ns, content


def pin_directories(stack, parents, work, backup, before, after):
    # Keep every rename relative to open directories, even across a concurrent rename.
    fds = {}

    def pin(path, expected=None, create=False):
        if os.name == "nt":
            if create:
                path.mkdir()
            fds[path] = win.pin(stack, path, expected)
            return
        parent = fds.get(path.parent)
        part = path.name if parent is not None else path
        if create:
            os.mkdir(part, dir_fd=parent)
        fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        stack.callback(os.close, fd)
        if expected:
            require(os.path.samestat(expected, os.fstat(fd)), f"親が変更されました: {path}")
        fds[path] = fd

    for root, names in ((work, after), (backup, before)):
        pin(root)
        for name in sorted(names):
            directory = root
            for part in Path(name).parts[:-1]:
                directory /= part
                if directory not in fds:
                    pin(directory, create=root == backup)
    for directory, info in parents.items():
        if info:
            pin(directory, info)
    for directory, info in parents.items():
        if not info:
            if os.name == "nt":
                # mkdir is exclusive. The parent is pinned without FILE_SHARE_DELETE.
                pin(directory, create=True)
                probe(directory, fds[directory])
                continue
            # Pin a private empty directory before publishing it exclusively.
            private = backup / (".flow-dir-" + secrets.token_hex(16))
            pin(private, create=True)
            probe(private, os.fstat(fds[private]))
            move_exclusive(private, directory, fds[backup], fds[directory.parent])
            fds[directory] = fds.pop(private)
    return fds


@contextmanager
def index_lock(lock):
    if os.name == "nt":
        with win.index_lock(lock) as stream:
            yield stream
        return
    with lock.open("xb") as stream:
        try:
            yield stream
        finally:
            if lock.exists() and os.path.samestat(lock.lstat(), os.fstat(stream.fileno())):
                lock.unlink()


def install(admin, spec, index, original, work, backup, parents):
    old, new = manifest(spec["old"]), manifest(spec["target"])
    before = set(spec["paths"]) & old.keys()
    after = set(spec["paths"]) & new.keys()
    for name in old.keys() & new.keys():
        if old[name] == new[name] and old[name][0] != "120000":
            require((CHILD / name).read_bytes() == (work / name).read_bytes(),
                    f"属性変換により無変更の実体が異なります: {name}")
    lock = admin / "index.lock"
    with ExitStack() as stack:
        if os.name == "nt":
            for root in (CHILD, work, backup, admin):
                win.pin_chain(stack, root)
        with index_lock(lock) as stream:
            stream.write(index)
            stream.flush()
            child_state(spec["old"])
            require((admin / "index").read_bytes() == original
                    and (admin / "HEAD").read_text() == spec["reference"], "子の管理情報が変更されました。")
            fds = pin_directories(stack, parents, work, backup, before, after)

            def fingerprint(root, name):
                path = root / name
                return identity(path, fds[path.parent])

            def move(source, destination):
                move_exclusive(source, destination, fds[source.parent], fds[destination.parent])

            saved = {name: fingerprint(CHILD, name) for name in before}
            incoming = {name: fingerprint(work, name) for name in after}
            child_state(spec["old"])
            require((admin / "index").read_bytes() == original
                    and (admin / "HEAD").read_text() == spec["reference"], "子の管理情報が変更されました。")
            for name in sorted(before):
                move(CHILD / name, backup / name)
                require(fingerprint(backup, name) == saved[name], f"退避中に変更: {name}")
            for name in sorted(after):
                move(work / name, CHILD / name)
                require(fingerprint(CHILD, name) == incoming[name], f"反映中に変更: {name}")
            for directory in parents:
                pinned = fds[directory] if os.name == "nt" else os.fstat(fds[directory])
                require(os.path.samestat(directory.lstat(), pinned), f"親が変更されました: {directory}")
            physical(new, absent=old.keys() - new.keys())
            for name in before:
                require(fingerprint(backup, name) == saved[name], f"退避後に変更: {name}")
            require((admin / "index").read_bytes() == original
                    and (admin / "HEAD").read_text() == spec["reference"], "子の管理情報が変更されました。")
            git("--no-replace-objects", "-C", PATH, "update-ref", "--no-deref", "HEAD", spec["target"], spec["old"])
            require(os.path.samestat(lock.lstat(), os.fstat(stream.fileno())), "子 index.lock が変更されました。")
            if os.name == "nt":
                win.publish_index(stream, admin / "index")
            else:
                lock.replace(admin / "index")


def check_original(admin, spec, folder):
    require((admin / "HEAD").read_text() == spec["reference"], "旧 HEAD 参照を確認してください。")
    require(spec.get("backup") and spec.get("index_digest"), "旧 index 記録がありません。")
    backup = folder / spec["backup"]
    original = (backup / "index").read_bytes()
    require(hashlib.sha256(original).hexdigest() == spec["index_digest"]
            and (admin / "index").read_bytes() == original, "子 index が旧 index 記録と異なります。")
    require(link() == link(index=True) == spec["old"], "親 gitlink が変更されました。")
    child_state(spec["old"], other=spec["target"])
    for name in (backup / "absent-dirs").read_bytes().split(b"\0"):
        if not name:
            continue
        path = CHILD / os.fsdecode(name)
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise RuntimeError(f"更新前になかったパスが残存: {path.relative_to(CHILD)}。"
                           "並行作成の有無を所有者と確認し、削除せず作業領域外へ退避してください。")


def recovery(run):
    spec = run["submodule"]
    state = ""
    verified = spec["status"] == "verified"
    try:
        layout(run)
        state = (f"親 HEAD/index gitlink={link()}/{link(index=True)} 子 HEAD="
                 + git("-C", PATH, "rev-parse", "HEAD") + "\n"
                 + raw("status", "--short", "--ignored").decode(errors="replace"))
        expected, other = ("target", "old") if verified else ("old", "target")
        child_state(spec[expected], other=spec[other])
    except (RuntimeError, OSError) as error:
        state += "\n" + str(error)
    instruction = ("指定版と工程に応じた親 gitlink を確認し、停止した工程で再照合してください。"
                   if verified else "記録した旧参照と旧版へ手動復旧後、同じ update-submodule で再照合してください。")
    if spec.get("backup"):
        state += f"\nラン内の退避先={spec['backup']}（index、files/、absent-dirs）。退避内容も保存してください。"
    return (f"{PATH} 旧={spec['old']} 指定={spec['target']} {state}\n"
            "並行作成物は所有者を確認し、削除せず作業領域外へ退避してください。"
            "親子の作業ファイル（無視項目含む）と index・HEAD を別場所に保存し、競合を解消してください。"
            + instruction)


def update(folder, run, args, snapshot):
    spec = run.get("submodule")
    require(spec and run["phase"] == "builder" and args.path == PATH and args.approve == spec["target"],
            "工程・対象・承認 ID を確認してください。")
    if spec["status"] == "verified":
        gate(run, snapshot)
        return
    saving = False
    try:
        admin = layout(run)
        original = (admin / "index").read_bytes()
        paths, parents = preflight(run, admin)
        reference = (admin / "HEAD").read_text()
        if spec["status"] in ("running", "recovery"):
            check_original(admin, spec, folder)
            spec.update(status="restored")
            save(folder, run)
            return
        require((admin / "index").read_bytes() == original, "検査中に子 index が変更されました。")
        backup = Path(tempfile.mkdtemp(prefix="submodule-", dir=folder)).resolve()
        (backup / "files").mkdir()
        (backup / "index").write_bytes(original)
        # Only the first absent directory in each branch needs to be checked.
        absent = [os.fsencode(path.relative_to(CHILD)) for path, info in parents.items()
                  if info is None and parents[path.parent] is not None]
        (backup / "absent-dirs").write_bytes(b"\0".join(absent))
        require(backup.stat().st_dev == CHILD.stat().st_dev, "退避先が別ファイルシステムです。")
        require(git("-C", PATH, "rev-parse", "HEAD") == spec["old"], "子 HEAD が変更されました。")
        spec.update(status="running", reference=reference, paths=paths, backup=backup.name,
                    index_digest=hashlib.sha256(original).hexdigest(),
                    old_tree=git("--no-replace-objects", "-C", PATH, "rev-parse", spec["old"] + "^{tree}"))
        saving = True
        save(folder, run)
        saving = False
        if spec["old"] != spec["target"]:
            with tempfile.TemporaryDirectory(prefix="flow-checkout-", dir=backup) as temp:
                layout(run)
                child_state(spec["old"])
                index = checkout(admin, spec, temp)
                layout(run)
                require(link() == link(index=True) == spec["old"], "親 gitlink が変更されました。")
                install(admin, spec, index, original, Path(temp) / "work", backup / "files", parents)
        verify(run, snapshot)
    except (RuntimeError, OSError) as error:
        if spec["status"] == "running":
            spec.update(status="recovery")
            try:
                admin = layout(run)
                check_original(admin, spec, folder)
                spec.update(status="restored")
            except (RuntimeError, OSError) as mismatch:
                error = RuntimeError(f"{error}\n復旧確認: {mismatch}")
            kind = "stopped" if not saving and spec["status"] == "recovery" else None
            save_notice(save, folder, run, kind, update_stop_key(spec))
        raise RuntimeError(f"{error}\n{recovery(run)}") from error
    spec.update(status="verified")
    save(folder, run)
