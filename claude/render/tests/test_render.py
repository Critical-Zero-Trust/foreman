import hashlib
import json
import os

from .support import PROFILE, Base, module, part, snapshot


class Render(Base):
    def test_output(self):
        self.ok("apply")
        self.assertEqual(self.get("CLAUDE.md"), "# Title\n\nCode is in ~/code.\n\n"
                         "## Slot\n- last\n")
        self.assertEqual(self.get("agents/helper.md"), "---\nname: helper\n---\n\nWork in ~/code/x.\n\n9. Host of ~/code.\n\nEnd.\n")
        self.assertEqual(self.get("templates/project-rules/rule.md"), "Rule for ~/code, no newline at end")

    def test_unselected_part_leaves_no_gap(self):
        self.edit_profile("agent_parts:\n  - extra", "agent_parts: []")
        self.ok("apply")
        self.assertEqual(self.get("agents/helper.md"), "---\nname: helper\n---\n\nWork in ~/code/x.\n\nEnd.\n")

    def test_selected_part_in_a_module(self):
        self.edit_profile("  - extra\n", "  - extra\n  - note\n")
        self.ok("apply")
        self.assertEqual(self.get("CLAUDE.md"), "# Title\n\nCode is in ~/code.\n\n## Slot\n- noted in ~/code\n- last\n")

    def test_value_used_only_by_an_unselected_part_is_unused(self):
        self.put("agent-parts/extra.md", part("extra", "{{HOST}}\n", ["HOST"]))
        self.edit_profile('"~/code"\n', '"~/code"\n  HOST: "h"\n')
        self.ok("apply")
        with open(os.path.join(self.profile, "profile.yaml")) as handle:
            text = handle.read()
        self.put("profiles/p/profile.yaml", text.replace("agent_parts:\n  - extra", "agent_parts: []"))
        self.refused("apply", "unused or unknown value: HOST")

    def test_unselected_part_needs_no_file(self):
        os.remove(os.path.join(self.root, "agent-parts", "extra.md"))
        os.remove(os.path.join(self.root, "agent-parts", "note.md"))
        os.rmdir(os.path.join(self.root, "agent-parts"))
        self.refused("apply", "unknown or missing part: extra")  # selected and missing still refuses
        self.edit_profile("agent_parts:\n  - extra", "agent_parts: []")
        self.ok("apply")
        self.assertEqual(self.get("agents/helper.md"), "---\nname: helper\n---\n\nWork in ~/code/x.\n\nEnd.\n")

    def test_deterministic(self):
        other = os.path.join(self.tmp, "other")
        self.assertEqual(self.ok("plan"), self.ok("plan"))
        self.ok("apply")
        self.assertEqual(self.run_tool("apply", "--profile", self.profile, "--target", other)[0], 0)
        for rel in ("CLAUDE.md", "agents/helper.md", "templates/project-rules/rule.md"):
            with open(os.path.join(other, rel), newline="") as handle:
                self.assertEqual(handle.read(), self.get(rel))

    def test_value_is_not_expanded_again_and_crlf_is_kept(self):
        self.put("project-rules/rule.md", "a {{ROOT}}\r\nb\r\n")
        self.edit_profile('"~/code"', '"{ROOT} \\\\1"')
        self.ok("apply")
        self.assertEqual(self.get("templates/project-rules/rule.md"), "a {ROOT} \\1\r\nb\r\n")

    def test_plan_writes_nothing(self):
        before = snapshot(self.tmp)
        text = self.ok("plan")
        self.assertEqual(snapshot(self.tmp), before)
        self.assertIn("create    CLAUDE.md", text)
        self.assertIn("+Code is in ~/code.", text)
        self.put("CLAUDE.md", "old\n", self.target)
        before = snapshot(self.tmp)
        self.assertIn("-old", self.ok("plan"))
        self.assertEqual(snapshot(self.tmp), before)


