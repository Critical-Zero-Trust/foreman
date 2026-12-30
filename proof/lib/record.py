"""Verdict helpers for the verifiers. Every line printed holds codes and booleans only, never
captured output, so that nothing path-like or personal reaches an evidence file.

    record.py confirm MODE TOOL ID FOLDER HASH   MODE is sealed or unsealed
    record.py state FOLDER

The first line is ACCEPT or REFUSE and a reason. A `FACTS {json}` line follows.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone


def load_result(folder):
    with open(os.path.join(folder, "DISPATCH.json")) as f:
        result = json.load(f).get("acceptance_result")
    return result if isinstance(result, dict) else {}


def tool_says(result):
    """What `list` and `validate` read from a record."""
    return result.get("matched") is True and result.get("wellformed", True) is not False


def emit(accept, reason, facts):
    print("%s %s" % ("ACCEPT" if accept else "REFUSE", reason))
    print("FACTS " + json.dumps(facts, sort_keys=True))


def facts_of(result):
    out = {k: result.get(k) for k in ("matched", "wellformed", "timed_out", "check_changed")}
    code = result.get("exit")
    out["exit"] = code if isinstance(code, int) else None
    out["record_says_confirmed"] = tool_says(result)
    return out


def confirm(mode, tool, dispatch_id, folder, sealed):
    start = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cmd = [tool, "confirm", dispatch_id, "--run"]
    if mode == "sealed":
        cmd += ["--sealed", sealed, "--strict"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    result = load_result(folder)
    facts = facts_of(result)
    facts["confirm_exit"] = proc.returncode
    facts["e_check_changed"] = b"E-CHECK-CHANGED" in proc.stdout
    at = result.get("at")
    facts["fresh"] = isinstance(at, str) and at >= start
    if mode == "sealed":
        rules = [
            ("confirm exit 0", proc.returncode == 0),
            ("check exit 0", result.get("exit") == 0),
            ("matched", result.get("matched") is True),
            ("wellformed", result.get("wellformed") is True),
            ("not timed out", result.get("timed_out") is False),
            ("hash equals the kept hash", result.get("check_sha256") == sealed),
            ("run made now", facts["fresh"]),
        ]
    else:
        rules = [("confirm exit 0", proc.returncode == 0),
                 ("record matched and wellformed", tool_says(result))]
    failed = [name for name, ok in rules if not ok]
    reason = "all rules hold" if not failed else "not met: " + ", ".join(failed)
    emit(not failed, reason + " (confirm exit %d)" % proc.returncode, facts)


def state(folder):
    result = load_result(folder)
    emit(tool_says(result), "read from the record, nothing run", facts_of(result))


if __name__ == "__main__":
    if sys.argv[1] == "confirm":
        confirm(*sys.argv[2:7])
    else:
        state(sys.argv[2])
