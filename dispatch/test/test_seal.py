"""Tests for the seal binding (`--sealed`) and `--strict`.

Run:  python3 -m unittest discover -s dispatch/test -v
"""
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import unittest

from test_seam import TOOL, TOOL_DIR, Base, put


def digest(command, expect):
    canon = json.dumps({"command": command, "expect": expect}, sort_keys=True,
                       separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canon.encode()).hexdigest()


def printed_hash(result):
    found = re.findall(r"^check_sha256=(sha256:[0-9a-f]{64})$", result.stdout, re.M)
    return found[0] if found else None


NOTICE = "check not verified against a seal"
EXIT0 = {"exit": 0}


class Sealed(Base):
    def setUp(self):
        super().setUp()
        self.cfg = self.config()

    def tool(self, *args):
        return self.run_tool(*args, DISPATCHCTL_CONFIG=self.cfg)

    def make(self, check="exit 1", expect=EXIT0, slug="t"):
        """(id, folder, the hash the orchestrator keeps)."""
        did, folder = self.dispatched(self.cfg, check, expect, slug=slug)
        return did, folder, digest(check, expect)

    def record(self, folder, **changes):
        path = os.path.join(folder, "DISPATCH.json")
        with open(path) as f:
            rec = json.load(f)
        if changes:
            rec.update(changes)
            put(path, json.dumps(rec))
        return rec

    def forged(self, folder, **extra):
        self.record(folder, acceptance_result=dict(matched=True, wellformed=True, exit=0, **extra))

    def validate(self, did, *flags):
        return self.tool("validate", did, "--verdict", "accepted", "--reviewed-by",
                         "orchestrator", "--note", "n", *flags)

    def assert_changed(self, did, folder, kept):
        """The orchestrator's run refuses, runs nothing, and leaves no result to accept."""
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-CHECK-CHANGED", r.stderr)
        self.assertNotIn("confirmed " + did, r.stdout)
        result = self.result(folder)
        self.assertEqual(sorted(result), ["check_changed", "check_sha256", "matched"])
        self.assertIs(result["matched"], False)
        self.assertIs(result["check_changed"], True)
        self.assertNotEqual(result["check_sha256"], kept)
        self.assertEqual(os.listdir(os.path.join(folder, "artifacts")), [])
        self.assertEqual(self.validate(did, "--sealed", kept).returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(folder, "VALIDATION.md")))


class Attacks(Sealed):
    def test_f3a_command_edited_after_the_seal(self):
        did, folder, kept = self.make()
        self.record(folder, acceptance_check={"command": "true", "expect": EXIT0})
        self.assert_changed(did, folder, kept)

    def test_f3b_expect_edited_after_the_seal(self):
        did, folder, kept = self.make()
        self.record(folder, acceptance_check={"command": "exit 1", "expect": {"exit": 1}})
        self.assert_changed(did, folder, kept)

    def test_f3c_hand_written_amendment(self):
        did, folder, kept = self.make()
        self.record(folder, acceptance_check_amended={"command": "true", "expect": EXIT0,
                                                      "reason": "x"})
        self.assert_changed(did, folder, kept)

    def test_f3d_forged_result_alone(self):
        did, folder, kept = self.make()
        self.forged(folder)
        r = self.validate(did, "--sealed", kept)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-CHECK-CHANGED", r.stderr)
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIs(self.result(folder)["matched"], False)
        self.assertEqual(self.result(folder)["exit"], 1)

    def test_forged_with_the_right_hash_then_the_command_edited(self):
        did, folder, kept = self.make()
        self.forged(folder, check_sha256=kept)
        self.record(folder, acceptance_check={"command": "true", "expect": EXIT0})
        self.assert_changed(did, folder, kept)

    def test_refused_run_does_not_keep_an_earlier_real_result(self):
        did, folder, kept = self.make(check="true")
        self.assertEqual(self.tool("confirm", did, "--run", "--sealed", kept).returncode, 0)
        self.record(folder, acceptance_check={"command": "true ", "expect": EXIT0})
        r = self.tool("confirm", did, "--run", "--sealed", kept)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("at", self.result(folder))
        self.assertIn("returned " + did, self.tool("list").stdout)

    def test_an_empty_hash_is_not_no_hash(self):
        did, folder, _ = self.make(check="true")
        r = self.tool("confirm", did, "--run", "--sealed", "")
        self.assertIn("E-CHECK-CHANGED", r.stderr)
        self.assertEqual(r.returncode, 2)


