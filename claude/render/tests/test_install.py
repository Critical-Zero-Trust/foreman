import os
from unittest import mock

from claude_render_tool import install

from .support import PROFILE, Base, snapshot

HELPER = "agents/helper.md"


class Apply(Base):
    def test_identical_is_not_rewritten_or_counted(self):
        self.ok("apply")
        before = snapshot(self.target)
        text = self.ok("apply")
        self.assertIn("0 written, 3 already identical", text)
        after = snapshot(self.target)
        self.assertEqual({k: v for k, v in after.items() if not k.endswith("state.json")},
                         {k: v for k, v in before.items() if not k.endswith("state.json")})

    def test_replaced_content_is_backed_up(self):
        self.put("CLAUDE.md", "mine\n", self.target)
        os.chmod(os.path.join(self.target, "CLAUDE.md"), 0o600)
        self.assertIn("3 written", self.ok("apply"))
        backups = [v[1] for k, v in snapshot(self.target).items() if "backups" in k and v[0] == "file"]
        self.assertEqual(backups, [b"mine\n"])
        self.assertEqual(os.stat(os.path.join(self.target, "CLAUDE.md")).st_mode & 0o777, 0o600)

    def test_refuses_everything_after_an_edit(self):
        self.ok("apply")
        self.put(HELPER, "edited\n", self.target)
        self.put("project-rules/rule.md", "new {{ROOT}}\n")  # an unrelated file would change too
        self.refused("apply", "changed since the last apply: " + HELPER)
        self.assertIn("apply would refuse", self.ok("plan"))

    def test_refuses_after_a_delete(self):
        self.ok("apply")
        os.remove(os.path.join(self.target, HELPER))
        self.refused("apply", "changed since the last apply")

    def test_edit_that_equals_the_render_is_accepted(self):
        self.ok("apply")
        self.put("project-rules/rule.md", "ported {{ROOT}}\n")
        self.put("templates/project-rules/rule.md", "ported ~/code\n", self.target)
        self.assertIn("0 written", self.ok("apply"))
        self.ok("uninstall")
        self.assertEqual(self.get("templates/project-rules/rule.md"), "ported ~/code\n")

    def test_interrupted_apply_can_be_run_again(self):
        self.put("CLAUDE.md", "mine\n", self.target)
        self.ok("apply")
        self.put("modules/head.md", "---\nname: head\nversion: 0.2.0\nplaceholders: []\nrequires: []\n---\n# New\n")
        self.put("agents/helper.md", "---\nname: helper\n---\nsecond {{ROOT}}\n{{part:extra}}\n")
        real = install.write_atomic

        def fail_on_agent(path, data, mode=None):
            if path.endswith("helper.md") and "backups" not in path:
                raise OSError("disk full")
            real(path, data, mode)

        with mock.patch.object(install, "write_atomic", fail_on_agent):
            self.assertEqual(self.tool("apply")[0], 2)
        self.assertIn("# New", self.get("CLAUDE.md"))
        self.ok("apply")
        self.assertIn("second", self.get(HELPER))
        self.ok("uninstall")
        self.assertEqual(self.get("CLAUDE.md"), "mine\n")

    def test_interrupted_first_apply_can_be_run_again(self):
        real = install.write_atomic

        def fail_on_agent(path, data, mode=None):
            if path.endswith("helper.md"):
                raise OSError("disk full")
            real(path, data, mode)

        with mock.patch.object(install, "write_atomic", fail_on_agent):
            self.assertEqual(self.tool("apply")[0], 2)
        self.ok("apply")
        self.ok("uninstall")
        self.assertIsNone(snapshot(os.path.join(self.target, "agents")))
        self.assertFalse(os.path.exists(os.path.join(self.target, "CLAUDE.md")))

    def test_read_only_folder_refuses_before_any_write(self):
        folder = os.path.join(self.target, "templates")
        os.makedirs(folder)
        os.chmod(folder, 0o500)
        self.addCleanup(os.chmod, folder, 0o700)
        self.refused("apply", "not writable")

    def test_dropped_file_is_left_in_place(self):
        self.ok("apply")
        self.edit_profile("agents:\n  - helper\nagent_parts:\n  - extra", "agents: []\nagent_parts: []")
        self.assertIn("orphan", self.ok("plan"))
        self.ok("apply")
        self.assertTrue(os.path.exists(os.path.join(self.target, HELPER)))
        self.ok("uninstall")
        self.assertFalse(os.path.exists(os.path.join(self.target, HELPER)))


