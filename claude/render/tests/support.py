"""A throwaway source tree, target and HOME for each test."""

import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from claude_render_tool import cli

PROFILE = """schema_version: 1
modules:
  - head
  - needs-head
  - slotted
agents:
  - helper
agent_parts:
  - extra
project_rules:
  - rule.md
values:
  ROOT: "~/code"
"""


def module(name, body, placeholders=(), requires=()):
    def listed(items):
        return " []" if not items else "".join("\n  - " + i for i in items)

    return (f"---\nname: {name}\nversion: 0.1.0\nplaceholders:{listed(placeholders)}\n"
            f"requires:{listed(requires)}\n---\n{body}")


def part(name, body, placeholders=()):
    listed = " []" if not placeholders else "".join("\n  - " + i for i in placeholders)
    return f"---\nname: {name}\nversion: 0.1.0\nplaceholders:{listed}\n---\n{body}"


def snapshot(folder):
    """Every entry below `folder`: path, kind, content and modification time. None when it does not exist."""
    if not os.path.lexists(folder):
        return None
    seen = {}
    for base, dirs, files in os.walk(folder):
        for name in dirs + files:
            path = os.path.join(base, name)
            rel = os.path.relpath(path, folder)
            if os.path.islink(path):
                seen[rel] = ("link", os.readlink(path))
            elif os.path.isdir(path):
                seen[rel] = ("dir",)
            else:
                with open(path, "rb") as handle:
                    seen[rel] = ("file", handle.read(), os.stat(path).st_mtime_ns)
    return seen


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = os.path.realpath(temp.name)
        home = os.path.join(self.tmp, "home")
        os.mkdir(home)
        patch = mock.patch.dict(os.environ, {"HOME": home})
        patch.start()
        self.addCleanup(patch.stop)
        self.root = os.path.join(self.tmp, "src", "claude")
        self.profile = os.path.join(self.root, "profiles", "p")
        self.target = os.path.join(self.tmp, "target")
        self.put("modules/head.md", module("head", "# Title\n\n"))
        self.put("modules/needs-head.md", module("needs-head", "Code is in {{ROOT}}.\n\n", ["ROOT"], ["head"]))
        self.put("modules/slotted.md", module("slotted", "## Slot\n{{part:note}}\n- last\n"))
        self.put("agent-parts/note.md", part("note", "- noted in {{ROOT}}\n", ["ROOT"]))
        self.put("agents/helper.md", "---\nname: helper\n---\n\nWork in {{ROOT}}/x.\n{{part:extra}}\n\nEnd.\n")
        self.put("agent-parts/extra.md", part("extra", "\n9. Host of {{ROOT}}.\n", ["ROOT"]))
        self.put("project-rules/rule.md", "Rule for {{ROOT}}, no newline at end")
        self.put("profiles/p/profile.yaml", PROFILE)

    def put(self, rel, text, base=None):
        path = os.path.join(base or self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", newline="") as handle:
            handle.write(text)
        return path

    def get(self, rel):
        with open(os.path.join(self.target, rel), newline="") as handle:
            return handle.read()

    def edit_profile(self, old, new):
        self.assertIn(old, PROFILE)
        self.put("profiles/p/profile.yaml", PROFILE.replace(old, new, 1))

    def run_tool(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def tool(self, command, *extra):
        profile = [] if command == "uninstall" else ["--profile", self.profile]
        return self.run_tool(command, *profile, "--target", self.target, *extra)

    def ok(self, command, *extra):
        code, text = self.tool(command, *extra)
        self.assertEqual(code, 0, text)
        return text

    def refused(self, command, fragment):
        """Exit 2, the reason named, and not one byte or time stamp changed anywhere in the test folder."""
        before = snapshot(self.tmp)
        code, text = self.tool(command)
        self.assertEqual(code, 2, text)
        self.assertIn(fragment, text)
        self.assertEqual(snapshot(self.tmp), before)
