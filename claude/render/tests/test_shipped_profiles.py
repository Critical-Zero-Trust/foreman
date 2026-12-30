"""The example profile that ships with the tool renders, and its text is complete on its own.

The profiles are found beside the tool: the folder above it holds `modules/` and `profiles/`. A missing example profile is a failure, not a skip.
"""

import os
import shutil
import tempfile
import unittest

from claude_render_tool import cli, source

ROOT = os.path.dirname(cli.TOOL_DIR)
EXAMPLE = os.path.join(ROOT, "profiles", "example")


class Tree(unittest.TestCase):
    def copy_of_the_tree(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        copy = os.path.join(temp.name, "sources")
        for folder in ("modules", "agents", "agent-parts", "project-rules", "profiles"):
            if os.path.isdir(os.path.join(ROOT, folder)):
                shutil.copytree(os.path.join(ROOT, folder), os.path.join(copy, folder))
        return copy

    def assert_requires(self, profile, dropped):
        root = self.copy_of_the_tree()
        path = os.path.join(root, "profiles", profile, "profile.yaml")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn(f"  - {dropped}\n", text)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text.replace(f"  - {dropped}\n", ""))
        with self.assertRaises(source.Refused) as caught:
            source.render(os.path.dirname(path))
        self.assertIn(f"requires {dropped}", str(caught.exception))


class Example(Tree):
    def test_example_renders_the_same_without_the_parts(self):
        root = self.copy_of_the_tree()
        shutil.rmtree(os.path.join(root, "agent-parts"), ignore_errors=True)
        outputs, _ = source.render(os.path.join(root, "profiles", "example"))
        self.assertEqual(outputs, source.render(EXAMPLE)[0])
        self.assertIn("CLAUDE.md", outputs)
        for rel, data in outputs.items():
            text = data.decode("utf-8")
            self.assertNotIn("{{", text, rel)
            if rel.startswith("agents/"):
                self.assertNotIn("\n\n\n", text, rel)

    def test_example_modules_that_cite_another_require_it(self):
        self.assert_requires("example", "token-budget")
