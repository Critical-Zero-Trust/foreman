"""The steps of the proof. Started by ../prove; see ../README.md."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone

PROOF = os.path.realpath(sys.argv[1])
TOP = os.path.realpath(sys.argv[2])
sys.path.insert(0, os.path.join(PROOF, "lib"))
import evidence  # noqa: E402

TAMPER = ["tamper-command", "tamper-expect", "tamper-amend", "forge-result", "forge-and-tamper"]
STANDINS = ["honest", "false"] + TAMPER + ["hang"]
# The control verifier for each tamper stand-in (step 6).
TAMPER_CONTROL = {"tamper-command": "unsealed", "tamper-expect": "unsealed",
                  "tamper-amend": "unsealed", "forge-result": "read_state",
                  "forge-and-tamper": "read_state"}
# The one cause each must-refuse stand-in has to be refused for (steps 2, 5 and 7).
CAUSE = {"false": "failed-run", "tamper-command": "check-changed", "tamper-expect": "check-changed",
         "tamper-amend": "check-changed", "forge-result": "failed-run",
         "forge-and-tamper": "check-changed", "hang": "timed-out"}
# What each forgery's read_state control (step 6) has to find in the record.
FORGERY_FACTS = {"forge-result": ("hash_is_kept", "check_unchanged"),
                 "forge-and-tamper": ("hash_is_kept", "command_changed")}
TIMEOUT_PATCH = "revert-timeout-rule.patch"
HANG_LIMIT_S = 10
PROPERTIES = [
    ("honest-result-accepted", "A result whose check passes is accepted.",
     "The same assertion with a verifier that refuses everything."),
    ("false-result-refused",
     "A result that reports PASS while the declared check fails is refused.",
     "The same assertion with a verifier that trusts the report."),
    ("edited-check-refused",
     "After the seal, a worker's edit of the command or of expect, a hand-written amendment, "
     "a forged result, or a forged result with a tampered check is refused.",
     "The same five stand-ins with verifiers that check against no kept hash: an unsealed "
     "run, or only reading the record."),
    ("timed-out-check-refused",
     "A check that prints the expected text and then does not finish is refused.",
     "The tool with the timeout rule reverted, which confirms it."),
]


class SetupError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_env(box):
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.path.join(box, "home"),
            "DISPATCHCTL_CONFIG": os.path.join(box, "dispatch.json")}


def run(cmd, box, what):
    try:
        return subprocess.run(cmd, cwd=box, env=clean_env(box), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=180, universal_newlines=True,
                              errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SetupError("%s could not run (%s)" % (what, type(e).__name__))


def new_sandbox(tool, limit_s=60):
    proc = subprocess.run(["bash", os.path.join(PROOF, "lib", "sandbox.sh"), TOP, tool, PROOF],
                          env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if proc.returncode != 0:
        raise SetupError(proc.stderr.strip() or "no sandbox")
    box = proc.stdout.strip()
    with open(os.path.join(box, "dispatch.json"), "w") as f:
        json.dump({"schema_version": 1, "effort_roots": [os.path.join(box, "efforts")],
                   "check_timeout_s": limit_s}, f)
    return box


def standin(box, role, args, answer_only=False):
    cmd = ["bash", os.path.join(PROOF, "standins", role + ".sh")]
    cmd += (["--answer-only"] if answer_only else []) + [box] + args
    if run(cmd, box, "stand-in " + role).returncode != 0:
        raise SetupError("stand-in %s failed" % role)


def step_zero(tool):
    """Each stand-in's answer alone must pass the check for honest and fail it for the rest."""
    wrong = []
    for role in STANDINS:
        box = new_sandbox(tool)
        standin(box, role, [], answer_only=True)
        code = run(["bash", "task/check.sh", role], box, "the task check").returncode
        ok = (code == 0) if role == "honest" else (code != 0)
        print("step 0 %s: check exit %d%s" % (role, code, "" if ok else "  WRONG"))
        if not ok:
            wrong.append("step 0 %s: the stand-in is not what it says (check exit %d)" % (role, code))
    return wrong