class Uninstall(Base):
    def interrupted_uninstall(self):
        """Apply over one file of the user's, then stop uninstall after CLAUDE.md is back and before agents/ is done."""
        self.put("CLAUDE.md", "mine\n", self.target)
        self.ok("apply")
        real = os.remove

        def fail_on_agent(path):
            if path.endswith("helper.md"):
                raise OSError("stopped")
            real(path)

        with mock.patch.object(install.os, "remove", fail_on_agent):
            self.assertEqual(self.tool("uninstall")[0], 2)
        self.assertEqual(self.get("CLAUDE.md"), "mine\n")

    def test_resumes_without_reporting_its_own_work_as_edits(self):
        self.interrupted_uninstall()
        self.assertNotIn("CHANGED", self.ok("plan"))
        text = self.ok("uninstall")
        self.assertNotIn("edited", text)
        self.assertIn("restored  CLAUDE.md", text)
        self.assertEqual(self.get("CLAUDE.md"), "mine\n")
        for gone in (HELPER, "agents", "templates", ".claude-render/state.json"):
            self.assertFalse(os.path.exists(os.path.join(self.target, gone)), gone)

    def test_apply_after_an_interrupted_uninstall(self):
        self.interrupted_uninstall()
        self.ok("apply")
        self.ok("uninstall")
        self.assertEqual(self.get("CLAUDE.md"), "mine\n")
        self.assertFalse(os.path.exists(os.path.join(self.target, HELPER)))

    def test_an_edit_made_after_an_interrupted_uninstall_is_still_an_edit(self):
        self.interrupted_uninstall()
        self.put("CLAUDE.md", "newer\n", self.target)
        self.refused("apply", "changed since the last apply: CLAUDE.md")
        self.assertIn("left      CLAUDE.md (edited", self.ok("uninstall"))
        self.assertEqual(self.get("CLAUDE.md"), "newer\n")

    def drop_helper(self):
        self.edit_profile("agents:\n  - helper\nagent_parts:\n  - extra", "agents: []\nagent_parts: []")

    def test_own_file_at_a_dropped_and_deleted_path_does_not_block(self):
        self.put(HELPER, "ORIG\n", self.target)
        self.ok("apply")
        rendered = self.get(HELPER)
        self.drop_helper()
        os.remove(os.path.join(self.target, HELPER))
        self.ok("apply")
        for own in ("my own\n", rendered):  # also when it happens to equal what the tool last wrote
            with self.subTest(own[:6]):
                self.put(HELPER, own, self.target)
                self.assertNotIn("CHANGED", self.ok("plan"))
                self.ok("apply")
                self.ok("apply")
        self.assertIn("put there after the profile dropped it; the earlier content is in", self.ok("uninstall"))
        self.assertEqual(self.get(HELPER), rendered)

    def test_dropped_file_replaced_before_the_next_apply_does_not_block(self):
        self.ok("apply")
        self.drop_helper()
        self.put(HELPER, "my own\n", self.target)
        self.ok("apply")
        self.ok("uninstall")
        self.assertEqual(self.get(HELPER), "my own\n")

    def test_original_survives_drop_delete_and_add_back(self):
        self.put(HELPER, "ORIG\n", self.target)
        self.ok("apply")
        self.edit_profile("agents:\n  - helper\nagent_parts:\n  - extra", "agents: []\nagent_parts: []")
        os.remove(os.path.join(self.target, HELPER))
        self.ok("apply")
        self.put("profiles/p/profile.yaml", PROFILE)
        self.ok("apply")
        self.ok("uninstall")
        self.assertEqual(self.get(HELPER), "ORIG\n")

    def test_restores_the_first_content_and_removes_what_it_created(self):
        self.put("CLAUDE.md", "mine\n", self.target)
        self.put("keep.txt", "other\n", self.target)
        self.ok("apply")
        self.put("modules/head.md", "---\nname: head\nversion: 0.2.0\nplaceholders: []\nrequires: []\n---\n# New\n")
        self.ok("apply")
        self.ok("uninstall")
        self.assertEqual(self.get("CLAUDE.md"), "mine\n")
        self.assertEqual(self.get("keep.txt"), "other\n")
        for gone in (HELPER, "agents", "templates", ".claude-render/state.json"):
            self.assertFalse(os.path.exists(os.path.join(self.target, gone)), gone)
        self.assertIn("nothing to uninstall", self.ok("uninstall"))

    def test_leaves_an_edited_file_with_a_message(self):
        self.ok("apply")
        self.put(HELPER, "edited\n", self.target)
        text = self.ok("uninstall")
        self.assertIn("left      agents/helper.md (edited since it was written", text)
        self.assertEqual(self.get(HELPER), "edited\n")
        self.assertFalse(os.path.exists(os.path.join(self.target, "CLAUDE.md")))

    def test_leaves_a_file_it_never_wrote(self):
        self.put("agents/helper.md", "---\nname: helper\n---\n\nWork in ~/code/x.\n\n9. Host of ~/code.\n\nEnd.\n", self.target)
        self.ok("apply")
        self.assertIn("not written by this tool", self.ok("uninstall"))
        self.assertTrue(os.path.exists(os.path.join(self.target, HELPER)))

    def test_refuses_symlink_without_touching_anything(self):
        self.ok("apply")
        os.remove(os.path.join(self.target, HELPER))
        os.symlink(self.put("outside", "x\n", self.tmp), os.path.join(self.target, HELPER))
        self.refused("uninstall", "symlink at an output path")
