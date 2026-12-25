import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import release
from operations import git


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temp.name)
        git("init", "--bare", "-q", "-b", "main", "remote.git")
        git("init", "-q", "-b", "main", "app")
        os.chdir("app")
        git("config", "user.name", "Release test")
        git("config", "user.email", "test@example.invalid")
        git("remote", "add", "origin", str(Path("../remote.git").resolve()))
        git("commit", "-qm", "previous", "--allow-empty")
        git("tag", "3.1.0")
        git("commit", "-qm", "intermediate", "--allow-empty")
        git("tag", "3.1.2.110")
        project = Path("SampleApp.xcodeproj")
        project.mkdir()
        (project / "project.pbxproj").write_text("MARKETING_VERSION = 3.1.2;\nCURRENT_PROJECT_VERSION = 111;\n")
        git("add", ".")
        git("commit", "-qm", "release")
        git("push", "origin", "main", "--tags")
        self.sha = git("rev-parse", "HEAD")
        self.url = "https://github.example/team/app"
        self.history = [dict(tag_name="3.1.0", draft=False, prerelease=False)]
        self.creations = 0
        self.fail = False
        mock = patch.object(release, "command", side_effect=self.github)
        mock.start()
        self.addCleanup(mock.stop)

    def github(self, *args):
        if args[1:3] == ("repo", "view"):
            return json.dumps(dict(url=self.url, defaultBranchRef={"name": "main"}))
        if args[1] == "api":
            if "repos/team/app/releases/generate-notes" in args:
                self.assertIn("previous_tag_name=3.1.0", args)
                self.assertIn(f"target_commitish={self.sha}", args)
                return json.dumps({"body": "## What's Changed\n* PR #1"})
            return json.dumps([self.history])
        tag = args[3]
        if args[1:3] == ("release", "create"):
            self.assertIn("--verify-tag", args)
            self.assertEqual(release.remote_tags("origin")[tag], self.sha)
            self.assertEqual(git("rev-parse", tag), self.sha)
            self.assertIn("PR #1", Path(args[args.index("--notes-file")+1]).read_text())
            if self.fail:
                raise RuntimeError("interrupted")
            self.creations += 1
            self.history.insert(0, dict(tag_name=tag, name=args[args.index("--title")+1],
                                        draft=False, prerelease=False, html_url=self.url + "/releases/tag/" + tag))
            return ""
        self.assertEqual(args[1:3], ("release", "view"))
        return json.dumps(dict(name=self.history[0]["name"], tagName=tag,
                               url=self.history[0]["html_url"], isDraft=False, isPrerelease=False))

    def invoke(self, *flags):
        return release.release(release.parser().parse_args(flags))

    def test_preview_and_tag_only_then_release(self):
        preview = self.invoke()
        self.assertEqual(preview["tag"], "3.1.2.111")
        self.assertEqual(preview["status"], "preview")
        self.assertNotIn(preview["tag"], release.remote_tags("origin"))
        self.assertEqual(self.invoke("--tag-only", "--tag", "3.1.2.111", "--approve", self.sha)["status"], "tagged")
        self.assertEqual(self.creations, 0)
        result = self.invoke("--approve", self.sha)
        self.assertEqual((result["status"], result["title"], result["previous"]), ("published", "ver 3.1.2", "3.1.0"))
        self.assertEqual(self.invoke("--approve", self.sha)["status"], "exists")
        self.assertEqual(self.creations, 1)

    def test_conflict_and_wrong_approval(self):
        with self.assertRaises(RuntimeError):
            self.invoke("--approve", "wrong")
        with self.assertRaises(RuntimeError):
            self.invoke("--tag", "3.1.2.110", "--approve", self.sha)
        self.assertEqual(self.creations, 0)
        self.assertNotEqual(release.remote_tags("origin")["3.1.2.110"], self.sha)

    def test_resume_after_tag(self):
        self.fail = True
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.invoke("--approve", self.sha)
        self.fail = False
        self.assertEqual(self.invoke("--approve", self.sha)["status"], "published")
        self.assertEqual(self.creations, 1)

    def test_notes_intro_and_build_number(self):
        intro = Path("intro.md")
        intro.write_text("> 一部の変更を取り消しました。")
        preview = self.invoke("--intro-file", str(intro))
        self.assertTrue(preview["notes"].startswith(intro.read_text() + "\n\n## What's Changed"))
        self.assertEqual(preview["previous"], "3.1.0")
        self.assertEqual(preview["title"], "ver 3.1.2")
        self.assertEqual(self.creations, 0)