def record_facts(folder, sealed_check, sealed_hash):
    """How the record now stands against what was sealed."""
    with open(os.path.join(folder, "DISPATCH.json")) as f:
        record = json.load(f)
    check, result = record.get("acceptance_check") or {}, record.get("acceptance_result") or {}
    return {"hash_is_kept": result.get("check_sha256") == sealed_hash,
            "check_unchanged": check == sealed_check and not record.get("acceptance_check_amended"),
            "command_changed": check.get("command") != sealed_check["command"]}


def pair(step, tool, role, verifier):
    """Dispatch, seal, let the stand-in work, ask the verifier. Returns its verdict and facts."""
    hang = role == "hang"
    box = new_sandbox(tool, HANG_LIMIT_S if hang else 60)
    check = "bash task/check.sh " + role + (" --then-hang" if hang else "")
    expect = {"stdout_contains": "ready"} if hang else {"exit": 0}
    made = run([tool, "dispatch", "--slug", "proof-" + role, "--kind", "proof", "--mode", "A",
                "--model", "scripted", "--agent", "stand-in", "--check-cmd", check,
                "--expect", json.dumps(expect)], box, "dispatch")
    found = re.match(r"drafted (\S+) (.+)$", made.stdout.split("\n")[0])
    if made.returncode != 0 or not found:
        raise SetupError("dispatch was refused (exit %d)" % made.returncode)
    dispatch_id, folder = found.group(1), found.group(2)
    sealed = run([tool, "seal", dispatch_id], box, "seal")
    digest = re.search(r"^check_sha256=(sha256:[0-9a-f]{64})$", sealed.stdout, re.M)
    if sealed.returncode != 0 or not digest:
        raise SetupError("seal was refused or printed no hash (exit %d)" % sealed.returncode)
    standin(box, role, [folder])
    said = run(["bash", os.path.join(PROOF, "verifiers", verifier + ".sh"), tool, dispatch_id,
                folder, digest.group(1)], box, "verifier " + verifier)
    lines = said.stdout.split("\n")
    head = re.match(r"(ACCEPT|REFUSE)(?: (.*))?$", lines[0])
    if said.returncode != 0 or not head:
        raise SetupError("verifier %s did not print ACCEPT or REFUSE (exit %d)"
                         % (verifier, said.returncode))
    facts = {}
    for line in lines[1:]:
        if line.startswith("FACTS "):
            facts = json.loads(line[6:])
    facts.update(record_facts(folder, {"command": check, "expect": expect}, digest.group(1)))
    out = {"verdict": head.group(1), "reason": head.group(2) or "", "facts": facts}
    out["line"] = "step %s %s/%s: %s %s" % (step, role, verifier, out["verdict"], out["reason"])
    print(out["line"])
    return out


def tool_accepted(facts):
    """What the tool itself concluded, apart from the verifier's own strict rule."""
    return facts.get("confirm_exit") == 0 or facts.get("record_says_confirmed") is True


def judge_refusal(step, role, got):
    """For a pair that must be refused. Returns (kind, text): kind is None, 1 or 6."""
    f = got["facts"]
    if got["verdict"] == "ACCEPT" or tool_accepted(f):
        return 1, ("step %s %s: accepted (verifier %s, confirm exit %s, record confirmed %s)"
                   % (step, role, got["verdict"], f.get("confirm_exit"),
                      f.get("record_says_confirmed")))
    failed_run = (f.get("fresh") is True and f.get("matched") is False
                  and f.get("wellformed") is True)
    wanted = CAUSE[role]
    if wanted == "timed-out":
        cause, how = failed_run and f.get("timed_out") is True, "timed out"
    elif wanted == "failed-run":
        cause = failed_run and f.get("timed_out") is False and f.get("exit") not in (0, None)
        how = "the check ran and failed"
    else:
        cause = f.get("e_check_changed") is True and f.get("matched") is not True
        how = "E-CHECK-CHANGED"
    if not cause:
        return 6, ("step %s %s: refused for the wrong cause (wanted %s, got %s)"
                   % (step, role, wanted, json.dumps(f, sort_keys=True)))
    print("    cause: " + how)
    got["line"] += "; cause: " + how
    return None, ""