class AmendCheck(Sealed):
    def dead_path(self):
        """A record sealed with a dead path: (id, folder, its sealed hash, the fixed command)."""
        did, folder, _ = self.make(check="false")
        old = f"false {os.path.dirname(folder)}/20200101-other/x"
        self.record(folder, acceptance_check={"command": old, "expect": EXIT0})
        return did, folder, digest(old, EXIT0), f"false {folder}/x"

    def amend(self, did, command, *flags):
        return self.tool("amend-check", did, "--command", command, "--reason", "path", *flags)

    def test_sealed_refuses_to_bless_an_edited_check(self):
        did, folder, first, new = self.dead_path()
        check = self.record(folder)["acceptance_check"]
        self.record(folder, acceptance_check=dict(check, expect={"exit": 1}))
        r = self.amend(did, new, "--sealed", first)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-CHECK-CHANGED", r.stderr)
        self.assertNotIn("sha256:", r.stdout + r.stderr)
        self.assertNotIn("acceptance_check_amended", self.record(folder))

    def test_a_mismatch_writes_nothing(self):
        did, folder, first, new = self.dead_path()
        with open(os.path.join(folder, "DISPATCH.json"), "rb") as f:
            before = f.read()
        self.assertIn("E-CHECK-CHANGED", self.amend(did, new, "--sealed", "0" * 64).stderr)
        with open(os.path.join(folder, "DISPATCH.json"), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_without_sealed_shows_expect_and_the_notice(self):
        did, _, first, new = self.dead_path()
        r = self.amend(did, new)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('  expect: {"exit": 0}', r.stdout.splitlines())
        self.assertIn(NOTICE, r.stdout.splitlines())
        r = self.amend(did, new, "--sealed", first)
        self.assertNotIn(NOTICE, r.stdout)

    def test_sealed_accepts_the_untouched_check(self):
        did, _, first, new = self.dead_path()
        r = self.amend(did, new, "--sealed", first)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(printed_hash(r), digest(new, EXIT0))

    def test_a_check_without_a_dead_path_needs_no_amendment(self):
        did, folder, _ = self.make(check="false")
        with open(os.path.join(folder, "DISPATCH.json"), "rb") as f:
            before = f.read()
        r = self.amend(did, "true")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-AMEND-NOT-NEEDED " + did, r.stderr)
        with open(os.path.join(folder, "DISPATCH.json"), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_hash_of_the_amended_block_is_always_printed(self):
        did, _, first, new = self.dead_path()
        r = self.amend(did, new)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("amended_from_check_sha256=" + first, r.stdout.splitlines())


class NothingSurvives(Sealed):
    """No way out of `confirm --sealed` leaves a result that `validate` then accepts."""

    def setup_forged(self, check="exit 1"):
        did, folder, kept = self.make(check=check)
        self.forged(folder, check_sha256=kept)
        return did, folder, kept

    def confirm(self, did, kept, code):
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        if code is not None:
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def refused(self, did, folder, kept):
        r = self.validate(did, "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(folder, "VALIDATION.md")))

    def blocked(self, folder):
        path = os.path.join(folder, "RETURN.md")
        with open(path) as f:
            text = f.read().replace("status: done", "status: blocked")
        put(path, text)

    def test_blocked_and_tampered(self):
        did, folder, kept = self.setup_forged()
        self.blocked(folder)
        self.record(folder, acceptance_check={"command": "true", "expect": EXIT0})
        self.assertIn("E-CHECK-CHANGED", self.confirm(did, kept, 2).stderr)
        self.refused(did, folder, kept)

    def test_blocked_and_untouched(self):
        did, folder, kept = self.setup_forged()
        self.blocked(folder)
        self.confirm(did, kept, 3)
        self.refused(did, folder, kept)

    def test_command_that_is_not_text(self):
        did, folder, kept = self.setup_forged()
        self.record(folder, acceptance_check={"command": 1, "expect": EXIT0})
        for given in (kept, digest(1, EXIT0)):
            r = self.confirm(did, given, 2)
            self.assertNotIn("Traceback", r.stderr)
        self.refused(did, folder, kept)

    def test_artifacts_replaced_by_a_file(self):
        did, folder, kept = self.setup_forged()
        os.rmdir(os.path.join(folder, "artifacts"))
        put(os.path.join(folder, "artifacts"), "x")
        self.confirm(did, kept, None)
        self.refused(did, folder, kept)

    def test_return_removed(self):
        did, folder, kept = self.setup_forged()
        os.remove(os.path.join(folder, "RETURN.md"))
        self.confirm(did, kept, None)
        self.refused(did, folder, kept)

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_record_that_cannot_be_written(self):
        did, folder, kept = self.setup_forged()
        os.chmod(os.path.join(folder, "DISPATCH.json"), 0o400)
        r = self.confirm(did, kept, 2)
        self.assertNotIn("Traceback", r.stderr)
        self.refused(did, folder, kept)


class Hashes(Sealed):
    def test_seal_prints_the_hash_of_command_and_expect(self):
        hashes = []
        for slug, expect in (("a", {"exit": 0}), ("b", {"exit": 1})):
            r = self.tool("dispatch", "--slug", slug, "--kind", "k", "--mode", "A", "--model", "m",
                          "--agent", "worker", "--check-cmd", "true", "--expect", json.dumps(expect))
            did = r.stdout.split()[1]
            r = self.tool("seal", did)
            self.assertEqual(printed_hash(r), digest("true", expect), r.stdout)
            hashes.append(printed_hash(r))
        self.assertNotEqual(*hashes)

    def test_run_records_the_hash_and_time_and_takes_the_prefix(self):
        did, folder, kept = self.make(check="true")
        bare = kept.split(":")[1].upper()   # the prefix is optional, the case is free
        r = self.tool("confirm", did, "--run", "--sealed", bare)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(NOTICE, r.stdout)
        self.assertEqual(self.result(folder)["check_sha256"], kept)
        self.assertRegex(self.result(folder)["at"], r"^\d{4}-\d\d-\d\dT")

    def amended(self):
        """A record sealed with a dead path, then corrected by amend-check."""
        did, folder, _ = self.make(check="true")
        efforts = os.path.dirname(folder)
        old = f"true {efforts}/20200101-other/x"
        new = f"true {folder}/x"
        self.record(folder, acceptance_check={"command": old, "expect": EXIT0})
        r = self.tool("amend-check", did, "--command", new, "--reason", "path")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return did, folder, r, digest(old, EXIT0), digest(new, EXIT0)

    def test_amend_check_prints_a_second_hash_that_confirm_needs(self):
        did, folder, r, first, second = self.amended()
        self.assertEqual(printed_hash(r), second, r.stdout)
        r = self.tool("confirm", did, "--run", "--sealed", first)
        self.assertIn("E-CHECK-CHANGED", r.stderr)
        r = self.tool("confirm", did, "--run", "--sealed", second, "--strict")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.validate(did, "--sealed", second, "--strict").returncode, 0)

    def test_lint_reports_an_amendment_without_a_matching_hash(self):
        did, folder, _, _, second = self.amended()
        before = self.tool("lint")
        self.assertNotIn("L-D8", before.stdout)
        block = self.record(folder)["acceptance_check_amended"]
        self.assertEqual(block["check_sha256"], second)
        no_hash = {k: v for k, v in block.items() if k != "check_sha256"}
        for edited in (dict(block, command="true"), dict(block, expect={"exit": 1}), no_hash):
            self.record(folder, acceptance_check_amended=edited)
            r = self.tool("lint")
            self.assertIn(f"L-D8 {did}", r.stdout)
            self.assertEqual(r.returncode, before.returncode)


class LintAmendedAt(Sealed):
    def test_a_block_with_only_amended_at_is_reported(self):
        did, folder, _ = self.make(check="true")
        self.record(folder, acceptance_check_amended={"amended_at": "2026-01-01T00:00:00Z"})
        self.assertIn(f"L-D8 {did}", self.tool("lint").stdout)


class Notice(Sealed):
    def test_confirm_without_sealed_adds_one_line_and_keeps_its_status(self):
        did, _, _ = self.make(check="true")
        r = self.tool("confirm", did, "--run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2:], ["confirmed " + did, NOTICE])

    def test_strict_without_sealed_is_3_even_when_the_check_passes(self):
        did, _, _ = self.make(check="true")
        r = self.tool("confirm", did, "--run", "--strict")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn(NOTICE, r.stdout)

    def test_validate(self):
        did, folder, kept = self.make(check="true")
        self.assertEqual(self.tool("confirm", did, "--run", "--sealed", kept).returncode, 0)
        written = os.path.join(folder, "VALIDATION.md")
        r = self.validate(did, "--strict")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn(NOTICE, r.stdout)
        r = self.validate(did, "--sealed", "0" * 64)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-CHECK-CHANGED", r.stderr)
        self.assertFalse(os.path.exists(written))
        r = self.validate(did, "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(NOTICE, r.stdout)
        r = self.validate(did)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(NOTICE, r.stdout)
        self.assertTrue(os.path.exists(written))


class Strict(Sealed):
    def strict(self, check, *flags, spoil=None, status="done"):
        did, folder, kept = self.make(check=check)
        path = os.path.join(folder, "RETURN.md")
        with open(path) as f:
            text = f.read().replace("status: done", "status: " + status)
        if spoil:
            text = text.replace(*spoil)
        put(path, text)
        return self.tool("confirm", did, "--run", "--sealed", kept, "--strict", *flags)

    def assert_exit(self, code, r):
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)

    def test_0_confirmed(self):
        self.assert_exit(0, self.strict("true"))

    def test_3_check_failed(self):
        self.assert_exit(3, self.strict("exit 1"))

    def test_3_blocked(self):
        self.assert_exit(3, self.strict("true", status="blocked"))

    def test_1_malformed_whatever_the_check_says(self):
        bad = ("brief_sha256: ", "brief_sha256: 0")
        self.assert_exit(1, self.strict("true", spoil=bad))

    def test_3_manual(self):
        did, _, kept = self.make(check="true", expect={})
        self.assert_exit(3, self.tool("confirm", did, "--run", "--sealed", kept, "--strict"))

    def test_1_no_report_yet(self):
        """A sealed dispatch with no RETURN.md: refused with exit 1 and a record, never a traceback."""
        did, folder, kept = self.make(check="true")
        os.remove(os.path.join(folder, "RETURN.md"))
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assert_exit(1, r)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("not confirmed", r.stdout)
        rec = self.record(folder)
        self.assertIsNone(rec["return_sha256"])
        self.assertIs(rec["acceptance_result"]["wellformed"], False)

    def test_1_report_is_a_folder(self):
        """A RETURN.md that is a folder: refused with exit 1 and one line, never a traceback."""
        did, folder, kept = self.make(check="true")
        path = os.path.join(folder, "RETURN.md")
        os.remove(path)
        os.mkdir(path)
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assert_exit(1, r)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("RETURN.md is not a regular file", r.stderr)
        self.assertIn("not confirmed", r.stdout)
        rec = self.record(folder)
        self.assertIsNone(rec["return_sha256"])
        self.assertIs(rec["acceptance_result"]["wellformed"], False)

    def test_3_brief_is_a_folder(self):
        """A BRIEF.md replaced by a folder after the seal: not confirmed, exit 1, never a traceback."""
        did, folder, kept = self.make(check="true")
        path = os.path.join(folder, "BRIEF.md")
        os.remove(path)
        os.mkdir(path)
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assert_exit(1, r)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("not confirmed", r.stdout)

    def test_seal_refuses_a_brief_that_is_a_folder(self):
        """seal on a BRIEF.md that is a folder: refused with exit 2 and one line, nothing sealed."""
        r = self.tool("dispatch", "--slug", "f", "--kind", "generic", "--mode", "A", "--model", "m",
                      "--agent", "worker", "--check-cmd", "true", "--expect", json.dumps(EXIT0))
        self.assert_exit(0, r)
        _, did, folder = r.stdout.splitlines()[0].split(" ", 2)
        path = os.path.join(folder, "BRIEF.md")
        os.remove(path)
        os.mkdir(path)
        r = self.tool("seal", did)
        self.assert_exit(2, r)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("is not a regular file", r.stderr)
        self.assertIsNone(self.record(folder)["brief_sha256"])

    def test_1_blocked_and_malformed(self):
        bad = ("brief_sha256: ", "brief_sha256: 0")
        self.assert_exit(1, self.strict("true", status="blocked", spoil=bad))

    def test_1_malformed_and_failed(self):
        self.assert_exit(1, self.strict("exit 1", spoil=("status: done", "status: maybe")))

    def test_0_waived_evidence(self):
        missing = ("## Evidence\nnone", "## Evidence\nartifacts/nothing.txt")
        self.assert_exit(0, self.strict("true", "--waive-evidence", "why", spoil=missing))

    def test_2_usage_and_configuration(self):
        did, folder, kept = self.make(check="true")
        for flags in (["--strict"], ["--sealed", kept]):
            r = self.tool("confirm", did, *flags)
            self.assert_exit(2, r)
            self.assertIn("need --run", r.stderr)
        self.assert_exit(2, self.tool("confirm", "d-none", "--run", "--strict"))
        r = self.run_tool("confirm", did, "--run", "--strict")
        self.assert_exit(2, r)
        self.assertIn("E-CONFIG-NONE", r.stderr)


class Replaced(Sealed):
    """A file or folder that a worker can replace is refused with one line, never a traceback."""

    def succeeded(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def confirmed(self, check="true"):
        did, folder, kept = self.make(check=check)
        self.succeeded(self.confirm(did, kept))
        return did, folder, kept

    def confirm(self, did, kept):
        return self.tool("confirm", did, "--run", "--sealed", kept, "--strict")

    def refused(self, code, result, words):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("refused:", result.stderr)
        self.assertIn(words, result.stderr)

    def test_validation_is_a_folder(self):
        did, folder, kept = self.confirmed()
        os.mkdir(os.path.join(folder, "VALIDATION.md"))
        self.refused(2, self.validate(did, "--sealed", kept), "VALIDATION.md is not a regular file")
        self.assertIsNone(self.record(folder)["validation"])

    def test_note_that_is_a_folder_is_text(self):
        did, folder, kept = self.confirmed()
        r = self.tool("validate", did, "--verdict", "accepted", "--reviewed-by", "orchestrator",
                      "--note", self.tmp, "--sealed", kept)
        self.succeeded(r)
        with open(os.path.join(folder, "VALIDATION.md")) as f:
            self.assertIn("## Note\n\n" + self.tmp + "\n", f.read())

    def artifacts_is_a_file(self, folder):
        os.rmdir(os.path.join(folder, "artifacts"))
        put(os.path.join(folder, "artifacts"), "x")

    def test_artifacts_is_a_file(self):
        did, folder, kept = self.make(check="true")
        self.artifacts_is_a_file(folder)
        self.refused(2, self.confirm(did, kept), "artifacts is not a folder")
        self.assertIsNone(self.record(folder)["acceptance_result"])

    def test_the_check_makes_artifacts_a_file(self):
        did, folder, _ = self.make()
        command = 'rmdir "{0}" && echo x > "{0}"'.format(os.path.join(folder, "artifacts"))
        self.record(folder, acceptance_check={"command": command, "expect": EXIT0})
        kept = digest(command, EXIT0)
        self.refused(2, self.confirm(did, kept), "artifacts is not a folder")
        self.assertIsNone(self.record(folder)["acceptance_result"])

    def unreadable(self, path, mode=0):
        if os.geteuid() == 0:
            self.skipTest("root ignores file modes")
        old = os.stat(path).st_mode
        os.chmod(path, mode)
        self.addCleanup(os.chmod, path, old)

    def test_report_that_cannot_be_read(self):
        did, folder, kept = self.make(check="true")
        self.unreadable(os.path.join(folder, "RETURN.md"))
        self.refused(2, self.confirm(did, kept), "RETURN.md")

    def test_brief_that_cannot_be_read(self):
        did, folder, kept = self.make(check="true")
        self.unreadable(os.path.join(folder, "BRIEF.md"))
        self.refused(2, self.confirm(did, kept), "BRIEF.md")

    def test_artifacts_that_cannot_be_written(self):
        did, folder, kept = self.make(check="true")
        self.unreadable(os.path.join(folder, "artifacts"), 0o500)
        self.refused(2, self.confirm(did, kept), "artifacts")

    def test_validation_that_cannot_be_written(self):
        did, folder, kept = self.confirmed()
        path = os.path.join(folder, "VALIDATION.md")
        put(path, "x")
        self.unreadable(path, 0o400)
        self.refused(2, self.validate(did, "--sealed", kept), "VALIDATION.md")

    def test_record_that_is_not_an_object(self):
        did, folder, kept = self.make(check="true")
        put(os.path.join(folder, "DISPATCH.json"), "[1, 2]\n")
        r = self.tool("list")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("unparsable", r.stdout)
        r = self.confirm(did, kept)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def named_pipe(self, path):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no named pipes here")
        os.remove(path)
        os.mkfifo(path)

    def test_record_that_is_a_named_pipe(self):
        did, folder, kept = self.make(check="true")
        _, other, _ = self.make(check="true", slug="other")
        self.named_pipe(os.path.join(other, "DISPATCH.json"))
        r = self.tool("list")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("unparsable", r.stdout)
        self.succeeded(self.confirm(did, kept))
        r = self.tool("confirm", other, "--run", "--sealed", kept, "--strict")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_report_that_is_a_named_pipe(self):
        did, folder, kept = self.make(check="true")
        self.named_pipe(os.path.join(folder, "RETURN.md"))
        r = self.tool("list")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        r = self.confirm(did, kept)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class OpenOnce(Replaced.__bases__[0]):
    """A file that a worker can replace is opened first and its type read from the open file."""

    confirmed = Replaced.confirmed
    confirm = Replaced.confirm
    succeeded = Replaced.succeeded
    named_pipe = Replaced.named_pipe

    def python(self, code, *args, timeout=20):
        """Run `code` with the tool importable; a hang fails the test."""
        prelude = "import os, sys\nsys.path.insert(0, sys.argv.pop(1))\nimport dispatchctl\n"
        try:
            return subprocess.run([sys.executable, "-c", prelude + code, TOOL_DIR, *args],
                                  capture_output=True, text=True, cwd=self.cwd,
                                  env=self.env(DISPATCHCTL_CONFIG=self.cfg), timeout=timeout)
        except subprocess.TimeoutExpired:
            self.fail("the tool hung on a named pipe")

    def swapped(self, *args):
        """The tool as it is when a file passed a type test and was then replaced."""
        return self.python("os.path.isfile = lambda p: True\n"
                           "sys.exit(dispatchctl.main(sys.argv[1:]))\n", *args)

    def test_record_swapped_after_a_type_test(self):
        did, folder, _ = self.make(check="true")
        self.named_pipe(os.path.join(folder, "DISPATCH.json"))
        r = self.swapped("list")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("unparsable", r.stdout)
        r = self.swapped("confirm", folder, "--run")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_brief_swapped_after_a_type_test(self):
        r = self.tool("dispatch", "--slug", "p", "--kind", "k", "--mode", "A", "--model", "m",
                      "--agent", "w", "--check-cmd", "true")
        _, did, folder = r.stdout.splitlines()[0].split(" ", 2)
        self.named_pipe(os.path.join(folder, "BRIEF.md"))
        r = self.swapped("seal", did)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("is not a regular file", r.stderr)

    def test_report_and_brief_swapped_before_confirm(self):
        for name in ("RETURN.md", "BRIEF.md"):
            did, folder, kept = self.make(check="true", slug=name[:3])
            self.named_pipe(os.path.join(folder, name))
            r = self.swapped("confirm", did, "--run", "--sealed", kept, "--strict")
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_validation_swapped_before_list(self):
        did, folder, kept = self.confirmed()
        self.succeeded(self.validate(did, "--sealed", kept))
        self.named_pipe(os.path.join(folder, "VALIDATION.md"))
        r = self.swapped("list")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("confirmed "), r.stdout)

    def test_validation_pipe_in_list(self):
        did, folder, kept = self.confirmed()
        self.succeeded(self.validate(did, "--sealed", kept))
        self.named_pipe(os.path.join(folder, "VALIDATION.md"))
        r = self.python("sys.exit(dispatchctl.main(['list']))\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("confirmed "), r.stdout)

    def test_a_pipe_that_holds_frontmatter_is_not_read(self):
        """Fails if the type check of the open file is lost: the pipe has data to give."""
        if not hasattr(os, "mkfifo"):
            self.skipTest("no named pipes here")
        path = os.path.join(self.tmp, "pipe")
        os.mkfifo(path)
        keep = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, keep)
        os.write(keep, b"---\nstatus: done\n---\n")
        r = self.python("print(dispatchctl.read_frontmatter(sys.argv[1]))\n", path)
        self.assertEqual((r.returncode, r.stdout), (0, "{}\n"), r.stderr)

    def test_validation_that_is_a_link_is_not_believed(self):
        did, folder, kept = self.confirmed()
        self.succeeded(self.validate(did, "--sealed", kept))
        path = os.path.join(folder, "VALIDATION.md")
        outside = os.path.join(self.tmp, "outside.md")
        os.replace(path, outside)
        os.symlink(outside, path)
        r = self.tool("list")
        self.assertTrue(r.stdout.startswith("confirmed "), r.stdout)

    def test_record_that_flips_while_list_runs(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no named pipes here")
        did, folder, _ = self.make(check="true")
        target = os.path.join(folder, "DISPATCH.json")
        keep = os.path.join(self.tmp, "keep.json")
        shutil.copyfile(target, keep)
        flip = ("import os, shutil, sys\n"
                "target, keep = sys.argv[1:]\n"
                "p, f = target + '.p', target + '.f'\n"
                "while True:\n"
                "    os.mkfifo(p); os.replace(p, target)\n"
                "    shutil.copyfile(keep, f); os.replace(f, target)\n")
        flipper = subprocess.Popen([sys.executable, "-c", flip, target, keep])
        self.addCleanup(flipper.wait)
        self.addCleanup(flipper.kill)
        for attempt in range(100):
            try:
                r = subprocess.run([sys.executable, TOOL, "list"], capture_output=True, text=True,
                                   env=self.env(DISPATCHCTL_CONFIG=self.cfg), timeout=10)
            except subprocess.TimeoutExpired:
                self.fail(f"list hung on try {attempt + 1}")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(flipper.poll(), "the record was not flipping")


class AllOrNothing(Sealed):
    confirmed = Replaced.confirmed
    confirm = Replaced.confirm
    succeeded = Replaced.succeeded
    unreadable = Replaced.unreadable

    def read(self, folder, name="VALIDATION.md"):
        with open(os.path.join(folder, name)) as f:
            return f.read()

    def noted(self, did, *flags):
        return self.tool("validate", did, "--verdict", "accepted", "--reviewed-by",
                         "orchestrator", *flags)

    def test_record_that_cannot_be_written_leaves_no_validation(self):
        did, folder, kept = self.confirmed()
        self.unreadable(os.path.join(folder, "DISPATCH.json"), 0o444)
        for flags in ((), ("--sealed", kept)):
            r = self.validate(did, *flags)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("refused:", r.stderr)
            self.assertFalse(os.path.exists(os.path.join(folder, "VALIDATION.md")))

    def test_validation_that_cannot_be_written_leaves_the_record(self):
        did, folder, kept = self.confirmed()
        path = os.path.join(folder, "VALIDATION.md")
        put(path, "x")
        self.unreadable(path, 0o400)
        before = self.read(folder, "DISPATCH.json")
        self.assertEqual(self.validate(did).returncode, 2)
        self.assertEqual(self.read(folder, "DISPATCH.json"), before)

    def test_note_that_names_a_file_is_text(self):
        did, folder, kept = self.confirmed()
        put(os.path.join(self.cwd, "read the report"), "PLANTED")
        self.succeeded(self.noted(did, "--note", "read the report"))
        self.assertIn("## Note\n\nread the report\n", self.read(folder))
        self.assertNotIn("PLANTED", self.read(folder))

    def test_note_file(self):
        did, folder, kept = self.confirmed()
        path = put(os.path.join(self.tmp, "note.txt"), "from the file\n")
        self.succeeded(self.noted(did, "--note-file", path))
        self.assertIn("## Note\n\nfrom the file\n", self.read(folder))

    def test_note_file_that_is_refused_writes_nothing(self):
        did, folder, kept = self.confirmed()
        real = put(os.path.join(self.tmp, "real.txt"), "SECRET")
        link = os.path.join(self.tmp, "link.txt")
        os.symlink(real, link)
        pipe = os.path.join(self.tmp, "pipe.txt")
        os.mkfifo(pipe)
        before = self.read(folder, "DISPATCH.json")
        for path in (link, pipe, self.tmp, os.path.join(self.tmp, "none")):
            r = self.noted(did, "--note-file", path)
            self.assertEqual(r.returncode, 2, (path, r.stdout, r.stderr))
            self.assertIn("--note-file", r.stderr)
            self.assertIn("nothing was written", r.stderr)
            self.assertFalse(os.path.exists(os.path.join(folder, "VALIDATION.md")))
        self.assertEqual(self.read(folder, "DISPATCH.json"), before)
        both = self.noted(did, "--note", "n", "--note-file", real)
        self.assertEqual(both.returncode, 2, both.stderr)


# `validate` in one process, with one step made to fail. FAULT names the step.
FAULTY = """
import errno, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
import dispatchctl
fault, args = sys.argv[2], sys.argv[3:]
calls = {"replace": 0, "mkstemp": 0}
real_replace, real_mkstemp = os.replace, tempfile.mkstemp
def replace(src, dst):
    calls["replace"] += 1
    sys.stderr.write("MOVE %s\\n" % os.path.basename(dst))
    n = calls["replace"]
    if (fault == "move2" and n == 2) or (fault == "move2-and-back" and n >= 2):
        raise IsADirectoryError(errno.EISDIR, "Is a directory", src, None, dst)
    return real_replace(src, dst)
def mkstemp(*a, **k):
    calls["mkstemp"] += 1
    if fault == "stage2" and calls["mkstemp"] == 2:
        raise OSError(errno.ENOSPC, "No space left on device", k["dir"] + "/.write-x")
    return real_mkstemp(*a, **k)
os.replace, tempfile.mkstemp = replace, mkstemp
sys.exit(dispatchctl.main(args))
"""


class HalfWrite(Sealed):
    """`refused` means that neither file changed."""

    confirmed = Replaced.confirmed
    confirm = Replaced.confirm
    succeeded = Replaced.succeeded
    read = AllOrNothing.read

    def faulty(self, fault, did):
        return subprocess.run(
            [sys.executable, "-c", FAULTY, TOOL_DIR, fault, "validate", did, "--verdict",
             "accepted", "--reviewed-by", "orchestrator", "--note", "n"],
            capture_output=True, text=True, timeout=60, cwd=self.cwd,
            env=self.env(DISPATCHCTL_CONFIG=self.cfg))

    def unchanged(self, fault, old):
        did, folder, kept = self.confirmed()
        path = os.path.join(folder, "VALIDATION.md")
        if old is not None:
            put(path, old)
            os.chmod(path, 0o640)
        record = self.read(folder, "DISPATCH.json")
        files = sorted(os.listdir(folder))
        r = self.faulty(fault, did)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("refused:", r.stderr)
        self.assertIn("DISPATCH.json", r.stderr)
        self.assertIn("nothing was changed", r.stderr)
        self.assertNotIn(".write-", r.stderr)
        self.assertEqual(sorted(os.listdir(folder)), files)
        self.assertEqual(self.read(folder, "DISPATCH.json"), record)
        if old is not None:
            self.assertEqual(self.read(folder), old)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)
        return r

    def test_second_move_fails_and_there_was_no_validation(self):
        self.unchanged("move2", None)

    def test_second_move_fails_and_there_was_a_validation(self):
        self.unchanged("move2", "the old verdict\n")

    def test_record_is_staged_before_anything_is_moved(self):
        for old in (None, "the old verdict\n"):
            with self.subTest(old=old):
                self.setUp()
                r = self.unchanged("stage2", old)
                self.assertNotIn("MOVE", r.stderr)

    def test_a_file_that_cannot_be_put_back_is_named_and_not_called_refused(self):
        did, folder, kept = self.confirmed()
        put(os.path.join(folder, "VALIDATION.md"), "old\n")
        r = self.faulty("move2-and-back", did)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("refused", r.stderr)
        self.assertIn("VALIDATION.md could not be put back", r.stderr)
        self.assertEqual([n for n in os.listdir(folder) if n.startswith(".write-")], [])


# Runs the tool and sends itself a real signal right after a named step.
SIGNALLED = """
import errno, os, signal, sys, tempfile
sys.path.insert(0, sys.argv[1])
import dispatchctl
name, at, number, args = sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5:]
# the parent may have started this process with a signal ignored or blocked
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
signal.signal(signal.SIGQUIT, signal.SIG_DFL)
signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGINT, signal.SIGTERM, signal.SIGHUP,
                                            signal.SIGQUIT])
import resource
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
where, call = at.split(":")
real_replace, real_mkstemp = os.replace, tempfile.mkstemp
calls = {"replace": 0, "mkstemp": 0}
def after(step):
    calls[step] += 1
    if (where, int(call)) == (step, calls[step]):
        os.kill(os.getpid(), getattr(signal, name))
def replace(src, dst):
    # number: the move that fails. A negative number: that move and every later one fail.
    if number and (calls["replace"] + 1 == number or 0 < -number <= calls["replace"] + 1):
        after("replace")
        raise IsADirectoryError(errno.EISDIR, "Is a directory", src, None, dst)
    real_replace(src, dst)
    after("replace")
def mkstemp(*a, **k):
    made = real_mkstemp(*a, **k)
    after("mkstemp")
    return made
os.replace, tempfile.mkstemp = replace, mkstemp
sys.exit(dispatchctl.main(args))
"""


@unittest.skipUnless(hasattr(signal, "pthread_sigmask"), "no signal mask on this system")
class Interrupted(Sealed):
    """INT, TERM, HUP and QUIT during `validate` leave both files new, or both as before."""

    confirmed = Replaced.confirmed
    confirm = Replaced.confirm
    succeeded = Replaced.succeeded
    read = AllOrNothing.read

    def signalled(self, name, at, old, failing_move=0):
        """Returns what `validate` printed on standard error."""
        did, folder, kept = self.confirmed()
        if old is not None:
            put(os.path.join(folder, "VALIDATION.md"), old)
        record = self.read(folder, "DISPATCH.json")
        files = set(os.listdir(folder))
        r = subprocess.run(
            [sys.executable, "-c", SIGNALLED, TOOL_DIR, name, at, str(failing_move),
             "validate", did, "--verdict", "accepted", "--reviewed-by", "orchestrator",
             "--note", "n"],
            capture_output=True, text=True, timeout=60, cwd=self.cwd,
            env=self.env(DISPATCHCTL_CONFIG=self.cfg))
        # Ctrl-C is caught for one line and then ends the process by SIGINT. The others keep
        # their default action.
        self.assertEqual(r.returncode, -getattr(signal, name), r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        if name == "SIGINT":
            self.assertIn("interrupted: stopped by Ctrl-C", r.stderr)
        self.assertEqual([n for n in os.listdir(folder) if n.startswith(".write-")], [])
        if failing_move < 0:
            return r.stderr
        if failing_move:
            if name == "SIGINT":
                self.assertIn("refused:", r.stderr)
                self.assertIn("nothing was changed", r.stderr)
            self.assertEqual(set(os.listdir(folder)), files)
            self.assertEqual(self.read(folder, "DISPATCH.json"), record)
            if old is not None:
                self.assertEqual(self.read(folder), old)
        else:
            self.assertIn("verdict: accepted", self.read(folder))
            self.assertIn('"validation": "VALIDATION.md"', self.read(folder, "DISPATCH.json"))

    def each(self, at, failing_move=0):
        for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT"):
            for old in (None, "the old verdict\n"):
                with self.subTest(signal=name, old=old):
                    self.setUp()
                    self.signalled(name, at, old, failing_move)

    def test_after_the_first_move(self):
        self.each("replace:1")

    def test_after_the_second_move(self):
        self.each("replace:2")

    def test_after_a_temporary_file_is_made(self):
        self.each("mkstemp:1")

    def test_during_a_move_that_fails(self):
        self.each("replace:2", failing_move=2)

    def test_ctrl_c_during_a_put_back_that_fails_reports_the_write_error(self):
        err = self.signalled("SIGINT", "replace:2", "the old verdict\n", failing_move=-2)
        self.assertIn("error:", err)
        self.assertIn("VALIDATION.md could not be put back. Check it by hand:", err)
        self.assertLess(err.index("error:"), err.index("interrupted:"))


# Runs the tool; a Ctrl-C arrives right after it prints a line that holds `marker`.
AFTER_A_LINE = """
import builtins, errno, os, signal, sys
sys.path.insert(0, sys.argv[1])
import dispatchctl
marker, failing, args = sys.argv[2], int(sys.argv[3]), sys.argv[4:]
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGINT])
real_replace, moves, sent = os.replace, [0], []
def replace(src, dst):
    moves[0] += 1
    if failing and (moves[0] == failing or 0 < -failing <= moves[0]):
        raise IsADirectoryError(errno.EISDIR, "Is a directory", src, None, dst)
    real_replace(src, dst)
def say(*a, **k):
    builtins.print(*a, **k)
    if not sent and marker in " ".join(map(str, a)):
        sent.append(1)
        os.kill(os.getpid(), signal.SIGINT)
os.replace, dispatchctl.print = replace, say
sys.exit(dispatchctl.main(args))
"""


@unittest.skipUnless(hasattr(signal, "pthread_sigmask"), "no signal mask on this system")
class CtrlCWhileAnErrorIsReported(Sealed):
    """A Ctrl-C inside one of `main`'s handlers gives the `interrupted:` line, not a traceback,
    and a write error is not printed twice."""

    confirmed = Replaced.confirmed
    confirm = Replaced.confirm
    succeeded = Replaced.succeeded

    def after_line(self, marker, failing, *args, **env):
        r = subprocess.run([sys.executable, "-c", AFTER_A_LINE, TOOL_DIR, marker, str(failing),
                            *args], capture_output=True, text=True, timeout=60, cwd=self.cwd,
                           env=self.env(**(env or {"DISPATCHCTL_CONFIG": self.cfg})))
        self.assertEqual(r.returncode, -signal.SIGINT, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(r.stderr.count("interrupted: stopped by Ctrl-C"), 1, r.stderr)
        return r.stderr

    def validating(self, marker, failing):
        did, folder, kept = self.confirmed()
        put(os.path.join(folder, "VALIDATION.md"), "old\n")
        return self.after_line(marker, failing, "validate", did, "--verdict", "accepted",
                               "--reviewed-by", "orchestrator", "--note", "n")

    def test_in_the_handler_of_a_refused_configuration(self):
        err = self.after_line("E-CONFIG", 0, "--config", os.path.join(self.home, "none"), "list",
                              DISPATCHCTL_CONFIG=self.cfg)
        self.assertIn("refused: E-CONFIG", err)

    def test_after_validate_reported_a_write_error(self):
        err = self.validating("could not be written", 2)
        self.assertEqual(err.count("could not be written"), 1, err)

    def test_after_validate_reported_a_put_back_that_failed(self):
        err = self.validating("could not be written", -2)
        self.assertEqual(err.count("could not be written"), 1, err)
        self.assertIn("error:", err)

    def test_in_the_handler_of_a_write_error_of_confirm(self):
        did, folder, kept = self.make("exit 0")
        err = self.after_line("Is a directory", 1, "confirm", did, "--run", "--sealed", kept)
        self.assertEqual(err.count("refused:"), 1, err)
        self.assertNotIn("could not be written", err)


# Runs the tool. os.fdopen takes the descriptor, and then a Ctrl-C is raised.
CTRL_C_IN_FDOPEN = """
import os, sys
sys.path.insert(0, sys.argv[1])
import dispatchctl
real_fdopen, sent = os.fdopen, []
def fdopen(fd, *a, **k):
    if sent:
        return real_fdopen(fd, *a, **k)
    sent.append(1)
    os.close(fd)
    raise KeyboardInterrupt
os.fdopen = fdopen
sys.exit(dispatchctl.main(sys.argv[2:]))
"""

# A Ctrl-C while main parses its arguments, or, run as a program, while the parser is built.
CTRL_C_IN_PARSING = """
import argparse, runpy, sys
def stop(*a, **k):
    raise KeyboardInterrupt
tool_dir, tool, where = sys.argv[1], sys.argv[2], sys.argv[3]
if where == "parse":
    sys.path.insert(0, tool_dir)
    import dispatchctl
    argparse.ArgumentParser.parse_args = stop
    sys.exit(dispatchctl.main(["list"]))
argparse.ArgumentParser.add_subparsers = stop
sys.argv = [tool, "list"]
runpy.run_path(tool, run_name="__main__")
"""


class CtrlCAtOtherPoints(Sealed):
    def run_script(self, script, *args):
        return subprocess.run([sys.executable, "-c", script, TOOL_DIR, *args], capture_output=True,
                              text=True, timeout=60, cwd=self.cwd,
                              env=self.env(DISPATCHCTL_CONFIG=self.cfg))

    def interrupted(self, r):
        self.assertIn(r.returncode, (-signal.SIGINT, 130), r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn("refused:", r.stderr)
        self.assertEqual(r.stderr.strip(), "interrupted: stopped by Ctrl-C")

    def test_is_not_replaced_when_closing_the_descriptor_fails(self):
        self.make("exit 0")
        r = self.run_script(CTRL_C_IN_FDOPEN, "list")
        self.interrupted(r)

    def test_while_the_arguments_are_parsed(self):
        self.interrupted(self.run_script(CTRL_C_IN_PARSING, TOOL, "parse"))

    def test_outside_main_when_run_as_a_program(self):
        self.interrupted(self.run_script(CTRL_C_IN_PARSING, TOOL, "build"))


class NotConfirmed(Sealed):
    """`validate` says why, from what the last `confirm --run` recorded."""

    def why(self, did):
        r = self.validate(did)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("refused:", r.stderr)
        return r.stderr

    def test_never_confirmed(self):
        did, _, _ = self.make()
        self.assertIn("is not confirmed yet (run 'dispatchctl confirm", self.why(did))

    def test_the_last_run_failed(self):
        did, _, kept = self.make(check="exit 7")
        self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        said = self.why(did)
        self.assertIn("the last confirm --run failed (check exit 7, matched=False", said)
        self.assertIn("Fix the work and run", said)
        self.assertNotIn("not confirmed yet", said)

    def test_the_last_run_needs_a_reading(self):
        did, _, kept = self.make(check="true", expect={})
        self.tool("confirm", did, "--run", "--sealed", kept)
        self.assertIn("--accept-manual", self.why(did))

    def test_a_field_of_the_wrong_type_is_not_read_as_valid(self):
        did, folder, _ = self.make()
        self.record(folder, acceptance_result={"matched": "True", "exit": "0",
                                               "wellformed": True, "check_changed": "false",
                                               "timed_out": "false"})
        self.assertIn("failed (check exit '0', matched='True', wellformed=True)", self.why(did))

    def test_a_recorded_match_of_a_check_that_timed_out_is_refused(self):
        did, folder, _ = self.make()
        self.forged(folder, timed_out=True)
        self.assertIn("the check did not finish in time", self.why(did))
        self.assertFalse(os.path.exists(os.path.join(folder, "VALIDATION.md")))

    def test_the_last_run_refused_a_changed_check(self):
        did, folder, kept = self.make()
        self.record(folder, acceptance_check={"command": "true", "expect": EXIT0})
        self.tool("confirm", did, "--run", "--sealed", kept)
        self.assertIn("did not run the check", self.why(did))


class FieldTypes(Sealed):
    """A record that is an object with a field of the wrong type is unparsable, and it never
    stops the listing of the others."""

    confirmed = Replaced.confirmed
    confirm = Replaced.confirm
    succeeded = Replaced.succeeded

    def wrong(self, field, value, shown=None, heartbeat=False, report=True):
        did, folder, kept = self.confirmed()
        _, other, _ = self.make(check="true", slug="other")
        if not report:
            os.remove(os.path.join(folder, "RETURN.md"))
            self.record(folder, acceptance_result=None)
        if heartbeat:
            put(os.path.join(folder, "work", "HEARTBEAT"), "")
        self.record(folder, **{field: value})
        shown = f"field {shown or field} has the wrong type"
        for command in (["list"], ["list", "--json"], ["audit"], ["lint"]):
            r = self.tool(*command)
            self.assertNotIn("Traceback", r.stderr, command)
            self.assertEqual(r.returncode, 1 if command == ["lint"] else 0, (command, r.stderr))
            if command == ["list"]:
                lines = r.stdout.splitlines()
                self.assertEqual(len(lines), 2, r.stdout)
                self.assertEqual([x for x in lines if x.startswith("unparsable ")],
                                 [x for x in lines if folder in x and shown in x], r.stdout)
                self.assertTrue(any(other in x and not x.startswith("unparsable") for x in lines))
        for target in ([did] if field != "dispatch_id" else []) + [folder]:
            for r in (self.confirm(target, kept), self.validate(target, "--sealed", kept)):
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertIn(shown, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(folder, "VALIDATION.md")))

    def test_successor_of_as_a_list(self):
        self.wrong("successor_of", ["x"])

    def test_successor_of_as_an_object(self):
        self.wrong("successor_of", {"x": 1})

    def test_heartbeat_max_age_as_text(self):
        self.wrong("heartbeat_max_age_min", "x", heartbeat=True, report=False)

    def test_expected_by_as_a_number(self):
        self.wrong("expected_by", 5, report=False)

    def test_acceptance_check_as_text(self):
        self.wrong("acceptance_check", "x")

    def test_amendment_as_text(self):
        self.wrong("acceptance_check_amended", "x")

    def test_command_as_a_number(self):
        self.wrong("acceptance_check", {"command": 5}, shown="acceptance_check.command")

    def test_amended_command_as_a_list(self):
        self.wrong("acceptance_check_amended", {"command": ["x"]},
                   shown="acceptance_check_amended.command")

    def test_expected_output_as_a_number(self):
        self.wrong("acceptance_check", {"command": "true", "expect": {"stdout_contains": 5}},
                   shown="acceptance_check.expect.stdout_contains")

    def test_acceptance_result_as_text(self):
        self.wrong("acceptance_result", "x")

    def test_dispatch_id_as_a_list(self):
        self.wrong("dispatch_id", ["x"])

    def test_text_fields_as_numbers(self):
        for field in ("kind", "mode", "agent_type", "brief_sha256", "dispatched_at",
                      "validation"):
            with self.subTest(field):
                shutil.rmtree(os.path.join(self.tmp, "efforts"), True)
                self.wrong(field, 5)

    def test_expected_after_min_as_text(self):
        self.wrong("expected_after_min", "x")

    def test_text_that_cannot_be_printed(self):
        self.wrong("kind", "\ud800")

    def test_a_time_with_no_zone_is_read(self):
        did, folder, _ = self.make(check="true")
        self.record(folder, dispatched_at="2020-01-01T00:00:00.5+00:00"[:19])
        r = self.tool("list")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_dispatch_refuses_what_it_could_not_read_back(self):
        r = self.tool("dispatch", "--slug", "bad", "--kind", "k", "--mode", "A", "--model", "m",
                      "--agent", "w", "--check-cmd", "true", "--expect", '{"stdout_contains": 5}')
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("expect.stdout_contains", r.stderr)
        self.assertEqual(glob.glob(os.path.join(self.tmp, "efforts", "*bad")), [])


# Runs the tool as a program; something happens as sys.exit is called, after main has returned.
AFTER_MAIN = """
import os, runpy, signal, sys
tool, how = sys.argv[1], sys.argv[2]
signal.signal(signal.SIGINT, signal.SIG_IGN if how == "ignored" else signal.default_int_handler)
if hasattr(signal, "pthread_sigmask"):
    signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGINT])
real_exit = sys.exit
def leave(status=None):
    if how == "raise":
        raise KeyboardInterrupt
    os.kill(os.getpid(), signal.SIGINT)
    real_exit(status)
sys.exit = leave
sys.argv = [tool, "list"]
runpy.run_path(tool, run_name="__main__")
"""


class CtrlCAfterMainReturns(Sealed):
    def after_main(self, how):
        did = self.make("exit 0")[0]
        r = subprocess.run([sys.executable, "-c", AFTER_MAIN, TOOL, how], capture_output=True,
                           text=True, timeout=60, cwd=self.cwd,
                           env=self.env(DISPATCHCTL_CONFIG=self.cfg))
        self.assertIn(did, r.stdout, r.stderr)
        return r

    def test_ends_by_the_signal_with_no_traceback_and_no_lost_output(self):
        r = self.after_main("signal")
        self.assertEqual(r.returncode, -signal.SIGINT, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_sys_exit_is_not_inside_the_handler_of_ctrl_c(self):
        r = self.after_main("raise")
        self.assertNotIn("interrupted:", r.stderr)

    def test_a_ctrl_c_that_was_ignored_at_the_start_stays_ignored(self):
        r = self.after_main("ignored")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


class ClosedStreams(Sealed):
    """A tool that is started with stdout or stderr closed ends with the status of the command."""

    def closed(self, fd, *args):
        keep = subprocess.DEVNULL if fd == 2 else subprocess.PIPE
        errs = subprocess.DEVNULL if fd == 1 else subprocess.PIPE
        return subprocess.run([sys.executable, TOOL, *args], stdout=keep, stderr=errs, text=True,
                              timeout=60, cwd=self.cwd, preexec_fn=lambda: os.close(fd),
                              env=self.env(DISPATCHCTL_CONFIG=self.cfg))

    def test_list(self):
        self.make("exit 0")
        for fd in (1, 2):
            with self.subTest(closed=fd):
                r = self.closed(fd, "list")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn("Traceback", r.stderr or "")

    def test_a_strict_confirm_gives_the_same_status(self):
        did, _, kept = self.make("exit 0")
        args = ("confirm", did, "--run", "--sealed", kept, "--strict")
        opened = self.tool(*args)
        self.assertEqual(opened.returncode, 0, opened.stdout + opened.stderr)
        for fd in (1, 2):
            with self.subTest(closed=fd):
                r = self.closed(fd, *args)
                self.assertEqual(r.returncode, opened.returncode, r.stderr)
                self.assertNotIn("Traceback", r.stderr or "")

    def without(self, fds, *args):
        def close():
            for fd in fds:
                os.close(fd)
        return subprocess.run([sys.executable, TOOL, *args], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, timeout=60, cwd=self.cwd,
                              preexec_fn=close, env=self.env(DISPATCHCTL_CONFIG=self.cfg))

    def test_a_usage_error_with_stderr_closed_is_status_2(self):
        did, _, kept = self.make("exit 0")
        for args in (("--no-such-option",),
                     ("confirm", did, "--run", "--strict", "--sealed", kept, "--no-such-option")):
            with self.subTest(args=args[0]):
                r = self.without((2,), *args)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertNotIn("Traceback", r.stdout)

    def test_help_with_both_streams_closed_is_status_0(self):
        r = self.without((1, 2), "--help")
        self.assertEqual(r.returncode, 0)

    def extension_script(self):
        """The example of the README section "Extensions", saved as it says."""
        with open(os.path.join(TOOL_DIR, "README.md"), encoding="utf-8") as f:
            section = f.read().split("\n## Extensions\n", 1)[1]
        example = re.search(r"^```python\n(.*?)^```$", section, re.M | re.S).group(1)
        above = os.path.join(self.tmp, "ext")
        os.makedirs(os.path.join(above, "dispatch"))
        shutil.copy(TOOL, os.path.join(above, "dispatch", "dispatchctl.py"))
        script = os.path.join(above, "mine.py")
        put(script, example)
        return script

    def test_an_extension_script_with_closed_streams(self):
        script = self.extension_script()
        for fds, arg, status in (((2,), "--no-such-option", 2), ((1, 2), "--help", 0)):
            with self.subTest(args=arg):
                def close(fds=fds):
                    for fd in fds:
                        os.close(fd)
                r = subprocess.run([sys.executable, script, arg], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, timeout=60, cwd=self.cwd,
                                   preexec_fn=close, env=self.env(DISPATCHCTL_CONFIG=self.cfg))
                self.assertEqual(r.returncode, status, r.stdout)
                self.assertEqual(r.stdout, "")


# Runs the tool as a program with a bad argument. A Ctrl-C arrives at the first line of the program
# block that runs after main has raised SystemExit.
CTRL_C_AS_SYSTEM_EXIT_UNWINDS = """
import sys
tool = sys.argv[1]
sys.argv = [tool, "--no-such-option"]
seen, sent = [], []
def block(frame, event, arg):
    if event == "exception" and arg[0] is SystemExit:
        seen.append(1)
    elif event == "line" and seen and not sent:
        sent.append(1)
        raise KeyboardInterrupt
    return block
def calls(frame, event, arg):
    code = frame.f_code
    return block if code.co_name == "<module>" and code.co_filename == tool else None
with open(tool) as f:
    program = compile(f.read(), tool, "exec")
sys.settrace(calls)
exec(program, {"__name__": "__main__", "__file__": tool})
"""


class CtrlCAsSystemExitUnwinds(Sealed):
    def test_ends_as_a_ctrl_c_with_no_traceback(self):
        r = subprocess.run([sys.executable, "-c", CTRL_C_AS_SYSTEM_EXIT_UNWINDS, TOOL],
                           capture_output=True, text=True, timeout=60, cwd=self.cwd,
                           env=self.env(DISPATCHCTL_CONFIG=self.cfg))
        self.assertEqual(r.returncode, -signal.SIGINT, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("interrupted: stopped by Ctrl-C", r.stderr)


if __name__ == "__main__":
    unittest.main()
