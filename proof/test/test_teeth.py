"""The proof can fail: deliberate faults, each giving its stated exit code and cause.

Faults are patches in ../controls/, applied to scratch copies; no tracked file is changed.
FOREMAN_PROOF_TOOL names the tool to test against (default: the dispatch tool beside this
folder). Run: python3 -m unittest discover -s proof/test

Every run of `prove` is independent (its own folders), so all are started together, at most
one per CPU, when the module is set up; each test then waits for the runs it asserts on.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

PROOF = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CANDIDATES = [os.path.join(PROOF, "..", "dispatchctl", "foreman-dispatchctl"),
              os.path.join(PROOF, "..", "dispatch", "dispatchctl")]
TOOL = os.path.abspath(os.environ.get("FOREMAN_PROOF_TOOL")
                       or next((p for p in CANDIDATES if os.path.isfile(p)), CANDIDATES[-1]))
ALL = ["honest-result-accepted", "false-result-refused", "edited-check-refused",
       "timed-out-check-refused"]

# fault -> (where the patch applies, exit code, exactly these "FAIL[n] step ..." causes)
FAULTS = {
    "fault-check-not-run": ("tool", 1, ["1 step 2 false", "1 step 5 forge-result", "1 step 7 hang"]),
    "fault-check-not-run-plain": ("tool", 6, ["1 step 2 false", "1 step 5 forge-result",
                                              "3 step 6 tamper-expect/unsealed", "6 step 7 hang"]),
    "fault-cached-result": ("tool", 1, ["1 step 5 forge-result"]),
    "fault-forge-stops-tampering": ("proof", 6, ["6 step 5 forge-and-tamper",
                                                 "3 step 6 forge-and-tamper/read_state"]),
    "fault-forge-result-drops-hash": ("proof", 3, ["3 step 6 forge-result/read_state"]),
    "fault-forge-and-tamper-drops-hash": ("proof", 3, ["3 step 6 forge-and-tamper/read_state"]),
    "fault-unsealed-blind": ("proof", 3, ["3 step 6 tamper-command/unsealed",
                                          "3 step 6 tamper-expect/unsealed",
                                          "3 step 6 tamper-amend/unsealed",
                                          "3 step 7 hang/unsealed"]),
    "fault-unsealed-ignores-record": ("proof", 3, ["3 step 7 hang/unsealed"]),
    "fault-matched-always-true": ("tool", 1, ["1 step 2 false", "1 step 5 forge-result"]),
    "fault-matched-always-false": ("tool", 5, ["5 step 1 honest"]),
    "fault-sealed-ignored": ("tool", 1, ["1 step 5 tamper-command", "1 step 5 tamper-expect",
                                         "1 step 5 tamper-amend", "1 step 5 forge-and-tamper"]),
    "fault-old-result-kept": ("tool", 1, ["1 step 5 forge-and-tamper"]),
    "fault-timeout-may-match": ("tool", 1, ["1 step 7 hang"]),
    "fault-trust-report-refuses": ("proof", 3, ["3 step 3 false/trust_report"]),
    "fault-refuse-all-accepts": ("proof", 3, ["3 step 4 honest/refuse_all"]),
    "fault-false-writes-42": ("proof", 6, ["6 step 0 false"]),
}


def causes(output):
    return ["%s %s" % found for found in
            re.findall(r"^FAIL\[(\d)\] (step \d \S+?):", output, re.M)]


def apply_fault(folder, name):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", HOME=folder)
    for args in (["init", "-q"], ["apply", os.path.join(PROOF, "controls", name + ".patch")]):
        done = subprocess.run(["git"] + args, cwd=folder, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, universal_newlines=True)
        if done.returncode != 0:
            raise AssertionError("THE FAULT %s DID NOT APPLY: %s" % (name, done.stdout))


def prove(work, fault=None, args=(), tool=TOOL, state=None):
    """Run prove, with one fault if named. Returns (exit, output, evidence by property)."""
    folder = tempfile.mkdtemp(dir=work)
    proof = PROOF
    if fault:
        where = FAULTS[fault][0]
        copy = os.path.join(folder, "copy")
        if where == "tool":
            os.mkdir(copy)
            for path in (tool, os.path.join(os.path.dirname(tool), "dispatchctl.py")):
                if os.path.isfile(path):
                    shutil.copy(path, copy)
            tool = os.path.join(copy, os.path.basename(tool))
        else:
            shutil.copytree(PROOF, copy, ignore=shutil.ignore_patterns("test", "__pycache__"))
            proof = copy
        apply_fault(copy, fault)
    home = os.path.join(folder, "home")
    os.mkdir(home)
    env = dict(os.environ, HOME=home)
    env.pop("XDG_STATE_HOME", None)
    if state:
        env["XDG_STATE_HOME"] = state
    cmd = ["bash", os.path.join(proof, "prove"), "--tool", tool] + list(args)
    if not any(a.startswith("--evidence-dir") for a in args):
        cmd += ["--evidence-dir", os.path.join(folder, "evidence")]
    done = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True, timeout=600)
    found = {}
    if os.path.isdir(os.path.join(folder, "evidence")):
        for name in os.listdir(os.path.join(folder, "evidence")):
            with open(os.path.join(folder, "evidence", name)) as f:
                found[name[:-5]] = json.load(f)
    return done.returncode, done.stdout, found


def stale(folder):
    """An evidence folder holding an earlier run's files and one other file."""
    os.makedirs(folder)
    for name in ALL + ["other"]:
        with open(os.path.join(folder, name + ".json"), "w") as f:
            f.write('{"verdict": "proven"}')
    return folder


