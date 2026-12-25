"""Real local parent, child, CLI and execution leases. Only role replies are canned."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_background as fixture
from submodule_update import PATH


@unittest.skipIf(sys.platform == "win32", "POSIX fixtures")
class Update(unittest.TestCase):
    cli = fixture.Background.cli
    data = fixture.Background.data
    git = fixture.Background.git
    state = fixture.Background.state
    background = fixture.Background.background
    spawn = fixture.Background.spawn
    enable_pushcut = fixture.Background.enable_pushcut
    events = fixture.Background.events
    iphone_notifications = fixture.Background.iphone_notifications

    def setUp(self):
        fixture.Background.setUp(self)
        self.env.update(TMPDIR=str(self.root), GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        self.child = self.repo / PATH
        source = self.root / "origin"
        self.git("init", "-qb", "main", str(source))
        (source / "old").write_text("delete")
        (source / "script").write_text("old")
        (source / ".gitignore").write_text("ignored\n")
        scripts = source / "scripts"
        scripts.mkdir()
        (scripts / "change").write_text("old")
        (scripts / "unchanged").write_text("keep\n")
        self.old = self.checkin(source)
        (scripts / "change").write_text("new")
        self.nested = self.checkin(source)
        (source / "old").unlink()
        (source / "script").write_text("new")
        (source / "script").chmod(0o755)
        (source / "link").symlink_to("script")
        (source / "added").write_text("new")
        self.new = self.checkin(source)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), PATH)
        self.git("-C", PATH, "switch", "-q", "--detach", self.old)
        self.checkin(self.repo)
        self.start = ["start", "--text", "更新", "--branch", "upgrade", "--submodule-path", PATH,
                      "--submodule-commit"]

    def checkin(self, path):
        self.git("-C", str(path), "add", "-A")
        self.git("-C", str(path), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "test")
        return self.git("-C", str(path), "rev-parse", "HEAD")

    def begin(self, target=None):
        self.id = self.data(*self.start, target or self.new)["id"]
        self.folder = self.directory / self.id
        self.apply = ["update-submodule", self.id, "--path", PATH, "--approve", target or self.new]
        for _ in range(2):
            self.cli("run-role", self.id)

    def assert_old(self):
        self.assertEqual(self.git("-C", PATH, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.git("-C", PATH, "write-tree"), self.git("-C", PATH, "rev-parse", self.old+"^{tree}"))
        self.assertEqual((self.child / "old").read_text(), "delete")

    def test_success(self):
        self.enable_pushcut()
        self.begin()
        self.cli("run", self.id, "--foreground", fail=True)
        self.cli("update-submodule", self.id, "--path", PATH, "--approve", self.old, fail=True)
        if sys.platform == "darwin":
            self.assertEqual(self.iphone_notifications(), ["FlowStopped"])
        self.cli(*self.apply)
        self.cli(*self.apply)
        self.assertIn(self.old, self.git("ls-files", "-s", PATH))
        self.assertFalse((self.child / "old").exists())
        self.assertEqual(os.readlink(self.child / "link"), "script")
        self.assertTrue(os.access(self.child / "script", os.X_OK))
        run = self.data("run", self.id, "--foreground")
        self.assertIn(self.new, self.git("ls-tree", run["tree"], PATH))
        msg = self.root / "message"
        msg.write_text("upgrade")
        self.cli("commit", self.id, "--approve", run["tree"], "--message", str(msg))
        self.assertIn(self.new, self.git("ls-tree", "HEAD", PATH))
        if sys.platform == "darwin":
            self.assertEqual(self.iphone_notifications(), ["FlowStopped", "FlowApproval", "FlowApproval"])

    def test_permission(self):
        self.begin()
        self.child.chmod(0o555)
        try:
            error = self.cli(*self.apply, fail=True)
            self.assertIn("Permission denied", error)
        finally:
            self.child.chmod(0o755)
        self.assert_old()

    def inject(self, fault):
        wrapper = self.root / "git"
        wrapper.write_text("#!" + sys.executable + "\n" + f"""
