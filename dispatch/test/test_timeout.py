"""Tests for stopping a check: nothing it started may outlive the time limit or an interrupt.

Run:  python3 -m unittest discover -s dispatch/test -v
"""
import json
import os
import resource
import signal
import subprocess
import sys
import time
import unittest

from test_seal import EXIT0, Sealed
from test_seam import TOOL, put


def alive(pid):
    """True while the process runs. A finished one not yet collected does not count."""
    try:
        if os.path.isdir("/proc/self"):
            with open("/proc/%d/stat" % pid) as f:
                return f.read().rpartition(")")[2].split()[0] not in "ZX"
        return os.getsid(pid) > 0   # macOS gives an error for a finished process
    except OSError:
        return False


class StopsTheCheck(Sealed):
    def setUp(self):
        super().setUp()
        self.set_limit(2)
        self.pids = os.path.join(self.home, "pids")

    def tearDown(self):
        for pid in self.started():
            if alive(pid):
                os.kill(pid, signal.SIGKILL)
        super().tearDown()

    def set_limit(self, seconds):
        with open(self.cfg) as f:
            cfg = json.load(f)
        put(self.cfg, json.dumps(dict(cfg, check_timeout_s=seconds)))

    def start_tool(self, *args, command=None, ignored=(), group=False):
        def default_signals():   # a background job starts with Ctrl-C ignored
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
                signal.signal(sig, signal.SIG_IGN if sig in ignored else signal.SIG_DFL)

        return subprocess.Popen((command or [sys.executable, TOOL]) + list(args), cwd=self.cwd,
                                env=self.env(DISPATCHCTL_CONFIG=self.cfg),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                preexec_fn=default_signals, start_new_session=group)

    def started(self):
        if not os.path.exists(self.pids):
            return []
        with open(self.pids) as f:
            return [int(n) for n in f.read().split()]

    def wait_for(self, what, seconds=8):
        end = time.time() + seconds
        while time.time() < end:
            if what():
                return True
            time.sleep(0.05)
        return what()

    def assert_stopped(self, count):
        self.assertEqual(len(self.started()), count)
        self.assertTrue(self.wait_for(lambda: not any(map(alive, self.started()))),
                        "still running: %s" % [p for p in self.started() if alive(p)])

    def script(self, *lines):
        path = os.path.join(self.home, "check.sh")
        put(path, "\n".join(lines).replace("PIDS", self.pids) + "\n")
        return "bash " + path

    def test_children_and_grandchildren_are_stopped_at_the_limit(self):
        check = self.script("echo ready", "sleep 300 & echo $! >> PIDS",
                            "bash -c 'sleep 300 & echo $! >> PIDS; wait' &",
                            "echo $! >> PIDS", "wait")
        did, folder, kept = self.make(check, {"stdout_contains": "ready"})
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        result = self.record(folder)["acceptance_result"]
        self.assertIs(result["timed_out"], True)
        self.assertIs(result["matched"], False)
        self.assertIn("ready", result["stdout_tail"])
        self.assert_stopped(3)

    def test_a_child_that_holds_the_output_after_the_check_ended_is_stopped(self):
        did, folder, kept = self.make(self.script("sleep 300 & echo $! >> PIDS", "exit 0"))
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIs(self.record(folder)["acceptance_result"]["timed_out"], True)
        self.assert_stopped(1)

    def test_a_check_that_ends_in_time_is_unchanged(self):
        did, folder, kept = self.make("echo out; echo err >&2; exit 0",
                                      {"exit": 0, "stdout_contains": "err"})
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.record(folder)["acceptance_result"]["stdout_tail"], "out\nerr")

    def test_signals_to_the_tool_stop_the_check(self):
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            with self.subTest(signal=sig.name):
                if os.path.exists(self.pids):
                    os.remove(self.pids)
                check = self.script("sleep 300 & echo $! >> PIDS", "wait")
                self.set_limit(60)
                did, folder, kept = self.make(check, EXIT0, slug="s" + str(int(sig)))
                proc = self.start_tool("confirm", did, "--run", "--sealed", kept, "--strict")
                try:
                    self.assertTrue(self.wait_for(lambda: len(self.started()) == 1))
                    proc.send_signal(sig)
                    _, err = proc.communicate(timeout=15)
                    out = _
                finally:
                    if proc.poll() is None:
                        proc.kill()
                # Ctrl-C is caught for one line, then ends the tool by SIGINT. The others keep
                # their usual effect.
                self.assertEqual(proc.returncode, -sig)
                if sig == signal.SIGINT:
                    self.assertIn(b"well-formed:", out)
                    self.assertIn(b"interrupted: stopped by Ctrl-C", out)
                self.assertNotIn("Traceback", str(err))
                self.assertIsNone(self.record(folder).get("acceptance_result"))
                self.assert_stopped(1)

    def test_a_script_that_calls_the_tool_stops_after_ctrl_c(self):
        check = self.script("sleep 300 & echo $! >> PIDS", "wait")
        self.set_limit(60)
        did, folder, kept = self.make(check)
        proc = self.start_tool("confirm", did, "--run", group=True, command=[
            "bash", "-c", '"$@"; echo AFTER', "caller", sys.executable, TOOL])
        try:
            self.assertTrue(self.wait_for(lambda: len(self.started()) == 1))
            os.killpg(proc.pid, signal.SIGINT)   # as a terminal sends it
            out, _ = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
        self.assertIn(b"interrupted: stopped by Ctrl-C", out)
        self.assertNotIn(b"AFTER", out)
        self.assertEqual(proc.returncode, -signal.SIGINT)
        self.assert_stopped(1)

    def test_programs_in_another_process_group_are_stopped(self):
        # `set -m` gives each background job a group of its own, as timeout(1) does.
        check = self.script("set -m", "sleep 300 & echo $! >> PIDS", "wait")
        did, folder, kept = self.make(check)
        r = self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assert_stopped(1)

    def test_a_check_that_keeps_starting_programs_leaves_none(self):
        check = self.script("for i in $(seq 1 400); do", "sleep 300 & echo $! >> PIDS",
                            "sleep 0.01", "done", "wait")
        did, folder, kept = self.make(check)
        self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        self.assertGreater(len(self.started()), 5)
        self.assert_stopped(len(self.started()))

    def test_a_signal_during_the_start_stops_the_check(self):
        # The signal arrives after the check was started and before the tool knows its number.
        driver = put(os.path.join(self.home, "driver.py"), "\n".join((
            "import os, signal, subprocess, sys, time",
            "sys.path.insert(0, sys.argv[1])",
            "import dispatchctl",
            "class Popen(subprocess.Popen):",
            "    def __init__(self, *args, **kwargs):",
            "        super().__init__(*args, **kwargs)",
            "        if args[0][0] == 'bash':",
            "            while not os.path.exists(sys.argv[3]): time.sleep(0.02)",
            "            os.kill(os.getpid(), signal.SIGTERM)",
            "            time.sleep(0.1)",
            "subprocess.Popen = Popen",
            "dispatchctl.run_check(sys.argv[2], '.', 60)")) + "\n")
        check = self.script("sleep 300 & echo $! >> PIDS", "wait")
        proc = self.start_tool(os.path.dirname(TOOL), check, self.pids,
                               command=[sys.executable, driver])
        proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, -signal.SIGTERM)
        self.assert_stopped(1)

    def test_a_hang_up_that_the_caller_ignores_stays_ignored(self):
        check = self.script("echo $$ >> PIDS", "sleep 1", "echo done")
        self.set_limit(60)
        did, folder, kept = self.make(check, {"stdout_contains": "done"})
        proc = self.start_tool("confirm", did, "--run", "--sealed", kept, "--strict",
                               ignored=(signal.SIGHUP,))
        self.assertTrue(self.wait_for(lambda: self.started()))
        proc.send_signal(signal.SIGHUP)
        out = proc.communicate(timeout=30)[0]
        self.assertEqual(proc.returncode, 0, out)

    def test_a_check_has_its_whole_time(self):
        driver = put(os.path.join(self.home, "driver.py"), "\n".join((
            "import sys, time",
            "sys.path.insert(0, sys.argv[1])",
            "import dispatchctl",
            "began = time.monotonic()",
            "try: dispatchctl.run_check('sleep 300', '.', 1)",
            "except dispatchctl.subprocess.TimeoutExpired: pass",
            "sys.exit(0 if time.monotonic() - began >= 1 else 1)")) + "\n")
        proc = self.start_tool(os.path.dirname(TOOL), command=[sys.executable, driver])
        out = proc.communicate(timeout=30)[0]
        self.assertEqual(proc.returncode, 0, out)

    def test_it_needs_no_ps(self):
        folder = os.path.join(self.home, "bin")
        os.makedirs(folder)
        put(os.path.join(folder, "ps"), "#!/bin/bash\nexit 1\n")
        os.chmod(os.path.join(folder, "ps"), 0o755)
        did, _, kept = self.make(self.script("set -m", "sleep 300 & echo $! >> PIDS", "wait"))
        r = self.run_tool("confirm", did, "--run", "--sealed", kept, "--strict",
                          DISPATCHCTL_CONFIG=self.cfg, PATH=folder + ":" + os.environ["PATH"])
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("warning", r.stderr)
        self.assert_stopped(1)

    def test_what_cannot_be_stopped_is_named_and_does_not_hang_the_tool(self):
        driver = put(os.path.join(self.home, "driver.py"), "\n".join((
            "import os, sys",
            "sys.path.insert(0, sys.argv[1])",
            "import dispatchctl",
            "def refuse(pid, sig): raise PermissionError",
            "os.kill = refuse",
            "try: dispatchctl.run_check(sys.argv[2], '.', 1)",
            "except dispatchctl.subprocess.TimeoutExpired: print('timed out')")) + "\n")
        check = self.script("echo $$ >> PIDS", "sleep 300 & echo $! >> PIDS", "wait")
        began = time.time()
        proc = self.start_tool(os.path.dirname(TOOL), check,
                               command=[sys.executable, driver])
        out = proc.communicate(timeout=30)[0].decode()
        self.assertLess(time.time() - began, 20)
        self.assertIn("timed out", out)
        self.assertIn("warning: could not stop", out)
        for pid in self.started():
            self.assertIn(str(pid), out)

    @unittest.skipUnless(os.path.isdir("/proc/self"), "Linux only")
    def test_a_program_whose_main_thread_ended_is_stopped(self):
        program = put(os.path.join(self.home, "threads.py"), "\n".join((
            "import ctypes, threading, time",
            "threading.Thread(target=time.sleep, args=(300,)).start()",
            "ctypes.CDLL(None).pthread_exit(None)")) + "\n")
        check = self.script("set -m", sys.executable + " " + program + " & echo $! >> PIDS",
                            "sleep 300")
        did, _, kept = self.make(check)
        self.tool("confirm", did, "--run", "--sealed", kept, "--strict")
        pid = self.started()[0]
        self.assertTrue(self.wait_for(lambda: not os.path.isdir("/proc/%d/task" % pid)
                                      or len(os.listdir("/proc/%d/task" % pid)) < 2))