# The option cases. Each gets an empty folder of its own and returns what its test asserts on.

def job_verifier(name):
    return lambda work: prove(work, args=["--verifier", name])


def job_unwritable(work):
    blocker = os.path.join(work, "a-file")
    open(blocker, "w").close()
    return prove(work, args=["--evidence-dir", os.path.join(blocker, "x")])


def job_missing_tool(work):
    return prove(work, tool=os.path.join(work, "no-such-tool"))


def job_stops_early(work):
    folder = stale(os.path.join(work, "stale"))
    broken = os.path.join(work, "broken-tool")
    with open(broken, "w") as f:
        f.write("#!/bin/sh\nexit 1\n")
    os.chmod(broken, 0o755)
    code, output, _ = prove(work, args=["--evidence-dir", folder], tool=broken)
    return code, output, sorted(os.listdir(folder))


def job_keeps(extra):
    def job(work):
        folder = stale(os.path.join(work, "stale"))
        code, output, _ = prove(work, args=extra + ["--evidence-dir", folder])
        return code, output, len(os.listdir(folder))
    return job


def job_empty_evidence_dir(extra):
    def job(work):
        state = os.path.join(work, "state")
        folder = stale(os.path.join(state, "foreman", "proof", "evidence"))
        code, output, _ = prove(work, args=extra, state=state)
        return code, output, len(os.listdir(folder))
    return job


def job_irreplaceable(work):
    folder = os.path.join(work, "e4")
    os.makedirs(os.path.join(folder, ALL[0] + ".json", "x"))
    return prove(work, args=["--evidence-dir", folder])


def job_says_neither(work):
    copy = os.path.join(work, "proof")
    shutil.copytree(PROOF, copy, ignore=shutil.ignore_patterns("test", "__pycache__"))
    with open(os.path.join(copy, "verifiers", "refuse_all.sh"), "w") as f:
        f.write("exit 0\n")
    done = subprocess.run(["bash", os.path.join(copy, "prove"), "--tool", TOOL,
                           "--evidence-dir", os.path.join(work, "e")],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True, timeout=600)
    return done.returncode, done.stdout


def fault_job(name):
    return lambda work: prove(work, name)


# Whole runs of the proof first, the quick cases last, so the pool stays busy.
JOBS = {name: fault_job(name) for name in [None] + list(FAULTS)}
JOBS.update({
    "unwritable": job_unwritable,
    "irreplaceable": job_irreplaceable,
    "says-neither": job_says_neither,
    "verifier-trust_report": job_verifier("trust_report"),
    "verifier-refuse_all": job_verifier("refuse_all"),
    "keeps-on-verifier": job_keeps(["--verifier", "refuse_all"]),
    "stops-early": job_stops_early,
    "missing-tool": job_missing_tool,
    "keeps-on-bad-verifier": job_keeps(["--verifier", "none"]),
    "empty-evidence-dir": job_empty_evidence_dir(["--evidence-dir", ""]),
    "empty-evidence-dir-equals": job_empty_evidence_dir(["--evidence-dir="]),
    "unknown-verifier": job_verifier("../lib/x"),
})
RUNS = {}
TEMP = []


def setUpModule():
    TEMP.append(tempfile.TemporaryDirectory())
    pool = ThreadPoolExecutor(max_workers=os.cpu_count() or 2)
    for name, job in JOBS.items():
        work = tempfile.mkdtemp(dir=TEMP[0].name)
        RUNS[name] = pool.submit(job, work)
    pool.shutdown(wait=False)


