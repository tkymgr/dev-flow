"""Check user-wide installation without touching the user's Codex home."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class GlobalSkillTests(unittest.TestCase):
    def test_check_copied_skill_in_isolation(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "codex home"
            target = home / "skills/dev-flow"
            caller = Path(temp) / "caller"
            caller.mkdir()
            env = dict(os.environ, CODEX_HOME=str(home), GIT_DIR=str(caller / "missing.git"),
                       GIT_WORK_TREE=str(caller), GIT_INDEX_FILE=str(caller / "index"))

            def check(root):
                return subprocess.run([sys.executable, "-B", root / "scripts/install_global.py",
                                       "--check"], env=env, cwd=caller, capture_output=True,
                                      text=True, encoding="utf-8")

            self.assertNotEqual(check(ROOT).returncode, 0)
            self.assertFalse(home.exists())
            for directory in ("scripts", "roles"):
                shutil.copytree(ROOT / directory, target / directory,
                                ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("SKILL.md", "models.toml"):
                shutil.copyfile(ROOT / name, target / name)
            result = check(target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("PASS:", result.stdout)
            self.assertEqual(list(caller.iterdir()), [])
            (target / "models.toml").write_text("invalid", encoding="utf-8")
            self.assertNotEqual(check(target).returncode, 0)
            self.assertTrue(target.is_dir())

    def test_broken_source_leaves_no_link(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "codex"
            script = Path(temp) / "scripts/install_global.py"
            script.parent.mkdir()
            shutil.copyfile(ROOT / "scripts/install_global.py", script)
            result = subprocess.run([sys.executable, script], cwd=temp, capture_output=True,
                                    env=dict(os.environ, CODEX_HOME=str(home)))
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(os.path.lexists(home / "skills/dev-flow"))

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
