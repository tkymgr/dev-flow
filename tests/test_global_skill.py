"""Check user-wide installation without touching the user's Codex home."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class GlobalSkillTests(unittest.TestCase):
    def test_install_and_start_outside_skill(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "codex home"
            project = Path(temp) / "project"
            project.mkdir()
            skill = home / "skills/dev-flow"
            env = dict(os.environ, CODEX_HOME=str(home))

            def cli(*args, check=True):
                return subprocess.run(args, cwd=project, env=env, capture_output=True,
                                      text=True, encoding="utf-8", check=check)

            installer = (sys.executable, ROOT / "scripts/install_global.py")
            skill.mkdir(parents=True)
            self.assertNotEqual(cli(*installer, check=False).returncode, 0)
            skill.rmdir()
            try:
                cli(*installer)
            except subprocess.CalledProcessError as error:
                if os.name == "nt" and "WinError 1314" in error.stderr:
                    self.skipTest("Windows symlink privilege unavailable")
                raise
            cli(*installer)
            self.assertTrue((skill / "SKILL.md").samefile(ROOT / "SKILL.md"))
            cli("git", "init", "-b", "main")
            cli("git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                "commit", "--allow-empty", "-m", "init")
            flow = (sys.executable, "-B", skill / "scripts/flow.py")
            run = json.loads(cli(*flow, "start", "--text", "test", "--branch", "chore/test").stdout)
            self.assertEqual(Path(run["worktree"]), project.resolve())
            self.assertEqual(json.loads(cli(*flow, "status", run["id"]).stdout)["phase"], "intake")
            self.assertFalse((project / ".agents").exists())