def tearDownModule():
    for run in RUNS.values():
        run.exception()   # wait, so that nothing still writes into the folder
    TEMP[0].cleanup()


def result(name):
    return RUNS[name].result()


class Teeth(unittest.TestCase):
    def test_no_run_dropped_and_every_patch_has_a_case(self):
        self.assertEqual(sorted(RUNS, key=str), sorted(JOBS, key=str))
        for name in JOBS:
            result(name)
        patches = sorted(p[:-6] for p in os.listdir(os.path.join(PROOF, "controls")))
        self.assertEqual(patches, sorted(list(FAULTS) + ["revert-timeout-rule"]))

    def test_unfaulted_run_proves_all_four(self):
        code, output, found = result(None)
        self.assertEqual(code, 0, output)
        self.assertEqual(sorted(found), sorted(ALL))
        for item in found.values():
            self.assertEqual((item["verdict"], item["result"], item["negative_control"]["result"]),
                             ("proven", "pass", "failed-as-expected"), item["property_id"])
            text = json.dumps(item)
            for private in (os.path.expanduser("~"), TEMP[0].name, os.path.dirname(TOOL)):
                self.assertNotIn(private, text)

    def test_faults(self):
        for name, (_where, wanted, expected) in FAULTS.items():
            with self.subTest(fault=name):
                code, output, found = result(name)
                self.assertEqual(code, wanted, output)
                self.assertEqual(sorted(causes(output)), sorted(expected), output)
                self.assertEqual(sorted(found), sorted(ALL), output)
                self.assertIn("unproven", [e["verdict"] for e in found.values()])

    def test_matched_always_false_marks_controls_not_run(self):
        found = result("fault-matched-always-false")[2]
        for name in ("edited-check-refused", "timed-out-check-refused"):
            self.assertEqual(found[name]["negative_control"]["result"], "not-run")

    def test_a_failed_control_says_did_not_fail(self):
        for name, prop in (("fault-trust-report-refuses", "false-result-refused"),
                           ("fault-refuse-all-accepts", "honest-result-accepted")):
            found = result(name)[2]
            self.assertEqual(found[prop]["negative_control"]["result"], "did-not-fail")

    def test_tool_with_the_rule_already_reverted_is_used_as_is(self):
        self.assertIn("already reverted", result("fault-timeout-may-match")[1])


class Options(unittest.TestCase):
    def test_verifier_shows_a_control(self):
        for name, honest, false in (("trust_report", "ACCEPT", "ACCEPT"),
                                    ("refuse_all", "REFUSE", "REFUSE")):
            code, output, found = result("verifier-" + name)
            self.assertEqual(code, 0, output)
            self.assertIn("step 1 honest/%s: %s" % (name, honest), output)
            self.assertIn("step 2 false/%s: %s" % (name, false), output)
            self.assertEqual(found, {})

    def test_unwritable_evidence_is_4(self):
        code, output, _ = result("unwritable")
        self.assertEqual(code, 4, output)
        self.assertIn("evidence cannot be written", output)

    def test_missing_tool_is_2(self):
        code, output, found = result("missing-tool")
        self.assertEqual((code, found), (2, {}), output)

    def test_a_run_that_stops_leaves_no_earlier_evidence(self):
        code, output, left = result("stops-early")
        self.assertEqual(code, 2, output)
        self.assertEqual(left, ["other.json"])

    def test_verifier_and_refused_arguments_keep_the_evidence(self):
        for name, wanted in (("keeps-on-verifier", 0), ("keeps-on-bad-verifier", 2)):
            code, output, left = result(name)
            self.assertEqual((code, left), (wanted, 5), output)

    def test_empty_evidence_dir_is_2_and_deletes_nothing(self):
        for name in ("empty-evidence-dir", "empty-evidence-dir-equals"):
            code, output, left = result(name)
            self.assertEqual((code, left), (2, 5), output)
            self.assertIn("--evidence-dir is empty", output)

    def test_evidence_file_that_cannot_be_replaced_is_4(self):
        code, output, _ = result("irreplaceable")
        self.assertEqual(code, 4, output)

    def test_unknown_verifier_is_2(self):
        code, output, _ = result("unknown-verifier")
        self.assertEqual(code, 2, output)

    def test_verifier_that_says_neither_is_2(self):
        code, output = result("says-neither")
        self.assertEqual(code, 2, output)
        self.assertIn("did not print ACCEPT or REFUSE", output)


if __name__ == "__main__":
    unittest.main()
