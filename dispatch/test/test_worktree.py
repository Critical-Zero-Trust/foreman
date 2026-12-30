"""Tests for where the repository root is: a `.git` folder or a `gitdir:` file (a git worktree).

Run:  python3 -m unittest discover -s dispatch/test -v
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from test_seam import Base, put


class Roots(Base):
    def git(self, cwd, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                       cwd=cwd, env=self.env(GIT_CONFIG_NOSYSTEM="1"), check=True,
                       capture_output=True)

    def checkout(self):
        main = os.path.join(self.tmp, "main")
        os.makedirs(main)
        self.git(main, "init", "-q")
        put(os.path.join(main, "marker.txt"), "main\n")
        self.git(main, "add", "marker.txt")
        self.git(main, "commit", "-q", "-m", "m")
        return main

    def worktree(self, main, path, branch):
        self.git(main, "worktree", "add", "-q", "-b", branch, path)
        put(os.path.join(path, "marker.txt"), branch + "\n")
        return path

    def run_check(self, base):
        """Run `cat marker.txt` for an effort folder under `base`; give the check's output."""
        cfg = self.config(effort_roots=[os.path.join(base, "efforts")])
        did, folder = self.dispatched(cfg, "cat marker.txt", {"exit": 0})
        r = self.run_tool("confirm", did, "--run", DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.result(folder)["stdout_tail"].strip()

    def test_worktree_nested_in_the_main_checkout(self):
        main = self.checkout()
        nested = self.worktree(main, os.path.join(main, ".wt", "nested"), "nested")
        self.assertEqual(self.run_check(nested), "nested")

    def test_worktree_beside_the_main_checkout(self):
        main = self.checkout()
        sibling = self.worktree(main, os.path.join(self.tmp, "sibling"), "sibling")
        self.assertEqual(self.run_check(sibling), "sibling")

    def test_main_checkout(self):
        self.assertEqual(self.run_check(self.checkout()), "main")

    def leave_every_repository(self):
        """Move this test's files out of any repository that holds the temporary folder."""
        def inside_one(path):
            while os.path.dirname(path) != path:
                if os.path.exists(os.path.join(path, ".git")):
                    return True
                path = os.path.dirname(path)
            return False

        if not inside_one(self.tmp):
            return
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="dctl-test-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.cwd = os.path.join(self.tmp, "cwd")
        os.makedirs(self.home)
        os.makedirs(self.cwd)
        if inside_one(self.tmp):
            self.skipTest("no temporary folder outside a repository")

    def test_no_repository_runs_in_the_effort_folder(self):
        self.leave_every_repository()
        cfg = self.config()
        did, folder = self.dispatched(cfg, "pwd -P", {"exit": 0})
        self.run_tool("confirm", did, "--run", DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(self.result(folder)["stdout_tail"].strip(), folder)

    def test_dead_path_is_refused_inside_a_nested_worktree(self):
        main = self.checkout()
        nested = self.worktree(main, os.path.join(main, ".wt", "nested"), "nested")
        cfg = self.config(effort_roots=[os.path.join(nested, "efforts")])
        r = self.run_tool("dispatch", "--slug", "t", "--kind", "k", "--mode", "A", "--model", "m",
                          "--agent", "worker", "--check-cmd",
                          "cat efforts/20200101-other/artifacts/x.txt",
                          "--expect", json.dumps({"exit": 0}), DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-SEAL-DEAD-PATH", r.stdout + r.stderr)

    def test_a_stray_git_file_does_not_move_the_check(self):
        main = self.checkout()
        for name, content in (("empty", ""), ("garbage", "not a git file\n")):
            with self.subTest(name):
                stray = os.path.join(main, name)
                put(os.path.join(stray, ".git"), content)
                put(os.path.join(stray, "marker.txt"), name + "\n")
                self.assertEqual(self.run_check(stray), "main")

    def test_a_git_folder_in_the_effort_folder_is_ignored(self):
        main = self.checkout()
        cfg = self.config(effort_roots=[os.path.join(main, "efforts")])
        for slug, name, content in (("folder", os.path.join(".git", "HEAD"), "x\n"),
                                    ("file", ".git", "gitdir: elsewhere\n")):
            with self.subTest(slug):
                did, folder = self.dispatched(cfg, "cat marker.txt", {"exit": 0}, slug=slug)
                put(os.path.join(folder, name), content)
                put(os.path.join(folder, "marker.txt"), "the worker's own\n")
                self.run_tool("confirm", did, "--run", DISPATCHCTL_CONFIG=cfg)
                self.assertEqual(self.result(folder)["stdout_tail"].strip(), "main")

    def test_the_quickstart_check_is_not_moved_by_a_git_folder(self):
        """The README Quickstart: efforts inside a repository, a relative path in the check."""
        demo = self.checkout()
        cfg = self.config(effort_roots=[os.path.join(demo, "efforts")])
        did, folder = self.dispatched(cfg, "test -f hello.txt && echo ok",
                                      {"exit": 0, "stdout_contains": "ok"}, slug="hello")
        sealed = dict(line.split("=", 1) for line in self.seal_output.splitlines()
                      if line.startswith("check_sha256="))["check_sha256"]
        # The worker does not do the work: it makes its effort folder look like the repository.
        os.makedirs(os.path.join(folder, ".git"))
        put(os.path.join(folder, "hello.txt"), "")
        with open(os.path.join(folder, "RETURN.md"), "a") as f:
            f.write("The check passed. PASS.\n")
        r = self.run_tool("confirm", did, "--run", "--sealed", sealed, "--strict",
                          DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIs(self.result(folder)["matched"], False)

    def sealed_with_a_dead_path(self):
        """A record in a nested worktree whose sealed command names another effort folder."""
        main = self.checkout()
        nested = self.worktree(main, os.path.join(main, ".wt", "nested"), "nested")
        cfg = self.config(effort_roots=[os.path.join(nested, "efforts")])
        did, folder = self.dispatched(cfg, "true", {"exit": 0})
        path = os.path.join(folder, "DISPATCH.json")
        with open(path) as f:
            rec = json.load(f)
        rec["acceptance_check"]["command"] = "ls efforts/20200101-other/BRIEF.md"
        put(path, json.dumps(rec))
        return cfg, did, folder

    def test_lint_flags_a_dead_path_inside_a_nested_worktree(self):
        cfg, did, _ = self.sealed_with_a_dead_path()
        r = self.run_tool("lint", DISPATCHCTL_CONFIG=cfg)
        self.assertIn(f"L-D5 {did}", r.stdout)

    def test_amend_check_works_inside_a_nested_worktree(self):
        cfg, did, folder = self.sealed_with_a_dead_path()
        fixed = f"ls efforts/{os.path.basename(folder)}/BRIEF.md"
        r = self.run_tool("amend-check", did, "--command", fixed, "--reason", "r",
                          DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tool("confirm", did, "--run", DISPATCHCTL_CONFIG=cfg)
        self.assertIs(self.result(folder)["matched"], True, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
