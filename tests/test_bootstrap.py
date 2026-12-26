"""Exercise the standalone installer without real package managers or downloads."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@unittest.skipUnless(os.name == "posix", "POSIX bootstrap")
class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="bootstrap test ")))
        self.target = self.root / "codex home/skills/dev-flow"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls"
        self.env = dict(PATH=str(self.bin), HOME=str(self.root),
                        CODEX_HOME=str(self.target.parents[1]), LOG=str(self.log))
        for name in ("mkdir", "grep", "cp", "chmod"):
            (self.bin / name).symlink_to(shutil.which(name))
        self.stub("uname", "echo Linux")
        self.stub("id", "echo 0")
        self.stub("apt-get", """
if [ "$1" = install ]; then
    for cmd in node npm gh python3 git; do cp "$HOME/bin/$cmd.new" "$HOME/bin/$cmd"; done
fi""")
        self.stub("node.new", "exit 0")
        self.stub("npm.new", """
for pkg do
    case "$pkg" in
      @openai/codex) cp "$HOME/bin/node" "$HOME/bin/codex" ;;
      @anthropic-ai/claude-code) cp "$HOME/bin/node" "$HOME/bin/claude" ;;
    esac
done""")
        self.stub("gh.new", "exit 0")
        self.stub("git.new", """
if [ "$1" = clone ]; then
    dir="$CODEX_HOME/skills/dev-flow"
    mkdir -p "$dir/scripts"
    echo 'name: dev-flow' > "$dir/SKILL.md"
    : > "$dir/scripts/install_global.py"
fi""")
        self.stub("python3.new", """
if [ "$1" = -B ]; then
    [ -f "$2" ] && [ "$3" = --check ] || exit 2
    echo PASS
fi""")

    def stub(self, name, body):
        file = self.bin / name
        file.write_text('#!/bin/sh\nset -e\necho "$0 $*" >> "$LOG"\n' + body + '\n')
        file.chmod(0o755)

    def invoke(self, *args):
        self.log.write_text("")
        return subprocess.run(["/bin/sh", SCRIPTS / "bootstrap.sh", *args],
                              cwd=self.root, env=self.env, text=True, capture_output=True)

    def test_fresh_and_repeat(self):
        first = self.invoke()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("PASS", first.stdout)
        for phrase in ("apt-get install", "@openai/codex", "@anthropic-ai/claude-code",
                       "git clone", "install_global.py --check"):
            self.assertIn(phrase, self.log.read_text())
        again = self.invoke()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("PASS", again.stdout)
        for phrase in ("apt-get", "npm install", "git clone"):
            self.assertNotIn(phrase, self.log.read_text())

    def test_missing_privilege_then_codex_only(self):
        self.stub("id", "echo 1000")
        self.assertNotEqual(self.invoke("--codex-only").returncode, 0)
        self.assertFalse(self.target.exists())
        self.stub("id", "echo 0")
        result = self.invoke("--codex-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("@anthropic-ai", self.log.read_text())
        self.assertIn("models-codex.toml", result.stdout)

    def test_conflict_and_failed_packages_stop_before_clone(self):
        self.target.parent.mkdir(parents=True)
        self.target.symlink_to(self.root / "absent")
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertTrue(self.target.is_symlink())
        self.assertNotIn("apt-get", self.log.read_text())
        self.target.unlink()
        self.stub("apt-get", "exit 42")
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse(self.target.exists())
        self.assertNotIn("git clone", self.log.read_text())
