"""Tests for the hook points of `Extension`, which a script passes to main(extension=...).

Run:  python3 -m unittest discover -s dispatch/test -v
DCTL_DIR=<folder> tests the tool in another folder.
Every test uses a throwaway HOME, so no real configuration or record is ever read.
"""
import json
import os
import sys
import unittest

from test_seam import TOOL_DIR, Base, put

ADAPTER = """\
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, %r)
import dispatchctl


class Ticket(dispatchctl.Extension):
    folder_options = ("--project",)

    def add_arguments(self, command, parser):
        if command == "dispatch":
            parser.add_argument("--ticket")

    def record_fields(self, args):
        if args.ticket == "bad":
            raise SystemExit("refused: bad ticket")
        return {"ticket": args.ticket}

    def seal_fields(self, record):
        return {"sealed_ticket": "sealed " + record["ticket"]}

    def lint(self, record):
        return [("X-1", "ticket " + record["ticket"])]

    def audit_lines(self):
        return ["first extra line", "second extra line"]


sys.exit(dispatchctl.main(extension=Ticket()))
"""


class Hooks(Base):
    def setUp(self):
        super().setUp()
        self.cfg = self.config()
        self.adapter = [sys.executable, put(os.path.join(self.tmp, "adapter.py"), ADAPTER % TOOL_DIR)]

    def adapted(self, *args):
        return self.run_tool(*args, cmd=self.adapter, DISPATCHCTL_CONFIG=self.cfg)

    def dispatch(self, ticket, check="true"):
        return self.adapted("dispatch", "--slug", "t", "--kind", "generic", "--mode", "A", "--model", "m",
                            "--agent", "worker", "--check-cmd", check, "--expect", '{"exit":0}',
                            "--ticket", ticket)

    def made(self, check="true"):
        r = self.dispatch("T1", check)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        _, did, folder = r.stdout.splitlines()[0].split(" ", 2)
        return did, folder

    def record(self, folder):
        with open(os.path.join(folder, "DISPATCH.json")) as f:
            return json.load(f)

    def test_add_arguments_and_record_fields(self):
        _, folder = self.made()
        self.assertEqual(self.record(folder)["ticket"], "T1")

    def test_record_fields_runs_before_anything_is_written(self):
        r = self.dispatch("bad")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("refused: bad ticket", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "efforts")))

    def test_seal_fields(self):
        did, folder = self.made()
        self.assertNotIn("sealed_ticket", self.record(folder))
        r = self.adapted("seal", did)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.record(folder)["sealed_ticket"], "sealed T1")

    def test_lint(self):
        did, _ = self.made()
        r = self.adapted("lint")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"X-1 {did}: ticket T1", r.stdout.splitlines())
        self.assertIn("lint: 1 finding(s)", r.stdout)

    def test_audit_lines(self):
        r = self.adapted("audit")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2:], ["first extra line", "second extra line"])

    def test_folder_options(self):
        project = os.path.join(self.tmp, "project")
        put(os.path.join(project, "out", "result.txt"), "x\n")
        did, folder = self.dispatched(self.cfg, f"echo --project {project}", {"exit": 0})
        path = os.path.join(folder, "RETURN.md")
        with open(path) as f:
            report = f.read()
        put(path, report.replace("## Evidence\nnone\n", "## Evidence\n`out/result.txt`\n"))
        r = self.adapted("confirm", did)
        self.assertIn("5_evidence_paths_resolve: True", r.stdout, r.stderr)
        # the tool without the extension does not look in that folder
        r = self.run_tool("confirm", did, DISPATCHCTL_CONFIG=self.cfg)
        self.assertIn("5_evidence_paths_resolve: False", r.stdout, r.stderr)


if __name__ == "__main__":
    unittest.main()