class Refusals(Base):
    """Each case is tried with plan and apply, on an absent target and on one already applied."""

    def both(self, fragment):
        for command in ("plan", "apply"):
            self.refused(command, fragment)

    def test_missing_value(self):
        self.edit_profile('values:\n  ROOT: "~/code"', "values: {}")
        self.both("unresolved placeholder {{ROOT}}")

    def test_malformed_placeholder(self):
        self.put("project-rules/rule.md", "{{ROOT}} {{ root }}")
        self.both("unresolved placeholder")

    def test_unused_value(self):
        self.edit_profile('"~/code"\n', '"~/code"\n  EXTRA: "x"\n')
        self.both("unused or unknown value: EXTRA")

    def test_value_holding_a_placeholder(self):
        self.edit_profile('"~/code"', '"{{ROOT}}"')
        self.both("without")

    def test_values_that_would_break_the_text(self):
        cases = {'""': "empty or blank", '"   "': "empty or blank", '"a\\nb"': "line break", '"a\\n"': "line break",
                 '"a\\rb"': "line break", '"a\\u2028b"': "line break", '"a\\u0000b"': "NUL",
                 '"\\ud800"': "surrogate", '"a}}"': "without", '"{{a"': "without", "5": "not text"}
        for written, reason in cases.items():
            with self.subTest(written):
                self.edit_profile('"~/code"', written)
                self.both(reason)

    def test_a_name_with_a_newline(self):
        self.edit_profile("  - helper\n", '  - "helper\\n"\n')
        self.both("plain file names")

    def test_deeply_nested_profile(self):
        self.put("profiles/p/profile.yaml", "".join(" " * i + "k:\n" for i in range(3000)))
        self.both("profile.yaml")

    def test_missing_module(self):
        self.edit_profile("  - slotted\n", "  - slotted\n  - absent\n")
        self.both("unknown or missing module: absent")

    def test_unmet_requires(self):
        self.edit_profile("  - head\n", "")
        self.both("requires head")

    def test_duplicate_module(self):
        self.edit_profile("  - slotted\n", "  - slotted\n  - slotted\n")
        self.both("duplicate entry in modules")

    def test_header_placeholders_differ(self):
        self.put("modules/head.md", module("head", "{{ROOT}}\n"))
        self.both("differ from those in the body")

    def test_header_name_differs(self):
        self.put("modules/head.md", module("other", "x\n"))
        self.both("bad module header")

    def test_agent_front_matter_placeholder(self):
        self.put("agents/helper.md", "---\nname: {{ROOT}}\n---\nx\n")
        self.both("front matter must be literal")

    def test_missing_agent_and_rule(self):
        os.remove(os.path.join(self.root, "agents", "helper.md"))
        self.both("source file not found")

    def test_unknown_part_in_profile(self):
        self.edit_profile("  - extra\n", "  - extra\n  - absent\n")
        self.both("unknown or missing part: absent")

    def test_unused_part(self):
        self.put("agent-parts/spare.md", part("spare", "x\n"))
        self.edit_profile("  - extra\n", "  - extra\n  - spare\n")
        self.both("unused part: spare")

    def test_part_named_twice_and_marker_inside_a_line(self):
        self.put("agents/helper.md", "---\nname: helper\n---\n{{ROOT}}\n{{part:extra}}\n{{part:extra}}\n")
        self.both("named twice")
        self.put("agents/helper.md", "---\nname: helper\n---\n{{ROOT}} {{part:extra}}\n")
        self.both("unresolved placeholder")

    def test_bad_part_header_and_duplicate_part(self):
        self.edit_profile("  - extra\n", "  - extra\n  - extra\n")
        self.both("duplicate entry in agent_parts")
        self.put("profiles/p/profile.yaml", PROFILE)
        self.put("agent-parts/extra.md", part("other", "x\n"))
        self.both("bad part header")

    def test_name_escaping(self):
        for old, new in (("  - helper", "  - ../../escape"), ("  - rule.md", "  - ../rule.md"),
                         ("  - rule.md", "  - /etc/hosts")):
            self.edit_profile(old, new)
            self.both("plain file names")

    def test_symlinked_source(self):
        path = os.path.join(self.root, "project-rules", "rule.md")
        os.remove(path)
        os.symlink(self.put("elsewhere", "x", self.tmp), path)
        self.both("symlinks are refused")

    def test_symlink_at_output_file(self):
        outside = self.put("outside", "keep\n", self.tmp)
        os.makedirs(self.target)
        os.symlink(outside, os.path.join(self.target, "CLAUDE.md"))
        self.both("symlink at an output path")

    def test_symlink_at_output_folder(self):
        os.makedirs(self.target)
        os.makedirs(os.path.join(self.tmp, "outside"))
        for name in ("agents", "templates", ".claude-render"):
            link = os.path.join(self.target, name)
            os.symlink(os.path.join(self.tmp, "outside"), link)
            self.refused("apply", "symlink at an output path")
            os.remove(link)

    def test_folder_at_output_file_and_file_at_output_folder(self):
        os.makedirs(os.path.join(self.target, "CLAUDE.md"))
        self.both("not a regular file")
        os.rmdir(os.path.join(self.target, "CLAUDE.md"))
        self.put("agents", "x", self.target)
        self.refused("apply", "folder")

    def test_damaged_and_escaping_state(self):
        victim = self.put("victim", "keep\n", self.tmp)
        for state in ("{broken", '{"files": {"../victim": {"sha256": "x", "wrote": true, "original": null}}}',
                      '{"files": {"a": {"sha256": "x", "wrote": true, "original": "../victim"}}}'):
            self.put(".claude-render/state.json", state, self.target)
            for command in ("plan", "apply", "uninstall"):
                code, _ = self.tool(command)
                self.assertEqual(code, 2, (command, state))
            self.assertTrue(os.path.exists(victim))
            self.assertIsNone(snapshot(os.path.join(self.target, "agents")))

    def test_corrupt_state_is_refused_not_raised(self):
        good = '"sha256": "x", "wrote": true, "original": null'
        for state in ("[" * 100000, "null", '{"files": []}', '{"files": {"agents/a": 1}}',
                      '{"files": {"agents/\\ud800": {%s}}}' % good,
                      '{"files": {"agents/a": {"sha256": "x", "wrote": true, "original": ".claude-render/backups/1/\\u0000"}}}',
                      '{"files": {"agents/a": {%s, "undo": 3}}}' % good):
            with self.subTest(state[:60]):
                self.put(".claude-render/state.json", state, self.target)
                for command in ("plan", "apply", "uninstall"):
                    self.refused(command, "state file is damaged")

    def test_state_naming_a_file_the_tool_cannot_render(self):
        data = "keep\n"
        self.put("settings.json", data, self.target)
        for rel in ("settings.json", "agents/sub/x", "templates/x", "hooks/x.py"):
            entry = {"sha256": hashlib.sha256(data.encode()).hexdigest(), "wrote": True, "original": None}
            self.put(".claude-render/state.json", json.dumps({"files": {rel: entry}}), self.target)
            self.put(rel, data, self.target)
            self.refused("uninstall", "state file is damaged")
            self.assertEqual(self.get(rel), data)

    def test_target_is_required(self):
        for command in ("plan", "apply"):
            with self.assertRaises(SystemExit) as caught:
                self.run_tool(command, "--profile", self.profile)
            self.assertEqual(caught.exception.code, 2)
        with self.assertRaises(SystemExit):
            self.run_tool("uninstall")
        self.assertEqual(self.run_tool("apply", "--profile", self.profile, "--target", "")[0], 2)
        self.assertEqual(os.listdir(os.path.join(self.tmp, "home")), [])
