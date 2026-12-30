"""The launcher, the runtime refusal and --require-main."""

import hashlib
import os
import shutil
import subprocess
import sys

from claude_render_tool import cli, gitcheck, source

from .support import Base, snapshot

LAUNCHER = os.path.join(cli.TOOL_DIR, "claude-render")


class Launcher(Base):
    def test_default_root_is_under_the_cache_folder(self):
        tool = shutil.copytree(cli.TOOL_DIR, os.path.join(self.tmp, "tool"))
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_RENDER_VENV_ROOT", "XDG_CACHE_HOME")}
        run = subprocess.run([os.path.join(tool, "claude-render"), "--version"], env=env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        root = os.path.join(self.tmp, "home", ".cache", "claude-render", "venvs")
        self.assertTrue([name for name in os.listdir(root) if name.startswith("claude-render-")])

    def tool_copy(self):
        """A copy of the files the tool ships, without its tests."""
        return shutil.copytree(cli.TOOL_DIR, os.path.join(self.tmp, "tool"),
                               ignore=shutil.ignore_patterns("tests", "__pycache__"))

    def commands(self, **stubs):
        """A folder of stand-in commands, each a small sh script."""
        folder = os.path.join(self.tmp, "bin")
        os.mkdir(folder)
        for name, body in stubs.items():
            os.chmod(self.put(name, "#!/bin/sh\n" + body + "\n", folder), 0o755)
        return folder

    def test_gives_up_on_another_build_with_5(self):
        tool = self.tool_copy()
        with open(os.path.join(tool, "requirements.txt"), "rb") as handle:
            short = hashlib.sha256(handle.read()).hexdigest()[:16]
        root = os.path.join(self.tmp, "venvs")
        held = os.path.join(root, ".claude-render-build-lock-" + short)
        os.makedirs(held)
        # a sleep that returns at once, so the 300 waits take no time
        path = self.commands(sleep="exit 0") + os.pathsep + os.environ["PATH"]
        env = dict(os.environ, PATH=path, CLAUDE_RENDER_VENV_ROOT=root)
        run = subprocess.run([os.path.join(tool, "claude-render"), "--version"], env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 5, run.stdout + run.stderr)
        self.assertIn("another build holds " + held, run.stderr)
        self.assertEqual(os.listdir(root), [os.path.basename(held)])

    def test_no_suitable_python_is_3(self):
        tool = self.tool_copy()
        # PATH holds only what the launcher needs before it looks for Python
        folder = self.commands()
        os.symlink(shutil.which("dirname"), os.path.join(folder, "dirname"))
        root = os.path.join(self.tmp, "venvs")
        env = dict(os.environ, PATH=folder, CLAUDE_RENDER_VENV_ROOT=root)

        def refused():
            run = subprocess.run(["/bin/sh", os.path.join(tool, "claude-render"), "--version"], env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
            self.assertIn("no Python 3.13 found", run.stderr)
            self.assertFalse(os.path.exists(root))

        refused()  # no Python at all
        for name in ("python3.13", "python3"):  # both there, neither is 3.13
            os.chmod(self.put(name, "#!/bin/sh\nexit 1\n", folder), 0o755)
        refused()

    def test_a_failing_selftest_is_1(self):
        tool = self.tool_copy()
        case = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        self.assertTrue(%s)\n"
        self.put("tests/__init__.py", "", tool)
        env = dict(os.environ, CLAUDE_RENDER_VENV_ROOT=os.path.join(self.tmp, "venvs"))
        for passes, code in ((True, 0), (False, 1)):
            self.put("tests/test_case.py", case % passes, tool)
            run = subprocess.run([os.path.join(tool, "claude-render"), "selftest"], env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, code, run.stdout + run.stderr)
            self.assertIn("Ran 1 test", run.stderr)

    def test_refuses_outside_its_environment(self):
        env = dict(os.environ, PYTHONPATH=cli.TOOL_DIR, PYTHONDONTWRITEBYTECODE="1")
        run = subprocess.run([sys._base_executable, "-B", "-m", "claude_render_tool", "--version"],
                             env=env, capture_output=True, text=True, cwd=self.tmp)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)

    def test_no_bytecode_in_the_asset_folder(self):
        self.assertEqual([base for base, _, _ in os.walk(cli.TOOL_DIR) if base.endswith("__pycache__")], [])


class RequireMain(Base):
    def setUp(self):
        super().setUp()
        self.top = os.path.join(self.tmp, "src")
        self.tool_dir = os.path.join(self.top, "render")
        shutil.copytree(cli.TOOL_DIR, self.tool_dir)
        self.put(".gitignore", "ignored.md\n", self.top)
        self.git("init", "-q", "-b", "main")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def git(self, *args):
        subprocess.run(["git", "-C", self.top, "-c", "user.name=t", "-c", "user.email=t@localhost",
                        "-c", "commit.gpgsign=false",
                        # background housekeeping would change .git while a test compares folder snapshots
                        "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "core.fsmonitor=false", *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "c")

    def check(self):
        outputs, sources = source.render(self.profile)
        gitcheck.require_main(self.profile, sources, self.tool_dir)

    def refuses(self, fragment):
        with self.assertRaises(source.Refused) as caught:
            self.check()
        self.assertIn(fragment, str(caught.exception))

    def test_clean_main_passes(self):
        self.check()

    def test_commit_not_on_main(self):
        self.put("project-rules/rule.md", "x {{ROOT}}")
        self.commit()
        self.refuses("not equal to origin/main")

    def test_uncommitted_and_untracked(self):
        self.put("project-rules/rule.md", "x {{ROOT}}")
        self.refuses("uncommitted")
        self.git("checkout", "-q", "--", ".")
        self.put("modules/stray.md", "x")
        self.refuses("uncommitted")
        os.remove(os.path.join(self.root, "modules", "stray.md"))
        self.put("extra.py", "x", self.tool_dir)
        self.refuses("uncommitted")

    def test_ignored_and_assume_unchanged_sources(self):
        self.put("project-rules/ignored.md", "x")
        self.edit_profile("  - rule.md\n", "  - rule.md\n  - ignored.md\n")
        self.git("add", "claude/profiles")
        self.git("commit", "-qm", "p")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.refuses("git cat-file failed")
        with open(os.path.join(self.profile, "profile.yaml")) as handle:
            text = handle.read()
        self.put("profiles/p/profile.yaml", text.replace("  - ignored.md\n", ""))
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("update-index", "--assume-unchanged", "claude/project-rules/rule.md")
        self.put("project-rules/rule.md", "hidden {{ROOT}}")
        self.refuses("differs from the commit")

    def test_running_tool_must_be_the_checkouts(self):
        outputs, sources = source.render(self.profile)
        with self.assertRaises(source.Refused):
            gitcheck.require_main(self.profile, sources, cli.TOOL_DIR)

    def test_tool_in_a_nested_checkout_is_refused(self):
        nested = os.path.join(self.top, "nested")
        shutil.copytree(self.tool_dir, os.path.join(nested, "render"))
        subprocess.run(["git", "init", "-q", nested], check=True, capture_output=True)
        outputs, sources = source.render(self.profile)
        with self.assertRaises(source.Refused):
            gitcheck.require_main(self.profile, sources, os.path.join(nested, "render"))

    def test_ignored_copy_of_the_tool_is_refused(self):
        self.put(".gitignore", "ignored.md\nspare/\n", self.top)
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        spare = shutil.copytree(self.tool_dir, os.path.join(self.top, "spare"))
        outputs, sources = source.render(self.profile)
        with self.assertRaises(source.Refused) as caught:
            gitcheck.require_main(self.profile, sources, spare)
        self.assertIn("git cat-file failed", str(caught.exception))

    def test_apply_flag_refuses_and_writes_nothing(self):
        before = snapshot(self.tmp)
        code, text = self.tool("apply", "--require-main")  # the running tool is not in this checkout
        self.assertEqual(code, 2, text)
        self.assertEqual(snapshot(self.tmp), before)
