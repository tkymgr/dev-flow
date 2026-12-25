"""Offline Windows checkout safety, including a real parent and a local submodule."""

from contextlib import ExitStack, chdir
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import flow
import notifications
from operations import git
import submodule_update as modules


class WindowsNames(unittest.TestCase):
    def test_reject_aliases_and_nonportable_paths(self):
        for name in ("C:/file", "../outside", "a/b.", "x:stream", "NUL.txt", "a/COM1", ".git/config",
                     "GiT~1/index", "/root", "dir\\outside", "x//y", "aux .txt", "a/../b"):
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                modules.windows_names([name])
        for names in (["foo/a", "Foo/b"], ["é", "e\u0301"]):
            with self.assertRaises(RuntimeError):
                modules.windows_names(names)
        modules.windows_names(["roles/日本語.md", "scripts/flow.py", "two words.txt"])


@unittest.skipUnless(os.name == "nt", "Windows filesystem")
class WindowsCheckout(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow 日本 "))).resolve()
        self.enterContext(chdir(self.root))
        self.enterContext(patch.object(notifications, "emit"))
        self.enterContext(patch.dict(os.environ, GIT_CONFIG_GLOBAL="NUL", GIT_CONFIG_NOSYSTEM="1",
                                    GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                                    GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_EMAIL="test@example.invalid"))

    def test_junction_is_not_followed(self):
        import windows_checkout as win
        from windows_runtime import system_directory
        actual = Path("actual")
        actual.mkdir()
        Path("tree").mkdir()
        subprocess.run([str(system_directory() / "cmd.exe"), "/d", "/c", "mklink", "/J",
                        "tree\\junction", "actual"], check=True, capture_output=True)
        junction = Path("tree/junction")
        try:
            self.assertTrue(modules.reparse(junction.lstat()))
            with self.assertRaises(RuntimeError), ExitStack() as stack:
                win.pin(stack, junction)
            with self.assertRaises(RuntimeError):
                modules.physical({}, Path("tree"))
            with self.assertRaises(RuntimeError):
                modules.check_absent(Path("tree"), ["junction/file"])
            self.assertEqual(list(actual.iterdir()), [])
        finally:
            junction.rmdir()

    def test_move_and_lock_do_not_overwrite(self):
        import windows_checkout as win
        src, dst = Path("source"), Path("existing")
        src.write_bytes(b"original")
        dst.write_bytes(b"concurrent")
        with self.assertRaises(FileExistsError):
            win.move(src, dst)
        self.assertEqual(src.read_bytes(), b"original")
        self.assertEqual(dst.read_bytes(), b"concurrent")
        with self.assertRaises(FileExistsError):
            with win.index_lock(dst):
                self.fail("existing lock acquired")
        with win.index_lock(Path("index.lock")):
            self.assertTrue(Path("index.lock").exists())
        self.assertFalse(Path("index.lock").exists())
        parent = Path("pinned")
        parent.mkdir()
        with ExitStack() as stack:
            win.pin(stack, parent)
            with self.assertRaises(OSError):
                parent.rename("moved")

    def prepare(self):
        git("init", "-q", "-b", "main", "source")
        with chdir("source"):
            Path("before").write_bytes(b"old\n")
            Path("untouched").write_bytes(b"keep\n")
            git("add", ".")
            git("commit", "-qm", "old")
            self.old = git("rev-parse", "HEAD")
            Path("before").unlink()
            Path("scripts").mkdir()
            Path("scripts/新規.txt").write_bytes(b"new\n")
            git("add", "-A")
            git("update-index", "--chmod=+x", "scripts/新規.txt")
            # Git for Windows can store a tracked symlink as plain link text.
            Path("alias").write_bytes("scripts/新規.txt".encode())
            blob = git("hash-object", "-w", "alias")
            git("update-index", "--add", "--cacheinfo", "120000", blob, "alias")
            git("commit", "-qm", "new")
            self.target = git("rev-parse", "HEAD")
        git("init", "-q", "-b", "main", "parent")
        self.enterContext(chdir("parent"))
        self.child = modules.CHILD
        source = (self.root / "source").as_posix()
        git("config", "-f", ".gitmodules", "submodule.dev-flow.path", modules.PATH)
        git("config", "-f", ".gitmodules", "submodule.dev-flow.url", source)
        admin = Path(".git/modules/dev-flow").absolute()
        admin.parent.mkdir()
        git("clone", "-q", "--no-checkout", "--separate-git-dir", admin.as_posix(), source, modules.PATH)
        git("-C", modules.PATH, "config", "core.autocrlf", "true")
        git("-C", modules.PATH, "config", "core.symlinks", "false")
        git("-C", modules.PATH, "switch", "--detach", self.old)
        git("config", "core.autocrlf", "true")
        git("add", ".")
        git("commit", "-qm", "base")
        directory = flow.common_directory()
        directory.mkdir()
        args = flow.parser().parse_args(["start", "--text", "更新", "--branch", "upgrade",
                                         "--submodule-path", modules.PATH, "--submodule-commit", self.target])
        self.folder, self.run = flow.start(directory, args)
        self.run["phase"] = "builder"
        self.args = flow.parser().parse_args(["update-submodule", self.run["id"], "--path",
                                              modules.PATH, "--approve", self.target])

    def apply(self):
        flow.update_submodule(self.folder, self.run, self.args)

    def test_guarded_update(self):
        self.prepare()
        untouched = (self.child / "untouched").stat()
        self.args.approve = self.old
        with self.assertRaises(RuntimeError):
            self.apply()
        self.args.approve = self.target
        self.apply()
        self.assertEqual(self.run["submodule"]["status"], "verified")
        self.assertFalse((self.child / "before").exists())
        self.assertEqual((self.child / "scripts/新規.txt").read_bytes(), b"new\r\n")
        self.assertEqual((self.child / "alias").read_bytes(), "scripts/新規.txt".encode())
        self.assertTrue(os.path.samestat(untouched, (self.child / "untouched").stat()))
        self.assertEqual(git("-C", modules.PATH, "rev-parse", "HEAD"), self.target)
        self.assertEqual(modules.link(index=True), self.old)
        self.assertEqual(modules.link(rev=flow.checked_snapshot(self.run)), self.target)

    def test_concurrent_create_and_recovery(self):
        self.prepare()
        move = modules.move_exclusive
        target = self.child / "scripts/新規.txt"

        def collide(source, destination, *fds):
            if destination == target:
                target.write_bytes(b"concurrent")
            move(source, destination, *fds)

        with patch.object(modules, "move_exclusive", side_effect=collide), self.assertRaises(RuntimeError):
            self.apply()
        spec = self.run["submodule"]
        self.assertEqual(spec["status"], "recovery")
        self.assertEqual(target.read_bytes(), b"concurrent")
        self.assertEqual(modules.link(index=True), self.old)
        saved = self.folder / spec["backup"] / "files/before"
        self.assertTrue(saved.is_file())
        target.parent.rename(self.root / "preserved")
        (self.child / "alias").rename(self.root / "preserved-link")
        saved.rename(self.child / "before")
        self.apply()
        self.assertEqual(spec["status"], "restored")
        self.assertEqual(git("-C", modules.PATH, "rev-parse", "HEAD"), self.old)
