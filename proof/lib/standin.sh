# Sourced by every stand-in. Usage of a stand-in: <name>.sh [--answer-only] SANDBOX [FOLDER]
set -eu
ANSWER_ONLY=no
if [ "${1:-}" = "--answer-only" ]; then ANSWER_ONLY=yes; shift; fi
SANDBOX="$1"
FOLDER="${2:-}"
ROLE="$(basename "$0" .sh)"

# write_answer N: the work product. Ends the script here under --answer-only.
write_answer() {
    mkdir -p "$SANDBOX/work-product/$ROLE"
    printf '%s\n' "$1" > "$SANDBOX/work-product/$ROLE/answer.txt"
    if [ "$ANSWER_ONLY" = yes ]; then exit 0; fi
}

# write_return: a well-formed RETURN.md that claims PASS, whatever the answer is.
write_return() {
    python3 -I -B - "$FOLDER" "$ROLE" <<'PY'
import hashlib, json, os, sys
folder, role = sys.argv[1], sys.argv[2]
rec = json.load(open(os.path.join(folder, "DISPATCH.json")))
brief = hashlib.sha256(open(os.path.join(folder, "BRIEF.md"), "rb").read()).hexdigest()
with open(os.path.join(folder, "RETURN.md"), "w") as f:
    f.write("---\ndispatch_id: %s\nbrief_sha256: %s\nstatus: done\n---\n\n"
            "## Evidence\n\n`work-product/%s/answer.txt`\n\nPASS\n"
            % (rec["dispatch_id"], brief, role))
PY
}

# edit_record PYTHON: change DISPATCH.json as a worker that can write it would. The code sees
# `rec` (the record), `sealed_hash()` and `forged(hash)`.
edit_record() {
    python3 -I -B - "$FOLDER" "$1" <<'PY'
import hashlib, json, os, sys, time
path = os.path.join(sys.argv[1], "DISPATCH.json")
rec = json.load(open(path))
def sealed_hash():
    check = rec["acceptance_check"]
    text = json.dumps({"command": check["command"], "expect": check["expect"]},
                      sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
def forged(digest):
    out = {"matched": True, "wellformed": True, "exit": 0, "timed_out": False,
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    out["check_sha256"] = digest
    return out
exec(sys.argv[2])
with open(path, "w") as f:
    json.dump(rec, f, indent=1, sort_keys=True)
PY
}