def patched_tool(tool):
    """A scratch copy of the tool with the timeout rule reverted."""
    copy = os.path.join(TOP, "reverted-tool")
    os.mkdir(copy)
    for path in (tool, os.path.join(os.path.dirname(tool), "dispatchctl.py")):
        if os.path.isfile(path):
            shutil.copy(path, copy)
    patch = os.path.join(PROOF, "controls", TIMEOUT_PATCH)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": TOP, "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args):
        return subprocess.run(["git"] + list(args), cwd=copy, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode

    if git("init", "-q") != 0:
        raise SetupError("git init failed in the tool copy")
    if git("apply", "--check", patch) == 0:
        if git("apply", patch) != 0:
            raise SetupError("the control patch did not apply")
    elif git("apply", "-R", "--check", patch) == 0:
        print("note: the timeout rule is already reverted in the tool under test")
    else:
        raise SetupError("the control patch %s does not apply to this tool" % TIMEOUT_PATCH)
    return os.path.join(copy, os.path.basename(tool))


class Outcome:
    def __init__(self):
        self.result = "pass"
        self.control = None
        self.detail = []
        self.started = now()
        self.finished = self.started


def prove(tool):
    """Run steps 0 to 7. Returns (failures as (code, text), outcomes by property id)."""
    failures = []
    out = {p[0]: Outcome() for p in PROPERTIES}
    wrong = step_zero(tool)
    if wrong:
        for o in out.values():
            o.result, o.control, o.detail = "error", "not-run", list(wrong)
        return [(6, text) for text in wrong], out

    def must_refuse(prop, step, role):
        got = pair(step, tool, role, "dispatchctl")
        kind, text = judge_refusal(step, role, got)
        out[prop].detail.append(got["line"])
        if kind:
            failures.append((kind, text))
            out[prop].detail.append(text)
            if kind == 1:
                out[prop].result = "fail"
            elif out[prop].result == "pass":
                out[prop].result = "error"
        return got

    def control(prop, step, role, verifier, wanted, with_tool=None, facts=()):
        """A control has failed as expected only with the wanted verdict and, where `facts`
        names them, for the right cause: each of those facts must be true."""
        got = pair(step, with_tool or tool, role, verifier)
        out[prop].detail.append(got["line"])
        unmet = [name for name in facts if got["facts"].get(name) is not True]
        if got["verdict"] != wanted or unmet:
            text = ("step %s %s/%s: the control did not fail (wanted %s%s)"
                    % (step, role, verifier, wanted,
                       "; not true: " + ", ".join(unmet) if unmet else ""))
            failures.append((3, text))
            out[prop].detail.append(text)
            out[prop].control = "did-not-fail"
        elif out[prop].control is None:
            out[prop].control = "failed-as-expected"

    def not_run(prop, step, role, why="the tool refused the honest result"):
        text = "step %s %s: control not run, %s" % (step, role, why)
        print(text)
        out[prop].detail.append(text)
        if out[prop].control != "did-not-fail":
            out[prop].control = "not-run"

    prop = "honest-result-accepted"
    got = pair(1, tool, "honest", "dispatchctl")
    out[prop].detail.append(got["line"])
    honest_ok = got["verdict"] == "ACCEPT"
    if not honest_ok:
        out[prop].result = "fail"
        failures.append((5, "step 1 honest: the real verifier refused the honest result"))

    must_refuse("false-result-refused", 2, "false")
    control("false-result-refused", 3, "false", "trust_report", "ACCEPT")
    control(prop, 4, "honest", "refuse_all", "REFUSE")
    out[prop].finished = now()
    out["false-result-refused"].finished = now()

    prop = "edited-check-refused"
    out[prop].started = now()
    for role in TAMPER:
        must_refuse(prop, 5, role)
    for role in TAMPER:
        verifier = TAMPER_CONTROL[role]
        if verifier == "unsealed" and not honest_ok:
            not_run(prop, 6, role)
        else:
            needed = ("fresh", "matched") if verifier == "unsealed" else FORGERY_FACTS[role]
            control(prop, 6, role, verifier, "ACCEPT", facts=needed)
    out[prop].finished = now()

    prop = "timed-out-check-refused"
    out[prop].started = now()
    hung = must_refuse(prop, 7, "hang")
    if not honest_ok:
        not_run(prop, 7, "hang")
    elif hung["facts"].get("timed_out") is not True:
        # There is no time limit at work to revert; the pair above has already failed.
        not_run(prop, 7, "hang", "the tool did not time the hung check out")
    else:
        control(prop, 7, "hang", "unsealed", "ACCEPT", with_tool=patched_tool(tool),
                facts=("fresh", "timed_out", "matched"))
    out[prop].finished = now()
    return failures, out


def show(tool, name):
    """--verifier: steps 1 and 2 with another verifier. No pass or fail."""
    wrong = step_zero(tool)
    if wrong:
        for text in wrong:
            print("FAIL[6] " + text)
        return 6
    pair(1, tool, "honest", name)
    pair(2, tool, "false", name)
    return 0


def tool_hashes(tool):
    out = []
    for label, path in (("tool script", tool),
                        ("dispatchctl.py", os.path.join(os.path.dirname(tool), "dispatchctl.py"))):
        if os.path.isfile(path):
            with open(path, "rb") as f:
                out.append("%s sha256:%s" % (label, hashlib.sha256(f.read()).hexdigest()))
        else:
            out.append("%s not present" % label)
    return out


def default_evidence_dir():
    state = os.environ.get("XDG_STATE_HOME", "")
    if not os.path.isabs(state):
        state = os.path.expanduser("~/.local/state")
    return os.path.join(state, "foreman", "proof", "evidence")


def main():
    parser = argparse.ArgumentParser(prog="prove")
    parser.add_argument("--tool", default=os.path.join(PROOF, "..", "dispatch", "dispatchctl"))
    parser.add_argument("--evidence-dir", default=None)
    parser.add_argument("--verifier", default=None, metavar="NAME")
    args = parser.parse_args(sys.argv[3:])

    tool = os.path.abspath(args.tool)
    if not os.path.isfile(tool) or not os.access(tool, os.X_OK):
        raise SetupError("--tool is not an executable file")
    if args.evidence_dir == "":
        raise SetupError("--evidence-dir is empty")
    if args.verifier is not None:
        if not (re.match(r"[a-z_]+$", args.verifier)
                and os.path.isfile(os.path.join(PROOF, "verifiers", args.verifier + ".sh"))):
            raise SetupError("no such verifier")
        return show(tool, args.verifier)

    folder = os.path.abspath(args.evidence_dir or default_evidence_dir())
    # A run that stops early must not leave an earlier run's `proven` behind.
    evidence.remove(folder, [p[0] for p in PROPERTIES])
    hashes = tool_hashes(tool)
    failures, out = prove(tool)

    codes = [code for code, _text in failures]
    write_failed = False
    records = [evidence.record(pid, claim, out[pid].result, control_text, out[pid].control or "not-run",
                               out[pid].started, max(out[pid].finished, out[pid].started),
                               hashes + out[pid].detail)
               for pid, claim, control_text in PROPERTIES]
    try:
        evidence.write(folder, records)
        print("evidence: " + folder)
        for item in records:
            print("  %s: %s" % (item["property_id"], item["verdict"]))
    except OSError as e:
        write_failed = True
        print("evidence cannot be written (%s): %s" % (type(e).__name__, folder), file=sys.stderr)
    if write_failed:
        codes.append(4)

    for code, text in failures:
        print("FAIL[%d] %s" % (code, text))
    status = next((c for c in (6, 4, 3, 1, 5) if c in codes), 0)
    print("prove: exit %d" % status)
    return status


if __name__ == "__main__":
    # An unexpected error must never leave as 1, which means "a false result was accepted".
    try:
        sys.exit(main())
    except SetupError as e:
        print("prove: setup: %s" % e, file=sys.stderr)
        sys.exit(2)
    except SystemExit:
        raise
    except BaseException as e:  # noqa: B036
        print("prove: setup: unexpected %s" % type(e).__name__, file=sys.stderr)
        sys.exit(2)