import os, subprocess, sys
from pathlib import Path
git = {shutil.which("git")!r}
if "switch" in sys.argv and "GIT_WORK_TREE" in os.environ:
    target = sys.argv[-1]
    subprocess.check_call([git, "read-tree", target])
    subprocess.check_call([git, "update-ref", "HEAD", target])
    assert subprocess.check_output([git, "rev-parse", "HEAD"]).decode().strip() == target
    {fault}
    print("unlink: Operation not permitted", file=sys.stderr)
    sys.exit(0)
os.execv(git, [git, *sys.argv[1:]])
""")
        wrapper.chmod(0o700)

    def test_zero_exit(self):
        self.enable_pushcut()
        self.begin()
        self.inject("pass")
        self.cli(*self.apply, fail=True)
        spec = self.state()["submodule"]
        self.assertEqual(spec["status"], "restored")
        self.assertEqual(spec["exit"], 0)
        self.assertIn("unlink", spec["stderr"])
        self.assert_old()
        self.cli("run-role", self.id, fail=True)
        self.assertFalse((self.root / "builder.input").exists())
        if sys.platform == "darwin":
            self.assertEqual(self.iphone_notifications(), ["FlowStopped"])
            self.assertEqual(fixture.Background.sounds(self), ["Sosumi"])

    def test_concurrent_edit(self):
        self.enable_pushcut()
        self.begin()
        self.inject(f'Path({str(self.child / "script")!r}).write_text("new")')
        self.cli(*self.apply, fail=True)
        self.assertEqual(self.state()["submodule"]["status"], "recovery")
        self.cli(*self.apply, fail=True)
        for args in [("run", self.id, "--foreground"), ("run-role", self.id)]:
            self.assertIn("手動復旧", self.cli(*args, fail=True))
            self.assertEqual(self.state()["execution"]["status"], "failed")
            self.assertEqual(self.state()["submodule"]["status"], "recovery")
        self.assertEqual((self.child / "script").read_text(), "new")
        self.assert_old()
        if sys.platform == "darwin":
            self.assertEqual(fixture.Background.sounds(self), ["Sosumi", "Sosumi"])
            self.assertEqual(self.iphone_notifications(), ["FlowStopped", "FlowStopped"])

        # A different failure before the recovery guard still needs a notification.
        self.git("branch", "-m", "other-branch")
        self.assertIn("Check out the run branch", self.cli("run-role", self.id, fail=True))
        if sys.platform == "darwin":
            self.assertEqual(self.iphone_notifications(), ["FlowStopped"] * 3)

    def assert_recovery_stop(self, args, status, notify=False):
        event_count = len(self.events())
        self.assertIn("手動復旧", self.cli(*args, fail=True))
        run = self.state()
        self.assertEqual(run["execution"]["status"], "failed")
        self.assertEqual(run["submodule"]["status"], status)
        self.assertFalse((self.root / "builder.input").exists())
        if sys.platform == "darwin":
            if not notify:
                self.assertEqual(len(self.events()), event_count)
                return
            mac, speech = [event for event in self.events()[event_count:] if event["tool"] != "pushcut"]
            self.assertEqual((mac["tool"], mac["argv"][-1], mac["status"]), ("osascript", "Sosumi", "failed"))
            self.assertEqual(speech["tool"], "say")

    def test_legacy_recovery_does_not_notify_after_configuration(self):
        self.begin()
        run = self.state()
        run.pop("pushcut_notices", None)
        run["submodule"]["status"] = "recovery"
        (self.folder / "state.json").write_text(json.dumps(run))
        self.assertEqual(self.iphone_notifications(), [])
        self.enable_pushcut()
        for args in [("run", self.id, "--foreground"), ("run-role", self.id)]:
            self.assert_recovery_stop(args, "recovery")
            self.assertEqual(self.iphone_notifications(), [])
            self.assertNotIn("pushcut_notices", self.state())

        self.git("branch", "-m", "other-branch")
        for _ in range(2):
            self.assertIn("Check out the run branch", self.cli("run-role", self.id, fail=True))
            if sys.platform == "darwin":
                self.assertEqual(self.iphone_notifications(), ["FlowStopped"])

    def test_interrupted_update_notifies_once_at_guard(self):
        self.begin()
        self.enable_pushcut()
        self.inject("os.kill(os.getppid(), 9)")
        self.cli(*self.apply, fail=True)
        self.assertEqual(self.state()["submodule"]["status"], "running")
        self.assertEqual(self.iphone_notifications(), [])
        for args in [("run", self.id, "--foreground"), ("run-role", self.id)]:
            self.assert_recovery_stop(args, "running", notify=args[0] == "run")
            if sys.platform == "darwin":
                self.assertEqual(self.iphone_notifications(), ["FlowStopped"])

    def test_replace_ref(self):
        self.begin()
        self.cli(*self.apply)
        blob = self.git("-C", PATH, "rev-parse", "HEAD:script")
        other = self.git("-C", PATH, "rev-parse", self.old + ":script")
        self.git("-C", PATH, "replace", blob, other)
        (self.child / "script").write_text("old")
        self.assertEqual(self.git("-C", PATH, "cat-file", "--filters", "--path=script", blob), "old")
        self.assertIn("置換参照", self.cli("run-role", self.id, fail=True))
        self.assertEqual(self.state()["phase"], "builder")

    def fail_at_move(self, edit, target=None):
        self.begin(target)
        driver = self.root / "race.py"
        driver.write_text(f"""
