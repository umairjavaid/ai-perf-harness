"""What a release promises: one version number, an install that can be taken back, documents that point to real files."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import __version__  # noqa: E402


class VersionTest(unittest.TestCase):
    def test_one_version_everywhere(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual({plugin["version"], market["plugins"][0]["version"]}, {__version__})
        self.assertRegex((ROOT / "CHANGELOG.md").read_text(), rf"(?m)^## {re.escape(__version__)}\b")
        self.assertIn(f"Early Access (`v{__version__}`)", (ROOT / "README.md").read_text())
        r = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "--version"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), f"aiperf {__version__}")
        for doc in ("README.md", "docs/INSTALL.md", "docs/GETTING_STARTED.md"):
            for pinned in re.findall(r"ai-perf-harness#v(\S+)", (ROOT / doc).read_text()):
                self.assertEqual(pinned.strip("`"), __version__, doc)


class LinkTest(unittest.TestCase):
    def test_relative_links_lead_somewhere(self):
        docs = [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / "examples").rglob("*.md")]
        for doc in docs:
            for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", doc.read_text()):
                if not re.match(r"[a-z]+:", target):
                    self.assertTrue((doc.parent / target).exists(), f"{doc.relative_to(ROOT)} links to {target}")


class LauncherTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cli = self.home / "bin/perfctl"
        self.source = self.home / "source.git"
        # CI may check out a detached HEAD. The installer's upstream needs a branch to pull.
        subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", self.source], check=True)
        subprocess.run(["git", "fetch", "-q", "--depth=1", ROOT.as_uri(), "HEAD:refs/heads/main"], cwd=self.source, check=True)

    def install(self):
        return subprocess.run(["bash", "-s", "--", "--dir", "tools $local", "--bin", "bin"], cwd=self.home,
                              env=dict(os.environ, HOME=str(self.home), AIPERF_REPO_URL=self.source.as_uri()),
                              input=(ROOT / "install.sh").read_text(), capture_output=True, text=True)

    def test_relative_install_and_update_work_from_another_directory(self):
        for _ in range(2):
            installed = self.install()
            self.assertEqual(installed.returncode, 0, installed.stderr)
            r = subprocess.run([str(self.cli), "--version"], cwd=self.cli.parent, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(r.stdout.startswith("aiperf "), r.stdout)

    def test_an_existing_program_or_link_is_not_replaced(self):
        self.cli.parent.mkdir()
        target = self.home / "other"
        target.write_text("another program\n")
        for link in (False, True):
            with self.subTest(link=link):
                if link:
                    self.cli.symlink_to(target)
                else:
                    self.cli.write_text(target.read_text())
                r = self.install()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("refusing to replace", r.stderr)
                self.assertEqual(self.cli.is_symlink(), link)
                self.assertEqual(self.cli.read_text(), "another program\n")
                self.cli.unlink()


class UninstallTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home, self.proj = Path(t.name).resolve() / "home", Path(t.name).resolve() / "proj"
        self.home.mkdir()
        self.proj.mkdir()

    def install(self, *more):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/install.py"), "--project-dir", str(self.proj), *more],
                           env=dict(os.environ, HOME=str(self.home)), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def files(self):
        return {str(p.relative_to(b)): p.read_bytes() for b in (self.home, self.proj) for p in b.rglob("*") if p.is_file()}

    def test_nothing_is_left(self):
        self.install()
        self.assertGreater(len(self.files()), 100)
        self.install()  # an update in place
        self.install("--uninstall")
        self.assertEqual(self.files(), {})
        self.assertFalse((self.proj / ".claude").exists())

    def test_the_users_own_files_and_settings_come_back_as_they_were(self):
        (self.proj / ".claude/agents").mkdir(parents=True)
        (self.proj / ".claude/agents/mine.md").write_text("mine")
        (self.proj / ".claude/agents/diagnosis.md").write_text("my own diagnosis agent")
        mine = {"model": "opus", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}, "skillOverrides": {"x": "off"}}
        (self.proj / ".claude/settings.json").write_text(json.dumps(mine))
        (self.home / ".local/bin").mkdir(parents=True)
        (self.home / ".local/bin/perfctl").write_text("#!/bin/sh\necho another program\n")
        before = self.files()
        self.assertIn("another program", self.install())
        self.install("--uninstall")
        after = self.files()
        self.assertEqual(json.loads(after.pop(".claude/settings.json")), mine)
        before.pop(".claude/settings.json")
        self.assertEqual(after, before)

    def test_a_changed_file_is_kept_and_named(self):
        self.install()
        p = self.proj / ".claude/commands/perf.md"
        p.write_text("changed")
        self.assertIn("perf.md", self.install())  # skipped by an update too
        self.assertIn("kept, because it was changed after the install: commands/perf.md", self.install("--uninstall"))
        self.assertEqual(self.files(), {".claude/commands/perf.md": b"changed"})

    def test_an_update_replaces_what_nobody_changed_and_drops_what_is_gone(self):
        self.install()
        record = self.proj / ".claude/aiperf/installed.json"
        data = json.loads(record.read_text())
        import hashlib
        for name in ("commands/perf.md", "commands/perf-old.md"):  # as an earlier version would have left them
            (self.proj / ".claude" / name).write_text("an earlier version")
            data["files"][name] = hashlib.sha256(b"an earlier version").hexdigest()
        record.write_text(json.dumps(data))
        self.install()
        self.assertIn("The one front door", (self.proj / ".claude/commands/perf.md").read_text())
        self.assertFalse((self.proj / ".claude/commands/perf-old.md").exists())

    def test_an_install_without_a_record_is_removed_too(self):
        self.install()
        (self.proj / ".claude/aiperf/installed.json").unlink()
        self.install("--uninstall")
        self.assertEqual(self.files(), {".claude/settings.json": b"{}\n"})

    def test_broken_settings_stop_the_install_before_it_starts(self):
        (self.proj / ".claude").mkdir()
        (self.proj / ".claude/settings.json").write_text("{")
        r = subprocess.run([sys.executable, str(ROOT / "scripts/install.py"), "--project-dir", str(self.proj)],
                           env=dict(os.environ, HOME=str(self.home)), capture_output=True, text=True)
        self.assertEqual((r.returncode, "not valid JSON" in r.stderr), (1, True))
        self.assertEqual(list(self.files()), [".claude/settings.json"])

    def test_new_annotations_do_not_run_on_the_oldest_python(self):
        """`str | None` in a signature stops Python 3.9 when the file is loaded, unless annotations are not evaluated."""
        import ast
        for p in sorted((ROOT / "scripts").rglob("*.py")):
            tree = ast.parse(p.read_text())
            late = any(isinstance(n, ast.ImportFrom) and n.module == "__future__" for n in tree.body)
            new = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) for a in [n.returns, *(x.annotation for x in n.args.args + n.args.kwonlyargs)]
                   if a is not None and any(isinstance(b, ast.BinOp) for b in ast.walk(a))]
            self.assertTrue(late or not new, f"{p.name}: {new}")


if __name__ == "__main__":
    unittest.main()
