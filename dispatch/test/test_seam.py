"""Tests for dispatchctl's configuration, its check of a result and its wrapper.

Run:  python3 -m unittest discover -s dispatch/test -v
DCTL_DIR=<folder> tests the tool in another folder.
Every test uses a throwaway HOME, so no real configuration or record is ever read.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_DIR = os.environ.get("DCTL_DIR") or os.path.dirname(HERE)
TOOL = os.path.join(TOOL_DIR, "dispatchctl.py")
WRAPPER = os.path.join(TOOL_DIR, "foreman-dispatchctl")      # the generic wrapper ...
if not os.path.exists(os.path.join(os.path.dirname(HERE), "foreman-dispatchctl")):
    WRAPPER = os.path.join(TOOL_DIR, "dispatchctl")           # ... or its only name
EXAMPLES = os.path.join(os.path.dirname(HERE), "examples")
READ_COMMANDS = (["list"], ["lint"], ["audit"], ["config", "--show"], ["confirm", "d-none"])


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return path


def tree(folder):
    return sorted(os.path.relpath(os.path.join(d, n), folder)
                  for d, dirs, files in os.walk(folder) for n in dirs + files)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="dctl-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.cwd = os.path.join(self.tmp, "cwd")
        os.makedirs(self.home)
        os.makedirs(self.cwd)

    def env(self, **extra):
        env = {"PATH": os.environ["PATH"], "HOME": self.home, "PYTHONDONTWRITEBYTECODE": "1"}
        env.update(extra)
        return env

    def run_tool(self, *args, cmd=None, cwd=None, **env):
        cmd = cmd or [sys.executable, TOOL]
        return subprocess.run(cmd + list(args), capture_output=True, text=True,
                              env=self.env(**env), cwd=cwd or self.cwd, timeout=60)

    def config(self, name="cfg/dispatch.json", **data):
        data.setdefault("effort_roots", [os.path.join(self.tmp, "efforts")])
        return put(os.path.join(self.tmp, name), json.dumps(data))

    def dispatched(self, cfg, check, expect, slug="t"):
        """Dispatch, seal and return a well-formed RETURN.md; give (id, folder)."""
        r = self.run_tool("dispatch", "--slug", slug, "--kind", "generic", "--mode", "A",
                          "--model", "m", "--agent", "worker", "--check-cmd", check,
                          "--expect", json.dumps(expect), DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        _, did, folder = r.stdout.splitlines()[0].split(" ", 2)
        r = self.run_tool("seal", did, DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.seal_output = r.stdout
        with open(os.path.join(folder, "DISPATCH.json")) as f:
            brief = json.load(f)["brief_sha256"]
        put(os.path.join(folder, "RETURN.md"),
            f"---\ndispatch_id: {did}\nbrief_sha256: {brief}\nstatus: done\n---\n## Evidence\nnone\n")
        return did, folder

    def result(self, folder):
        with open(os.path.join(folder, "DISPATCH.json")) as f:
            return json.load(f)["acceptance_result"]


class SearchOrder(Base):
    def test_no_configuration_refuses_and_writes_nothing(self):
        for command in READ_COMMANDS:
            r = self.run_tool(*command)
            self.assertEqual(r.returncode, 2, (command, r.stdout, r.stderr))
            self.assertIn("E-CONFIG-NONE", r.stderr, command)
        self.assertEqual(tree(self.home), [])
        self.assertEqual(tree(self.cwd), [])

    def test_named_file_is_used_or_the_tool_stops(self):
        self.config("home/.config/foreman/dispatch.json")   # must not be fallen back to
        before = tree(self.tmp)
        missing = os.path.join(self.tmp, "nope.json")
        for command in READ_COMMANDS:
            for env, args, source in (({"DISPATCHCTL_CONFIG": missing}, [], "DISPATCHCTL_CONFIG"),
                                      ({"DISPATCHCTL_CONFIG": ""}, [], "DISPATCHCTL_CONFIG"),
                                      ({}, ["--config", missing], "--config"),
                                      ({"FOREMAN_CONFIG_DIR": ""}, [], "FOREMAN_CONFIG_DIR")):
                r = self.run_tool(*command, *args, **env)
                self.assertEqual(r.returncode, 2, (command, env, args, r.stdout, r.stderr))
                self.assertIn(f"E-CONFIG-UNREADABLE {source}", r.stderr)
        self.assertEqual(tree(self.tmp), before)

    def test_order_of_the_four_sources(self):
        files = {
            "--config": self.config("flag.json"),
            "DISPATCHCTL_CONFIG": self.config("env.json"),
            "FOREMAN_CONFIG_DIR": self.config("fdir/dispatch.json"),
            "XDG_CONFIG_HOME": self.config("xdg/foreman/dispatch.json"),
            "the user config folder": self.config("home/.config/foreman/dispatch.json"),
        }
        env = {"DISPATCHCTL_CONFIG": files["DISPATCHCTL_CONFIG"],
               "FOREMAN_CONFIG_DIR": os.path.join(self.tmp, "fdir"),
               "XDG_CONFIG_HOME": os.path.join(self.tmp, "xdg")}

        def chosen(args, env):
            r = self.run_tool("config", "--show", *args, **env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.splitlines()[:2]

        def want(source):
            return [f"config file: {files[source]}", f"chosen by: {source}"]

        self.assertEqual(chosen(["--config", files["--config"]], env), want("--config"))
        self.assertEqual(self.run_tool("--config", files["--config"], "config", "--show",
                                       **env).stdout.splitlines()[:2], want("--config"))
        self.assertEqual(chosen([], env), want("DISPATCHCTL_CONFIG"))
        del env["DISPATCHCTL_CONFIG"]
        self.assertEqual(chosen([], env), want("FOREMAN_CONFIG_DIR"))
        os.unlink(files["FOREMAN_CONFIG_DIR"])          # a folder step is searched
        self.assertEqual(chosen([], env), want("XDG_CONFIG_HOME"))
        del env["XDG_CONFIG_HOME"]
        self.assertEqual(chosen([], env), want("the user config folder"))

    def test_nothing_is_read_from_the_current_folder(self):
        self.config("cwd/dispatch.json")
        self.config("cwd/foreman/dispatch.json")
        r = self.run_tool("list", XDG_CONFIG_HOME=".")
        self.assertIn("E-CONFIG-NONE", r.stderr)


class Strict(Base):
    def test_accepted_examples(self):
        paths = sorted(glob.glob(os.path.join(EXAMPLES, "*.json")))
        self.assertTrue(paths)
        for path in paths:
            r = self.run_tool("config", "--show", "--config", path)
            self.assertEqual(r.returncode, 0, (path, r.stderr))

    def test_refused_examples(self):
        paths = sorted(glob.glob(os.path.join(EXAMPLES, "refused", "*.json")))
        self.assertTrue(paths)
        for path in paths:
            code = os.path.basename(path).split("--")[0]
            r = self.run_tool("list", "--config", path)
            self.assertEqual(r.returncode, 2, (path, r.stdout, r.stderr))
            self.assertTrue(r.stderr.startswith(f"refused: {code} "), (path, r.stderr))
            self.assertIn(path, r.stderr)

    def test_a_message_never_carries_a_value(self):
        path = put(os.path.join(self.tmp, "v.json"), '{"effort_roots": ["x"], "k": "VALUE-1234"}')
        r = self.run_tool("list", "--config", path)
        self.assertIn("E-CONFIG-UNKNOWN-KEY k", r.stderr)
        self.assertNotIn("VALUE-1234", r.stderr)

    def test_relative_roots_are_taken_from_the_config_folder(self):
        path = self.config("cfg/dispatch.json", effort_roots=["rel"])
        r = self.run_tool("config", "--show", "--config", path)
        self.assertIn(json.dumps([os.path.join(self.tmp, "cfg", "rel")]), r.stdout)

    def test_missing_version_reads_as_1_and_is_reported(self):
        path = self.config()
        for command in (["lint"], ["config", "--show"]):
            r = self.run_tool(*command, "--config", path)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("L-D7", r.stdout)
        self.assertIn("1 info(s)", self.run_tool("lint", "--config", path).stdout)
        r = self.run_tool("lint", "--config", self.config("v.json", schema_version=1))
        self.assertNotIn("L-D7", r.stdout)


class Writers(Base):
    def test_init_writes_a_starter_once(self):
        path = os.path.join(self.home, ".config", "foreman", "dispatch.json")
        r = self.run_tool("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path) as f:
            self.assertEqual(json.load(f)["schema_version"], 1)
        put(path, '{"effort_roots": ["mine"]}')
        self.assertEqual(self.run_tool("init").returncode, 2)
        self.assertEqual(self.run_tool("init", "--path", path).returncode, 2)
        with open(path) as f:
            self.assertEqual(f.read(), '{"effort_roots": ["mine"]}')
        other = os.path.join(self.tmp, "new", "d.json")
        self.assertEqual(self.run_tool("init", "--path", other).returncode, 0)
        self.assertEqual(self.run_tool("config", "--show", "--config", other).returncode, 0)

    def test_migrate_adds_the_key_and_nothing_else(self):
        before = '{\n  "abandoned_after_h": 24,\n  "effort_roots": ["~/e"]\n}\n'
        path = put(os.path.join(self.tmp, "m.json"), before)
        os.chmod(path, 0o600)
        link = os.path.join(self.tmp, "link.json")
        os.symlink(path, link)
        r = self.run_tool("config", "migrate", "--config", link)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path) as f:
            self.assertEqual(f.read(), before.replace("{\n", '{\n  "schema_version": 1,\n'))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertTrue(os.path.islink(link))
        stamp = os.stat(path).st_mtime_ns
        self.assertIn("nothing to do", self.run_tool("config", "migrate", "--config", path).stdout)
        self.assertEqual(os.stat(path).st_mtime_ns, stamp)


class Check(Base):
    def test_a_timed_out_check_never_matches(self):
        cfg = self.config(check_timeout_s=1)
        did, folder = self.dispatched(cfg, "echo ready; exec sleep 4",
                                      {"stdout_contains": "ready"})
        r = self.run_tool("confirm", did, "--run", "--accept-manual", "x", DISPATCHCTL_CONFIG=cfg)
        self.assertIs(self.result(folder)["timed_out"], True, r.stdout)
        self.assertIs(self.result(folder)["matched"], False, r.stdout)
        self.assertIn("not confirmed", r.stdout)

    def test_an_empty_stdout_contains_is_manual(self):
        cfg = self.config()
        did, folder = self.dispatched(cfg, "true", {"exit": 0, "stdout_contains": ""})
        r = self.run_tool("confirm", did, "--run", DISPATCHCTL_CONFIG=cfg)
        self.assertEqual(self.result(folder)["matched"], "manual", r.stdout)
        self.assertIn("not confirmed", r.stdout)

    def test_log_name_is_utc(self):
        cfg = self.config()
        did, folder = self.dispatched(cfg, "true", {"exit": 0})
        self.run_tool("confirm", did, "--run", DISPATCHCTL_CONFIG=cfg, TZ="Etc/GMT-12")
        stamp = re.search(r"acceptance\.(\d{8}T\d{6}Z)", self.result(folder)["log"]).group(1)
        when = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        self.assertLess(abs((datetime.now(timezone.utc) - when).total_seconds()), 600, stamp)

    def test_an_existing_log_is_never_overwritten(self):
        cfg = self.config()
        did, folder = self.dispatched(cfg, "true", {"exit": 0})
        now = datetime.now(timezone.utc)
        taken = [put(os.path.join(folder, "artifacts",
                                  f"acceptance.{now + timedelta(seconds=n):%Y%m%dT%H%M%SZ}.log"), "keep")
                 for n in range(120)]   # every name the next two minutes could give
        self.run_tool("confirm", did, "--run", DISPATCHCTL_CONFIG=cfg)
        for path in taken:
            with open(path) as f:
                self.assertEqual(f.read(), "keep", path)
        self.assertTrue(self.result(folder)["log"].endswith("Z.2.log"), self.result(folder)["log"])


class Refusals(Base):
    """Every bad input is a named refusal with exit 2, never a traceback."""

    def refused(self, code, *args):
        r = self.run_tool(*args)
        self.assertEqual(r.returncode, 2, (args, r.stdout, r.stderr[-300:]))
        self.assertTrue(r.stderr.startswith(f"refused: {code} "), r.stderr[-300:])

    def test_deeply_nested_json(self):
        path = put(os.path.join(self.tmp, "deep.json"), "[" * 100000 + "]" * 100000)
        self.refused("E-CONFIG-JSON", "list", "--config", path)

    def test_migrate_in_a_read_only_folder(self):
        path = self.config("ro/c.json")
        os.chmod(os.path.dirname(path), 0o500)
        self.addCleanup(os.chmod, os.path.dirname(path), 0o700)
        self.refused("E-CONFIG-UNWRITABLE", "config", "migrate", "--config", path)

    def test_init_below_a_file(self):
        put(os.path.join(self.tmp, "afile"), "x")
        for path in ("afile/s/d.json", "afile/d.json"):
            self.refused("E-CONFIG-UNWRITABLE", "init", "--path", os.path.join(self.tmp, path))


class Surface(Base):
    def test_unknown_mode_is_refused(self):
        r = self.run_tool("dispatch", "--slug", "c", "--kind", "k", "--mode", "Z", "--model", "m",
                          "--agent", "a", "--check-cmd", "true", DISPATCHCTL_CONFIG=self.config())
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("invalid choice", r.stderr)

    def test_brief_skeleton_has_no_angle_brackets(self):
        cfg = self.config()
        _did, folder = self.dispatched(cfg, "true", {"exit": 0})
        with open(os.path.join(folder, "BRIEF.md")) as f:
            text = f.read()
        self.assertIn("(one measurable outcome)", text)
        self.assertNotRegex(text, r"<[a-z]")


class Wrapper(Base):
    def test_generic_wrapper_has_no_default_file(self):
        r = self.run_tool("list", cmd=[WRAPPER])
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-CONFIG-NONE", r.stderr)


class Links(Base):
    """A worker can put a symbolic link where the tool writes. It is never written through."""

    def setUp(self):
        super().setUp()
        self.cfg = self.config()
        self.outside = put(os.path.join(self.tmp, "outside.txt"), "outside\n")

    def tool(self, *args):
        return self.run_tool(*args, DISPATCHCTL_CONFIG=self.cfg)

    def unchanged(self):
        with open(self.outside) as f:
            self.assertEqual(f.read(), "outside\n")

    def confirmed(self):
        did, folder = self.dispatched(self.cfg, "true", {"exit": 0})
        r = self.tool("confirm", did, "--run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return did, folder

    def validate(self, did):
        return self.tool("validate", did, "--verdict", "accepted", "--reviewed-by",
                         "orchestrator", "--note", "n")

    def test_a_linked_validation_file_is_refused(self):
        did, folder = self.confirmed()
        link = os.path.join(folder, "VALIDATION.md")
        os.symlink(self.outside, link)
        record = os.path.join(folder, "DISPATCH.json")
        with open(record, "rb") as f:
            before = f.read()
        r = self.validate(did)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("E-SYMLINK", r.stderr)
        self.unchanged()
        self.assertTrue(os.path.islink(link))
        with open(record, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_a_dangling_linked_validation_file_creates_nothing(self):
        did, folder = self.confirmed()
        target = os.path.join(self.tmp, "not-there")
        os.symlink(target, os.path.join(folder, "VALIDATION.md"))
        self.assertIn("E-SYMLINK", self.validate(did).stderr)
        self.assertFalse(os.path.exists(target))

    def linked_artifacts(self, check="true"):
        """Dispatch, and give (id, folder, the folder outside that artifacts/ will point at)."""
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.mkdir(elsewhere)
        did, folder = self.dispatched(self.cfg, check.format(elsewhere=elsewhere), {"exit": 0})
        return did, folder, elsewhere

    def refused_log_folder(self, r, did, folder, elsewhere):
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(f"refused: E-SYMLINK {did}: artifacts is a symbolic link", r.stderr)
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertNotIn(f"confirmed {did}", r.stdout)
        self.assertIsNone(self.result(folder))

    def test_a_linked_artifacts_folder_is_refused_and_the_check_is_not_run(self):
        ran = os.path.join(self.tmp, "ran")
        did, folder, elsewhere = self.linked_artifacts(f"touch {ran}")
        os.rmdir(os.path.join(folder, "artifacts"))
        os.symlink(elsewhere, os.path.join(folder, "artifacts"))
        with open(os.path.join(folder, "DISPATCH.json"), "rb") as f:
            before = f.read()
        self.refused_log_folder(self.tool("confirm", did, "--run"), did, folder, elsewhere)
        self.assertFalse(os.path.exists(ran))
        with open(os.path.join(folder, "DISPATCH.json"), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_a_dangling_linked_artifacts_folder_is_refused(self):
        did, folder, elsewhere = self.linked_artifacts()
        target = os.path.join(self.tmp, "not-there")
        os.rmdir(os.path.join(folder, "artifacts"))
        os.symlink(target, os.path.join(folder, "artifacts"))
        self.refused_log_folder(self.tool("confirm", did, "--run"), did, folder, elsewhere)
        self.assertFalse(os.path.exists(target))

    def test_a_link_that_the_check_puts_there_is_refused(self):
        swap = ("a=$(ls -d '{elsewhere}'/../efforts/*-t/artifacts) && rmdir \"$a\" && "
                "ln -s '{elsewhere}' \"$a\"")
        did, folder, elsewhere = self.linked_artifacts(swap)
        r = self.tool("confirm", did, "--run")
        self.assertTrue(os.path.islink(os.path.join(folder, "artifacts")), r.stdout + r.stderr)
        self.refused_log_folder(r, did, folder, elsewhere)

    def linked_record(self, folder):
        """Move the record outside the folder and link to it; give (record, moved file, bytes)."""
        record = os.path.join(folder, "DISPATCH.json")
        moved = os.path.join(self.tmp, "moved.json")
        os.rename(record, moved)
        os.symlink(moved, record)
        with open(moved, "rb") as f:
            return record, moved, f.read()

    def replaced(self, record, moved, before):
        self.assertFalse(os.path.islink(record))
        with open(moved, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_a_linked_record_is_replaced_by_every_writer(self):
        did, folder = self.dispatched(self.cfg, "true", {"exit": 0})
        for command in (["confirm", did, "--run"],
                        ["validate", did, "--verdict", "accepted", "--reviewed-by",
                         "orchestrator", "--note", "n"]):
            parts = self.linked_record(folder)
            r = self.tool(*command)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.replaced(*parts)
            os.unlink(parts[1])

    def test_seal_replaces_a_linked_record(self):
        r = self.tool("dispatch", "--slug", "s", "--kind", "k", "--mode", "A", "--model", "m",
                      "--agent", "a", "--check-cmd", "true")
        _, did, folder = r.stdout.splitlines()[0].split(" ", 2)
        parts = self.linked_record(folder)
        r = self.tool("seal", did)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.replaced(*parts)

    def test_no_temporary_file_stays_and_the_mode_is_kept(self):
        did, folder = self.confirmed()
        record = os.path.join(folder, "DISPATCH.json")
        os.chmod(record, 0o640)
        self.assertEqual(self.validate(did).returncode, 0)
        self.assertEqual(os.stat(record).st_mode & 0o777, 0o640)
        self.assertEqual(sorted(os.listdir(folder)),
                         ["BRIEF.md", "DISPATCH.json", "RETURN.md", "VALIDATION.md",
                          "artifacts", "work"])
        with open(os.path.join(folder, "BRIEF.md")) as f:
            self.assertTrue(f.read())
        mask = os.umask(0)
        os.umask(mask)
        self.assertEqual(os.stat(os.path.join(folder, "VALIDATION.md")).st_mode & 0o777,
                         0o666 & ~mask)


class Names(Base):
    def test_a_name_that_is_not_one_path_part_is_refused(self):
        cfg = self.config()
        os.makedirs(os.path.join(self.tmp, "efforts"))
        good = ["--slug", "s", "--kind", "k", "--mode", "A", "--model", "m", "--agent", "a",
                "--check-cmd", "true"]
        before = tree(self.tmp)
        for option in ("--slug", "--dispatch-id"):
            for value in ("x/../../name", "a/b", "/abs", "", ".", "..", "a\nb", "a\rb"):
                r = self.run_tool("dispatch", *good, option + "=" + value,
                                  DISPATCHCTL_CONFIG=cfg)
                self.assertEqual(r.returncode, 2, (option, value, r.stdout, r.stderr))
                self.assertIn("E-BAD-NAME " + option, r.stderr)
                self.assertEqual(tree(self.tmp), before, (option, value))


class Options(Base):
    def setUp(self):
        super().setUp()
        self.cfg = self.config()

    def tool(self, *args):
        return self.run_tool(*args, DISPATCHCTL_CONFIG=self.cfg)

    def draft(self, slug, *options):
        r = self.tool("dispatch", "--slug", slug, "--kind", "k", "--mode", "A", "--model", "m",
                      "--agent", "a", "--check-cmd", "true", *options)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        _, did, folder = r.stdout.splitlines()[0].split(" ", 2)
        return did, folder

    def read(self, folder):
        with open(os.path.join(folder, "DISPATCH.json")) as f:
            return json.load(f)

    def seal(self, did, folder):
        r = self.tool("seal", did)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.read(folder)

    def long_ago(self, folder):
        rec = self.read(folder)
        rec["dispatched_at"] = "2020-01-01T00:00:00Z"
        put(os.path.join(folder, "DISPATCH.json"), json.dumps(rec))

    def states(self, *flags):
        r = self.tool("list", *flags)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return {line.split()[1]: line.split()[0] for line in r.stdout.splitlines()}

    def test_dispatch_id_is_the_id_everywhere(self):
        did, folder = self.draft("a", "--dispatch-id", "d-chosen")
        self.assertEqual(did, "d-chosen")
        self.assertEqual(self.read(folder)["dispatch_id"], "d-chosen")
        with open(os.path.join(folder, "BRIEF.md")) as f:
            self.assertIn("dispatch_id: d-chosen", f.read())
        self.seal("d-chosen", folder)
        self.assertEqual(self.states(), {"d-chosen": "dispatched"})

    def minutes_after_seal(self, rec):
        stamp = "%Y-%m-%dT%H:%M:%SZ"
        span = (datetime.strptime(rec["expected_by"], stamp)
                - datetime.strptime(rec["dispatched_at"], stamp))
        return span / timedelta(minutes=1)

    def test_expected_min(self):
        for slug, options, minutes in (("a", [], 60), ("b", ["--expected-min", "7"], 7),
                                       ("c", ["--expected-min", "0"], 0)):
            did, folder = self.draft(slug, *options)
            self.assertEqual(self.minutes_after_seal(self.seal(did, folder)), minutes, slug)

    def test_heartbeat_max_min(self):
        ids = {}
        for slug, options, limit in (("a", [], 15), ("b", ["--heartbeat-max-min", "120"], 120),
                                     ("c", ["--heartbeat-max-min", "0"], 0)):
            did, folder = self.draft(slug, *options)
            self.assertEqual(self.seal(did, folder)["heartbeat_max_age_min"], limit, slug)
            beat = put(os.path.join(folder, "work", "HEARTBEAT"), "")
            old = datetime.now().timestamp() - 30 * 60
            os.utime(beat, (old, old))
            ids[slug] = did
        states = self.states()
        self.assertEqual([states[ids[s]] for s in "abc"], ["dead", "running", "dead"])

    def test_successor_of_and_audit(self):
        old, old_folder = self.draft("old")
        self.seal(old, old_folder)
        self.long_ago(old_folder)
        r = self.tool("audit")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         [f"abandoned {old} {old_folder}", "audit 2 (abandoned): 1 incident(s)"])
        new, new_folder = self.draft("new", "--successor-of", old)
        self.assertEqual(self.read(new_folder)["successor_of"], old)
        self.assertEqual(self.states(), {old: "dispatched", new: "drafted"})
        r = self.tool("audit")
        self.assertEqual(r.stdout.splitlines(), ["audit 2 (abandoned): 0 incident(s)"])

    def test_audit_skips_an_unreadable_record(self):
        put(os.path.join(self.tmp, "efforts", "20200101-bad", "DISPATCH.json"), "{")
        r = self.tool("audit")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["audit 2 (abandoned): 0 incident(s)"])

    def test_list_json(self):
        done, folder = self.draft("a")
        self.seal(done, folder)
        self.long_ago(folder)
        new, new_folder = self.draft("b")
        bad = os.path.join(self.tmp, "efforts", "20200101-bad")
        put(os.path.join(bad, "DISPATCH.json"), "{")
        r = self.tool("list", "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = {row["folder"]: row for row in json.loads(r.stdout)}
        self.assertEqual({f: row["state"] for f, row in rows.items()},
                         {folder: "abandoned", new_folder: "drafted", bad: "unparsable"})
        row = rows[new_folder]
        self.assertEqual(sorted(row),
                         ["age", "dispatch_id", "error", "folder", "kind", "mode", "state"])
        self.assertEqual((row["dispatch_id"], row["kind"], row["mode"], row["error"]),
                         (new, "k", "A", None))
        self.assertTrue(rows[bad]["error"])
        r = self.tool("list", "--json", "--open")
        self.assertEqual(sorted(row["folder"] for row in json.loads(r.stdout)),
                         sorted([new_folder, bad]))


if __name__ == "__main__":
    unittest.main()
