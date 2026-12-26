"""Project-scoped command rules with disposable homes and no AI/network calls."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import project_access as access


@unittest.skipUnless(os.name == "posix", "POSIX Codex rules")
class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="access test "))).resolve()
        self.home = self.base / "codex home"
        self.repo = self.base / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.mock = self.bin / "codex"
        self.mock.write_text("""#!/bin/sh
case "$1" in
execpolicy) echo '{"decision":"allow"}';;
*) exit 1;;
esac
""")
        self.mock.chmod(0o755)
        from unittest.mock import patch
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home),
                                     PATH=str(self.bin) + os.pathsep + os.environ["PATH"]))
        self.folder, self.rule = access.locations(self.home, self.repo)

    def install(self):
        return shlex.split(access.approve(self.home, self.repo, ROOT))

    def test_registration_and_revocation(self):
        self.rule.parent.mkdir(parents=True)
        other = self.rule.with_name("default.rules")
        other.write_text("# user rule")
        self.assertIn("No dev-flow", access.describe(self.home, self.repo))
        prefix = self.install()
        self.assertEqual(prefix, self.install())
        self.assertEqual(json.loads((self.folder / "grant.json").read_text())["prefix"], prefix)
        self.assertEqual(prefix[1:4], ["-I", "-S", "-B"])
        self.assertFalse(Path(prefix[4]).samefile(ROOT / "scripts/project_access.py"))
        self.assertNotIn('pattern=["python3"', self.rule.read_text())
        access.revoke(self.home, self.repo)
        self.assertFalse(self.rule.exists())
        self.assertFalse(Path(prefix[4]).exists())
        self.assertEqual(other.read_text(), "# user rule")

    def test_unapproved_checkout_and_options_fail_closed(self):
        prefix = self.install()
        outside = self.base / "outside.md"
        outside.write_text("private")
        (self.repo / "link.md").symlink_to(outside)
        other = self.base / "another"
        other.mkdir()
        (other / ".git").mkdir()
        for cwd, args in [
            (other, ["fix/item", "--text", "example"]),
            (self.repo, ["fix/item", "../outside.md"]),
            (self.repo, ["fix/item", "link.md"]),
            (self.repo, ["fix/item", "--builder-write-dir", "/"]),
            (self.repo, ["fix/item", "--text", "example", "--models", "file"]),
            (self.repo, ["--help", "--text", "x"]),
            (self.repo, ["publish", "--approve", "x"]),
        ]:
            with self.subTest(args=args):
                r = subprocess.run(prefix + args, cwd=cwd, capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertNotIn("Traceback", r.stderr)
                self.assertFalse((cwd / ".git/dev-flow").exists())
        (self.repo / ".git").rename(self.repo / "old")
        (self.repo / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "Checkout changed"):
            access.describe(self.home, self.repo)

    def test_reject_existing_rule(self):
        self.rule.parent.mkdir(parents=True)
        self.rule.write_text("# unrelated")
        with self.assertRaises((ValueError, OSError)):
            self.install()
        self.assertEqual(self.rule.read_text(), "# unrelated")

    def test_invalid_policy_never_installs(self):
        self.mock.write_text("""#!/bin/sh
echo '{"decision":"prompt"}'
""")
        with self.assertRaisesRegex(ValueError, "rejected"):
            self.install()
        self.assertFalse(self.rule.exists())
        self.assertFalse(self.folder.exists())