import sys
sys.path.insert(0, {str(self.flow.parent)!r})
import flow, submodule_update as m
move = m.move_exclusive
def concurrent(source, destination, *fds):
    if source.name.startswith(".flow-check-"):
        return move(source, destination, *fds)
    assert (m.CHILD / ".git").is_file()
    assert (m.Path(m.git("-C", m.PATH, "rev-parse", "--absolute-git-dir")) / "index.lock").exists()
    {edit}
    move(source, destination, *fds)
m.move_exclusive = concurrent
flow.main()
""")
        with patch.object(self, "flow", driver):
            return self.cli(*self.apply, fail=True)

    def race(self, edit, target=None):
        error = self.fail_at_move(edit, target)
        spec = self.state()["submodule"]
        self.assertEqual(spec["status"], "recovery", error)
        self.assertIn(spec["backup"], error)
        self.assertEqual(self.git("-C", PATH, "rev-parse", "HEAD"), self.old)
        return self.folder / spec["backup"] / "files"

    def test_edit_at_move(self):
        backup = self.race('if source == m.CHILD / "script": source.write_text("parallel")')
        self.assertEqual((backup / "script").read_text(), "parallel")

    def test_create_at_move(self):
        backup = self.race('if destination == m.CHILD / "script": destination.write_text("parallel")')
        self.assertEqual((self.child / "script").read_text(), "parallel")
        self.assertEqual((backup / "script").read_text(), "old")

    def test_nested_create(self):
        backup = self.race('if destination == m.CHILD / "scripts/change": destination.write_text("parallel")',
                           self.nested)
        self.assertEqual((self.child / "scripts/change").read_text(), "parallel")
        self.assertEqual((backup / "scripts/change").read_text(), "old")

    def test_parent_swapped(self):
        other = self.root / "outside"
        other.mkdir()
        backup = self.race(f'if destination == m.CHILD / "scripts/change": '
                           f'destination.parent.rename(m.CHILD / "moved"); '
                           f'destination.parent.symlink_to({str(other)!r})', self.nested)
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual((backup / "scripts/change").read_text(), "old")

    def test_preserve_siblings(self):
        scripts = self.child / "scripts"
        empty = scripts / "empty"
        empty.mkdir()
        sibling = scripts / "unchanged"
        sibling.chmod(0o444)
        if sys.platform == "darwin":
            subprocess.check_call(["chmod", "+a", "everyone allow read", sibling])
            acl = subprocess.check_output(["/bin/ls", "-le", sibling]).splitlines()[1:]
            self.assertTrue(acl)
            subprocess.check_call(["xattr", "-w", "test.flow", "keep", scripts])

        def attributes():
            return [(st.st_dev, st.st_ino, st.st_mode) for st in
                    (scripts.stat(), empty.stat(), sibling.stat())]

        original = attributes()
        self.begin(self.nested)
        self.cli(*self.apply)
        spec = self.state()["submodule"]
        self.assertEqual(spec["status"], "verified")
        self.assertEqual(spec["paths"], ["scripts/change"])
        self.assertEqual(attributes(), original)
        self.assertEqual(sibling.read_text(), "keep\n")
        self.assertEqual((scripts / "change").read_text(), "new")
        if sys.platform == "darwin":
            self.assertEqual(acl, subprocess.check_output(["/bin/ls", "-le", sibling]).splitlines()[1:])
            self.assertEqual(subprocess.check_output(["xattr", "-p", "test.flow", scripts]).strip(), b"keep")
        self.assertIn(self.old, self.git("ls-files", "-s", PATH))
        run = self.data("run", self.id, "--foreground")
        self.assertIn(self.nested, self.git("ls-tree", run["tree"], PATH))

    def test_attribute_conversion(self):
        (self.child / ".gitattributes").write_text("scripts/unchanged text eol=crlf\n")
        target = self.checkin(self.child)
        self.git("-C", PATH, "switch", "-q", "--detach", self.old)
        self.begin(target)
        self.assertIn("scripts/unchanged", self.cli(*self.apply, fail=True))
        self.assertFalse((self.child / ".gitattributes").exists())
        self.assert_old()

    def test_file_to_directory(self):
        script = self.child / "script"
        script.unlink()
        script.mkdir()
        (script / "item").write_text("nested")
        target = self.checkin(self.child)
        self.git("-C", PATH, "switch", "-q", "--detach", self.old)
        self.begin(target)
        self.assertIn("衝突: script/item", self.cli(*self.apply, fail=True))
        self.assertEqual(script.read_text(), "old")
        self.assert_old()

    def test_empty_collision(self):
        (self.child / "added").mkdir()
        self.begin()
        self.assertIn("衝突: added", self.cli(*self.apply, fail=True))
        self.assertTrue((self.child / "added").is_dir())
        self.assert_old()

    def addition_target(self):
        (self.child / "scripts/added").write_text("added")
        target = self.checkin(self.child)
        self.git("-C", PATH, "switch", "-q", "--detach", self.old)
        return target

    def empty_addition_fault(self, interrupt):
        target = self.addition_target()
        leaf = self.child / "scripts/added"
        index = self.repo / self.git("-C", PATH, "rev-parse", "--absolute-git-dir") / "index"
        original = index.read_bytes()
        edit = 'if destination == m.CHILD / "scripts/added": destination.mkdir()'
        if interrupt:
            edit += "; raise SystemExit(2)"
        error = self.fail_at_move(edit, target)
        spec = self.state()["submodule"]
        self.assertEqual(spec["status"], "running" if interrupt else "recovery", error)
        self.assertEqual((self.folder / spec["backup"] / "absent-dirs").read_bytes(), b"")
        if not interrupt:
            self.assertIn("残存: scripts/added", error)
            self.assertIn("作業領域外へ退避", error)
        self.assertEqual(list(leaf.iterdir()), [])
        created = leaf.stat()
        for command in (self.apply, ["run-role", self.id]):
            error = self.cli(*command, fail=True)
            self.assertIn("scripts/added", error)
            self.assertIn("作業領域外へ退避", error)
        self.assertNotEqual(self.state()["submodule"]["status"], "restored")
        self.assertEqual(self.state()["phase"], "builder")
        self.assertEqual(index.read_bytes(), original)
        self.assertEqual(self.git("ls-files", "-s", PATH).split()[1], self.old)
        self.assertEqual(self.git("ls-tree", "HEAD", PATH).split()[2], self.old)
        self.assert_old()
        self.assertTrue(os.path.samestat(created, leaf.stat()))
        leaf.rename(self.root / "saved-added")
        self.cli(*self.apply)
        self.assertEqual(self.state()["submodule"]["status"], "restored")
        self.assertEqual(index.read_bytes(), original)
        self.assertTrue(os.path.samestat(created, (self.root / "saved-added").stat()))

    def test_empty_addition_at_move(self):
        self.empty_addition_fault(False)

    def test_empty_addition_on_interrupt(self):
        self.empty_addition_fault(True)

    def test_single_addition(self):
        target = self.addition_target()
        scripts = self.child / "scripts"
        empty = scripts / "empty"
        empty.mkdir(mode=0o750)
        original = [scripts.stat(), empty.stat()]
        self.begin(target)
        self.cli(*self.apply)
        self.assertEqual(self.state()["submodule"]["status"], "verified")
        self.assertEqual((scripts / "added").read_text(), "added")
        for before, after in zip(original, [scripts.stat(), empty.stat()]):
            self.assertTrue(os.path.samestat(before, after))
            self.assertEqual(before.st_mode, after.st_mode)
        self.assertEqual(self.git("-C", PATH, "rev-parse", "HEAD"), target)
        self.assertEqual(self.git("-C", PATH, "write-tree"), self.git("-C", PATH, "rev-parse", "HEAD^{tree}"))
        self.assertEqual(self.git("ls-files", "-s", PATH).split()[1], self.old)
        run = self.data("run", self.id, "--foreground")
        self.assertEqual(self.git("ls-tree", run["tree"], PATH).split()[2], target)

    def test_empty_deletion_after_move(self):
        leaf = self.child / "old"
        leaf.unlink()
        target = self.checkin(self.child)
        self.git("-C", PATH, "switch", "-q", "--detach", self.old)
        index = self.repo / self.git("-C", PATH, "rev-parse", "--absolute-git-dir") / "index"
        original = index.read_bytes()
        old_file = leaf.stat()
        error = self.fail_at_move('if source == m.CHILD / "old": move(source, destination, *fds); '
                                  'source.mkdir(); return', target)
        self.assertIn("残存: old", error)
        self.assertIn("作業領域外へ退避", error)
        spec = self.state()["submodule"]
        self.assertEqual(spec["status"], "recovery")
        self.assertEqual(list(leaf.iterdir()), [])
        created = leaf.stat()
        saved = self.folder / spec["backup"] / "files/old"
        self.assertTrue(os.path.samestat(old_file, saved.stat()))
        self.assertEqual(saved.read_text(), "delete")
        self.assertEqual(index.read_bytes(), original)
        self.assertEqual(self.git("-C", PATH, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.git("ls-files", "-s", PATH).split()[1], self.old)
        self.assertEqual(self.git("ls-tree", "HEAD", PATH).split()[2], self.old)
        self.assertIn("old", self.cli("run-role", self.id, fail=True))
        self.assertTrue(os.path.samestat(created, leaf.stat()))

    def test_last_deletion_and_new_directory(self):
        directory = self.child / "scripts"
        (directory / "change").unlink()
        (directory / "unchanged").unlink()
        (self.child / "new/sub").mkdir(parents=True)
        (self.child / "new/sub/item").write_text("added")
        target = self.checkin(self.child)
        self.git("-C", PATH, "switch", "-q", "--detach", self.old)
        original = directory.stat()
        self.begin(target)
        self.cli(*self.apply)
        self.assertTrue(os.path.samestat(original, directory.stat()))
        self.assertEqual(list(directory.iterdir()), [])
        self.assertEqual((self.child / "new/sub/item").read_text(), "added")

    def directory_fault(self, interrupt):
        new = self.child / "new"
        (new / "sub").mkdir(parents=True)
        (new / "sub/item").write_text("added")
        target = self.checkin(self.child)
        self.git("-C", PATH, "switch", "-q", "--detach", self.old)
        self.assertFalse(new.exists())
        fault = 'SystemExit(2)' if interrupt else 'OSError("directory fault")'
        error = self.fail_at_move(f'if destination == m.CHILD / "new/sub": raise {fault}', target)
        self.assertEqual(list(new.iterdir()), [])
        original = new.stat()
        self.assertEqual(self.state()["submodule"]["status"], "running" if interrupt else "recovery")
        if not interrupt:
            self.assertIn("directory fault", error)
            self.assertIn("更新前になかったパスが残存: new", error)
        self.assertIn("更新前になかったパスが残存: new", self.cli(*self.apply, fail=True))
        self.assertNotEqual(self.state()["submodule"]["status"], "restored")
        self.cli("run-role", self.id, fail=True)
        self.cli("commit", self.id, "--approve", target, fail=True)
        self.assertEqual(self.state()["phase"], "builder")
        self.assertTrue(os.path.samestat(original, new.stat()))
        new.rename(self.root / "saved-new")
        self.cli(*self.apply)
        self.assertEqual(self.state()["submodule"]["status"], "restored")
        self.assert_old()

    def test_directory_on_failure(self):
        self.directory_fault(False)

    def test_directory_on_interrupt(self):
        self.directory_fault(True)

    def index_fault(self, interrupt):
        self.begin()
        index = self.repo / self.git("-C", PATH, "rev-parse", "--absolute-git-dir") / "index"

        def visible():
            return (self.git("-C", PATH, "ls-files", "--stage"), self.git("-C", PATH, "ls-files", "-v"),
                    self.git("-C", PATH, "rev-parse", "HEAD"), self.git("ls-tree", "HEAD", PATH),
                    self.git("ls-files", "-s", PATH), self.git("--no-optional-locks", "-C", PATH, "status", "--short", "--ignored"))

        expected = visible()
        original = index.read_bytes()
        version = 2 if int.from_bytes(original[4:8], "big") == 4 else 4
        self.inject(f'subprocess.check_call([git, "-C", {str(self.child)!r}, "update-index", '
                    f'"--index-version={version}"], env=' '{k:v for k,v in os.environ.items() '
                    'if not k.startswith("GIT_")})' + ('; os.kill(os.getppid(), 9)' if interrupt else ''))
        error = self.cli(*self.apply, fail=True)
        if not interrupt:
            self.assertIn("旧 index 記録と異なります", error)
            self.assertRegex(error, "実ファイル|残存または未追跡")
        spec = self.state()["submodule"]
        self.assertEqual(spec["status"], "running" if interrupt else "recovery")
        self.assertEqual((self.folder / spec["backup"] / "index").read_bytes(), original)
        changed = index.read_bytes()
        self.assertNotEqual(original, changed)
        self.assertEqual(visible(), expected)
        self.assertIn("旧 index 記録と異なります", self.cli(*self.apply, fail=True))
        self.cli("run-role", self.id, fail=True)
        self.cli("commit", self.id, "--approve", self.new, fail=True)
        self.assertEqual(self.state()["phase"], "builder")
        self.assertEqual(index.read_bytes(), changed)
        self.assertNotEqual(self.state()["submodule"]["status"], "restored")

    def test_index_on_failure(self):
        self.index_fault(False)

    def test_index_on_interrupt(self):
        self.index_fault(True)

    def test_interrupted(self):
        self.enable_pushcut()
        self.begin()
        self.inject("os.kill(os.getppid(), 9)")
        self.cli(*self.apply, fail=True)
        self.assertEqual(self.state()["submodule"]["status"], "running")
        self.cli(*self.apply)
        self.assertEqual(self.state()["submodule"]["status"], "restored")
        self.assert_old()
        if sys.platform == "darwin":
            self.assertEqual(self.iphone_notifications(), ["FlowStopped"])

    def test_existing_changes_and_locks(self):
        self.begin()
        for file in (self.child / "ignored", self.repo / "edit", self.repo / ".git/index.lock",
                     self.child / "script"):
            with self.subTest(file=file):
                original = file.read_bytes() if file.exists() else None
                file.write_text("keep")
                self.cli(*self.apply, fail=True)
                self.assertEqual(file.read_text(), "keep")
                self.assert_old()
                if original is None:
                    file.unlink()
                else:
                    file.write_bytes(original)
        (self.repo / "other").write_text("stage")
        self.git("add", "other")
        index = self.git("write-tree")
        self.cli(*self.apply, fail=True)
        self.assertEqual(self.git("write-tree"), index)
        self.assert_old()

    def test_inputs(self):
        for target in (self.new[:8], "main", "HEAD~1", "a"*40, self.git("-C", PATH, "rev-parse", "HEAD^{tree}")):
            self.cli(*self.start, target, fail=True)
        self.cli(*self.start, self.new, "--submodule-path", ".", fail=True)
        for extra in (".", ".git", PATH):
            self.cli(*self.start, self.new, "--builder-write-dir", extra, fail=True)
        self.begin(self.old)
        inode = (self.child / "script").stat()
        self.cli(*self.apply[:-1], self.new, fail=True)
        self.cli("run-role", self.id, fail=True)
        self.cli(*self.apply)
        self.assertEqual(self.state()["submodule"]["paths"], [])
        self.assertTrue(os.path.samestat(inode, (self.child / "script").stat()))
        self.assert_old()

    def test_guards(self):
        self.begin()
        self.cli(*self.apply)
        damaged = self.child / "old"
        damaged.write_text("unexpected")
        report = self.root / "report"
        report.write_text("".join(
            f"## {h}\n" + (fixture.TEST_EVIDENCE if h == "テスト結果" else "確認済み\n")
            for h in fixture.REQUIRED["builder"]
        ))
        self.assertIn("old", self.cli("record", self.id, "builder", str(report), fail=True))
        damaged.unlink()
        for phase in ("builder", "reviewer", "commit-prep"):
            damaged.write_text("unexpected")
            self.cli("run-role", self.id, fail=True)
            self.cli("run", self.id, "--foreground", fail=True)
            self.assertEqual(self.state()["phase"], phase)
            if phase == "builder":
                self.assertNotEqual(self.spawn(self.background()).wait(10), 0)
            damaged.unlink()
            self.cli("run-role", self.id)
        damaged.write_text("unexpected")
        run = self.state()
        for phase in ("awaiting-commit", "committing"):
            fixture.Background.update(self, phase=phase)
            self.cli("commit", self.id, "--approve", run["tree"], fail=True)
            self.assertIn(self.old, self.git("ls-files", "-s", PATH))
            self.assertEqual(self.git("rev-parse", "HEAD"), run["baseline"])

    def test_empty_deletion_at_gates(self):
        self.begin()
        self.cli(*self.apply)
        leaf = self.child / "old"
        leaf.mkdir()
        created = leaf.stat()
        report = self.root / "report"
        report.write_text("".join(
            f"## {h}\n" + (fixture.TEST_EVIDENCE if h == "テスト結果" else "確認済み\n")
            for h in fixture.REQUIRED["builder"]
        ))
        for command in (self.apply, ["record", self.id, "builder", str(report)],
                        ["run-role", self.id], ["run", self.id, "--foreground"]):
            self.assertIn("残存: old", self.cli(*command, fail=True))
            self.assertEqual(self.state()["phase"], "builder")
        saved = self.root / "saved-old"
        leaf.rename(saved)
        run = self.data("run", self.id, "--foreground")
        saved.rename(leaf)
        msg = self.root / "message"
        msg.write_text("upgrade")
        commit = ["commit", self.id, "--approve", run["tree"], "--message", str(msg)]
        self.assertIn("残存: old", self.cli("replan", self.id, fail=True))
        for phase in ("awaiting-commit", "committing"):
            fixture.Background.update(self, phase=phase)
            self.assertIn("残存: old", self.cli(*commit, fail=True))
            self.assertEqual(self.state()["phase"], phase)
            self.assertEqual(self.git("ls-files", "-s", PATH).split()[1], self.old)
            self.assertEqual(self.git("rev-parse", "HEAD"), run["baseline"])
        leaf.rename(saved)
        self.cli(*commit)
        head = self.git("rev-parse", "HEAD")
        saved.rename(leaf)
        fixture.Background.update(self, phase="committing")
        self.assertIn("残存: old", self.cli(*commit, fail=True))
        self.assertEqual(self.state()["phase"], "committing")
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("ls-files", "-s", PATH).split()[1], self.new)
        self.assertTrue(os.path.samestat(created, leaf.stat()))

    def test_ordinary(self):
        run = self.data(*self.start[:5])
        self.git("-C", PATH, "switch", "-q", "--detach", self.new)
        self.assertIn("gitlink", self.cli("run-role", run["id"], fail=True))

    def test_attached_and_reservation(self):
        self.git("-C", PATH, "switch", "-qc", "previous")
        self.begin()
        self.background()
        self.assertIn("実行中", self.cli(*self.apply, fail=True))
        self.cli("stop", self.id)
        self.cli(*self.apply)
        self.assertEqual(self.git("-C", PATH, "branch", "--show-current"), "")
        self.assertEqual(self.git("-C", PATH, "rev-parse", "previous"), self.old)
        self.assertEqual(self.git("-C", PATH, "rev-parse", "HEAD"), self.new)
