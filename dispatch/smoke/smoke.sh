#!/usr/bin/env bash
# smoke.sh -- self-test of dispatchctl. Every step uses a throwaway effort root (mktemp -d)
# or a copy of the synthetic records in fixtures/, always with its own DISPATCHCTL_CONFIG,
# so it never reads a real configuration or a real record.
# Writes out/<ts>/S*.json and SUMMARY.md. Exit 0 iff every step passes.
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DCTL_ROOT="$(cd "$HERE/.." && pwd)"
DCTL="$DCTL_ROOT/foreman-dispatchctl"            # the generic wrapper ...
[ -x "$DCTL" ] || DCTL="$DCTL_ROOT/dispatchctl"  # ... or its only name, where there is one

TS="$(python3 -c "import time; print(time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()))")"
RESULTS_DIR="$HERE/out/$TS"
mkdir -p "$RESULTS_DIR"

STATUS_S1="NOTRUN"; STATUS_S2="NOTRUN"; STATUS_S3="NOTRUN"; STATUS_S4="NOTRUN"; STATUS_S5="NOTRUN"; STATUS_S6="NOTRUN"; STATUS_S7="NOTRUN"
FAIL_ANY=0

log() { echo "[smoke] $*" >&2; }

TMP_ROOT="$(mktemp -d)"
cleanup() {
  log "teardown (trap): removing $TMP_ROOT"
  rm -rf "$TMP_ROOT" 2>/dev/null || true
}
trap cleanup EXIT

mk_cfg() { # mk_cfg <cfg_path> <efforts_root>
  python3 - "$1" "$2" <<'PY'
import json, sys
path, root = sys.argv[1], sys.argv[2]
json.dump({"schema_version": 1, "effort_roots": [root], "abandoned_after_h": 24}, open(path, "w"))
PY
}

get_id() { # get_id <folder>
  python3 -c "import json;print(json.load(open('$1/DISPATCH.json'))['dispatch_id'])"
}

write_return() { # write_return <folder> <id> <brief_sha256> <status>
  local folder="$1" id="$2" bh="$3" status="$4"
  mkdir -p "$folder/work"
  cat > "$folder/RETURN.md" <<EOF
---
dispatch_id: $id
brief_sha256: $bh
status: $status
---
# RETURN

## Status
$status.

## What was done
smoke fixture.

## Evidence
- \`work/HEARTBEAT\`
- \`RETURN.md\`

## Deviations
none

## Open issues / next steps
none
EOF
  touch "$folder/work/HEARTBEAT"
}

# ==================================================== S1 -- dispatch + seal + lint ==
log "S1: dispatch + seal produce a record that lint passes; unsealed shows drafted"
S1_OK=1; S1_DETAIL=""
S1_ROOT="$TMP_ROOT/s1-efforts"; mkdir -p "$S1_ROOT"
S1_CFG="$TMP_ROOT/s1-dispatch.json"; mk_cfg "$S1_CFG" "$S1_ROOT"
export DISPATCHCTL_CONFIG="$S1_CFG"

DISPATCH_OUT="$("$DCTL" dispatch --slug s1fix --kind generic --mode A --model sonnet \
  --agent worker-sonnet --issue "SMOKE#1" --check-cmd "true" --expect '{"exit":0}' \
  --root "$S1_ROOT" 2>"$RESULTS_DIR/S1-dispatch.err")"
DISPATCH_RC=$?
echo "$DISPATCH_OUT" > "$RESULTS_DIR/S1-dispatch.out"
[ $DISPATCH_RC -eq 0 ] || { S1_OK=0; S1_DETAIL="dispatch rc=$DISPATCH_RC"; }

S1_FOLDER="$S1_ROOT"/*-s1fix
S1_FOLDER="$(echo $S1_FOLDER)"
S1_ID="$(get_id "$S1_FOLDER" 2>/dev/null)"
[ -n "$S1_ID" ] || { S1_OK=0; S1_DETAIL="$S1_DETAIL no dispatch_id"; }

UNSEALED_STATE="$("$DCTL" list 2>/dev/null | awk -v id="$S1_ID" '$2==id{print $1}')"
[ "$UNSEALED_STATE" = "drafted" ] || { S1_OK=0; S1_DETAIL="$S1_DETAIL unsealed state='$UNSEALED_STATE' want drafted"; }

"$DCTL" seal "$S1_ID" >"$RESULTS_DIR/S1-seal.out" 2>&1
SEAL_RC=$?
[ $SEAL_RC -eq 0 ] || { S1_OK=0; S1_DETAIL="$S1_DETAIL seal rc=$SEAL_RC"; }

"$DCTL" lint >"$RESULTS_DIR/S1-lint.out" 2>&1
LINT_RC=$?
[ $LINT_RC -eq 0 ] || { S1_OK=0; S1_DETAIL="$S1_DETAIL lint rc=$LINT_RC: $(cat "$RESULTS_DIR/S1-lint.out")"; }

SEALED_STATE="$("$DCTL" list 2>/dev/null | awk -v id="$S1_ID" '$2==id{print $1}')"
[ "$SEALED_STATE" = "dispatched" ] || { S1_OK=0; S1_DETAIL="$S1_DETAIL sealed state='$SEALED_STATE' want dispatched"; }

if [ "$S1_OK" = "1" ]; then STATUS_S1="PASS"; else STATUS_S1="FAIL"; FAIL_ANY=1; fi
python3 - "$RESULTS_DIR/S1.json" "$STATUS_S1" "$S1_DETAIL" "$UNSEALED_STATE" "$SEALED_STATE" <<'PY'
import json, sys
out, status, detail, unsealed, sealed = sys.argv[1:6]
json.dump({"status": status, "detail": detail, "unsealed_state": unsealed,
           "sealed_state": sealed}, open(out, "w"), indent=2, sort_keys=True)
PY
log "S1: $STATUS_S1 $S1_DETAIL"
unset DISPATCHCTL_CONFIG

# ============================================== S2 -- list over every derived state ==
log "S2: list over a temp root with a fixture for every derived state"
S2_OK=1; S2_DETAIL=""
S2_ROOT="$TMP_ROOT/s2-efforts"; mkdir -p "$S2_ROOT"
S2_CFG="$TMP_ROOT/s2-dispatch.json"; mk_cfg "$S2_CFG" "$S2_ROOT"
export DISPATCHCTL_CONFIG="$S2_CFG"

mk_fixture() { # mk_fixture <slug>
  "$DCTL" dispatch --slug "$1" --kind generic --mode A --model sonnet --agent worker-sonnet \
    --issue "SMOKE#2" --check-cmd "true" --expect '{"exit":0}' --root "$S2_ROOT" \
    >/dev/null 2>>"$RESULTS_DIR/S2.err"
  echo "$S2_ROOT"/*-"$1" | tail -1
}

# drafted: created, never sealed
F_DRAFTED="$(mk_fixture drafted)"

# dispatched: sealed, no heartbeat yet, not overdue
F_DISPATCHED="$(mk_fixture dispatched)"
"$DCTL" seal "$(get_id "$F_DISPATCHED")" >/dev/null 2>>"$RESULTS_DIR/S2.err"

# running: sealed, fresh heartbeat
F_RUNNING="$(mk_fixture running)"
"$DCTL" seal "$(get_id "$F_RUNNING")" >/dev/null 2>>"$RESULTS_DIR/S2.err"
mkdir -p "$F_RUNNING/work"; touch "$F_RUNNING/work/HEARTBEAT"

# dead: sealed, heartbeat older than heartbeat_max_age_min, no RETURN.md
F_DEAD="$(mk_fixture dead)"
"$DCTL" seal "$(get_id "$F_DEAD")" >/dev/null 2>>"$RESULTS_DIR/S2.err"
mkdir -p "$F_DEAD/work"; touch "$F_DEAD/work/HEARTBEAT"
python3 -c "import os,time; os.utime('$F_DEAD/work/HEARTBEAT', (time.time()-3600, time.time()-3600))"

# overdue: sealed, expected_by in the past, no heartbeat, no RETURN.md
F_OVERDUE="$(mk_fixture overdue)"
"$DCTL" seal "$(get_id "$F_OVERDUE")" >/dev/null 2>>"$RESULTS_DIR/S2.err"
python3 - "$F_OVERDUE/DISPATCH.json" <<'PY'
import json, sys, datetime
p = sys.argv[1]
r = json.load(open(p))
r["expected_by"] = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
json.dump(r, open(p, "w"), indent=1, sort_keys=True)
PY

# returned: RETURN.md present, well-formed, not yet confirmed
F_RETURNED="$(mk_fixture returned)"
RID="$(get_id "$F_RETURNED")"
"$DCTL" seal "$RID" >/dev/null 2>>"$RESULTS_DIR/S2.err"
RBH="$(python3 -c "import json;print(json.load(open('$F_RETURNED/DISPATCH.json'))['brief_sha256'])")"
write_return "$F_RETURNED" "$RID" "$RBH" "done"

# confirmed: RETURN.md present, confirm --run against a passing check
F_CONFIRMED="$(mk_fixture confirmed)"
CID="$(get_id "$F_CONFIRMED")"
"$DCTL" seal "$CID" >/dev/null 2>>"$RESULTS_DIR/S2.err"
CBH="$(python3 -c "import json;print(json.load(open('$F_CONFIRMED/DISPATCH.json'))['brief_sha256'])")"
write_return "$F_CONFIRMED" "$CID" "$CBH" "done"
"$DCTL" confirm "$CID" --run >/dev/null 2>>"$RESULTS_DIR/S2.err"

# accepted: confirmed + validate --verdict accepted
F_ACCEPTED="$(mk_fixture accepted)"
AID="$(get_id "$F_ACCEPTED")"
"$DCTL" seal "$AID" >/dev/null 2>>"$RESULTS_DIR/S2.err"
ABH="$(python3 -c "import json;print(json.load(open('$F_ACCEPTED/DISPATCH.json'))['brief_sha256'])")"
write_return "$F_ACCEPTED" "$AID" "$ABH" "done"
"$DCTL" confirm "$AID" --run >/dev/null 2>>"$RESULTS_DIR/S2.err"
"$DCTL" validate "$AID" --verdict accepted --reviewed-by "orchestrator (smoke)" --note "smoke ok" \
  >/dev/null 2>>"$RESULTS_DIR/S2.err"

# gap: confirmed + validate --verdict gap
F_GAP="$(mk_fixture gap)"
GID="$(get_id "$F_GAP")"
"$DCTL" seal "$GID" >/dev/null 2>>"$RESULTS_DIR/S2.err"
GBH="$(python3 -c "import json;print(json.load(open('$F_GAP/DISPATCH.json'))['brief_sha256'])")"
write_return "$F_GAP" "$GID" "$GBH" "partial"
"$DCTL" confirm "$GID" --run >/dev/null 2>>"$RESULTS_DIR/S2.err"
"$DCTL" validate "$GID" --verdict gap --reviewed-by "orchestrator (smoke)" --note "found a gap" \
  >/dev/null 2>>"$RESULTS_DIR/S2.err"

# abandoned: sealed 30h ago, no RETURN.md, no successor
F_ABANDONED="$(mk_fixture abandoned)"
"$DCTL" seal "$(get_id "$F_ABANDONED")" >/dev/null 2>>"$RESULTS_DIR/S2.err"
python3 - "$F_ABANDONED/DISPATCH.json" <<'PY'
import json, sys, datetime
p = sys.argv[1]
r = json.load(open(p))
r["dispatched_at"] = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
json.dump(r, open(p, "w"), indent=1, sort_keys=True)
PY

LIST_OUT="$("$DCTL" list 2>"$RESULTS_DIR/S2-list.err")"
echo "$LIST_OUT" > "$RESULTS_DIR/S2-list.out"
LIST_OPEN_OUT="$("$DCTL" list --open 2>>"$RESULTS_DIR/S2-list.err")"
echo "$LIST_OPEN_OUT" > "$RESULTS_DIR/S2-list-open.out"

check_state() { # check_state <folder> <want>
  local id got
  id="$(get_id "$1")"
  got="$(echo "$LIST_OUT" | awk -v i="$id" '$2==i{print $1}')"
  if [ "$got" != "$2" ]; then
    S2_OK=0
    S2_DETAIL="$S2_DETAIL [$1: got='$got' want='$2']"
  fi
}
check_state "$F_DRAFTED" "drafted"
check_state "$F_DISPATCHED" "dispatched"
check_state "$F_RUNNING" "running"
check_state "$F_DEAD" "dead"
check_state "$F_OVERDUE" "overdue"
check_state "$F_RETURNED" "returned"
check_state "$F_CONFIRMED" "confirmed"
check_state "$F_ACCEPTED" "accepted"
check_state "$F_GAP" "gap"
check_state "$F_ABANDONED" "abandoned"

# --open must hide abandoned, keep everything else
ABANDONED_ID="$(get_id "$F_ABANDONED")"
if echo "$LIST_OPEN_OUT" | awk -v i="$ABANDONED_ID" '$2==i{found=1} END{exit !found}'; then
  S2_OK=0; S2_DETAIL="$S2_DETAIL [list --open still shows abandoned]"
fi
ACCEPTED_ID="$(get_id "$F_ACCEPTED")"
if ! echo "$LIST_OPEN_OUT" | awk -v i="$ACCEPTED_ID" '$2==i{found=1} END{exit !found}'; then
  S2_OK=0; S2_DETAIL="$S2_DETAIL [list --open dropped accepted]"
fi

if [ "$S2_OK" = "1" ]; then STATUS_S2="PASS"; else STATUS_S2="FAIL"; FAIL_ANY=1; fi
python3 - "$RESULTS_DIR/S2.json" "$STATUS_S2" "$S2_DETAIL" <<'PY'
import json, sys
out, status, detail = sys.argv[1:4]
json.dump({"status": status, "detail": detail}, open(out, "w"), indent=2, sort_keys=True)
PY
log "S2: $STATUS_S2 $S2_DETAIL"
unset DISPATCHCTL_CONFIG

# ============================================================== S3 -- confirm cases ==
log "S3: confirm well-formed+true, wrong brief hash, check exits 1"
S3_OK=1; S3_DETAIL=""
S3_ROOT="$TMP_ROOT/s3-efforts"; mkdir -p "$S3_ROOT"
S3_CFG="$TMP_ROOT/s3-dispatch.json"; mk_cfg "$S3_CFG" "$S3_ROOT"
export DISPATCHCTL_CONFIG="$S3_CFG"

# 3a: well-formed, check command "true" -> confirmed
"$DCTL" dispatch --slug 3a --kind generic --mode A --model sonnet --agent worker-sonnet \
  --issue "SMOKE#3a" --check-cmd "true" --expect '{"exit":0}' --root "$S3_ROOT" >/dev/null
F3A="$S3_ROOT"/*-3a; F3A="$(echo $F3A)"
ID3A="$(get_id "$F3A")"
"$DCTL" seal "$ID3A" >/dev/null
BH3A="$(python3 -c "import json;print(json.load(open('$F3A/DISPATCH.json'))['brief_sha256'])")"
write_return "$F3A" "$ID3A" "$BH3A" "done"
"$DCTL" confirm "$ID3A" --run >"$RESULTS_DIR/S3a-confirm.out" 2>&1
S3A_RC=$?
[ $S3A_RC -eq 0 ] || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3a rc=$S3A_RC"; }
grep -q "well-formed: True" "$RESULTS_DIR/S3a-confirm.out" || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3a not well-formed"; }
grep -q "confirmed $ID3A" "$RESULTS_DIR/S3a-confirm.out" || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3a not confirmed"; }
STATE_3A="$("$DCTL" list 2>/dev/null | awk -v i="$ID3A" '$2==i{print $1}')"
[ "$STATE_3A" = "confirmed" ] || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3a derived='$STATE_3A'"; }

# 3b: wrong brief hash -> not well-formed
"$DCTL" dispatch --slug 3b --kind generic --mode A --model sonnet --agent worker-sonnet \
  --issue "SMOKE#3b" --check-cmd "true" --expect '{"exit":0}' --root "$S3_ROOT" >/dev/null
F3B="$S3_ROOT"/*-3b; F3B="$(echo $F3B)"
ID3B="$(get_id "$F3B")"
"$DCTL" seal "$ID3B" >/dev/null
write_return "$F3B" "$ID3B" "sha256:0000000000000000000000000000000000000000000000000000000000000000" "done"
"$DCTL" confirm "$ID3B" >"$RESULTS_DIR/S3b-confirm.out" 2>&1
S3B_RC=$?
[ $S3B_RC -eq 1 ] || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3b rc=$S3B_RC want 1"; }
grep -q "well-formed: False" "$RESULTS_DIR/S3b-confirm.out" || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3b well-formed unexpectedly True"; }

# 3c: check exits 1 -> confirmed=false, recorded
"$DCTL" dispatch --slug 3c --kind generic --mode A --model sonnet --agent worker-sonnet \
  --issue "SMOKE#3c" --check-cmd "false" --expect '{"exit":0}' --root "$S3_ROOT" >/dev/null
F3C="$S3_ROOT"/*-3c; F3C="$(echo $F3C)"
ID3C="$(get_id "$F3C")"
"$DCTL" seal "$ID3C" >/dev/null
BH3C="$(python3 -c "import json;print(json.load(open('$F3C/DISPATCH.json'))['brief_sha256'])")"
write_return "$F3C" "$ID3C" "$BH3C" "done"
"$DCTL" confirm "$ID3C" --run >"$RESULTS_DIR/S3c-confirm.out" 2>&1
grep -q "matched=False" "$RESULTS_DIR/S3c-confirm.out" || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3c matched not False"; }
AR3C="$(python3 -c "import json;print(json.load(open('$F3C/DISPATCH.json'))['acceptance_result']['matched'])")"
[ "$AR3C" = "False" ] || { S3_OK=0; S3_DETAIL="$S3_DETAIL 3c acceptance_result.matched='$AR3C'"; }

if [ "$S3_OK" = "1" ]; then STATUS_S3="PASS"; else STATUS_S3="FAIL"; FAIL_ANY=1; fi
python3 - "$RESULTS_DIR/S3.json" "$STATUS_S3" "$S3_DETAIL" <<'PY'
import json, sys
out, status, detail = sys.argv[1:4]
json.dump({"status": status, "detail": detail}, open(out, "w"), indent=2, sort_keys=True)
PY
log "S3: $STATUS_S3 $S3_DETAIL"
unset DISPATCHCTL_CONFIG

# ============================================================== S4 -- validate cases ==
log "S4: validate refuses on unconfirmed; writes VALIDATION on confirmed"
S4_OK=1; S4_DETAIL=""
S4_ROOT="$TMP_ROOT/s4-efforts"; mkdir -p "$S4_ROOT"
S4_CFG="$TMP_ROOT/s4-dispatch.json"; mk_cfg "$S4_CFG" "$S4_ROOT"
export DISPATCHCTL_CONFIG="$S4_CFG"

"$DCTL" dispatch --slug 4a --kind generic --mode A --model sonnet --agent worker-sonnet \
  --issue "SMOKE#4a" --check-cmd "true" --expect '{"exit":0}' --root "$S4_ROOT" >/dev/null
F4A="$S4_ROOT"/*-4a; F4A="$(echo $F4A)"
ID4A="$(get_id "$F4A")"
"$DCTL" seal "$ID4A" >/dev/null
"$DCTL" validate "$ID4A" --verdict accepted --reviewed-by "orchestrator (smoke)" --note "x" \
  >"$RESULTS_DIR/S4a-validate.out" 2>&1
S4A_RC=$?
[ $S4A_RC -eq 2 ] || { S4_OK=0; S4_DETAIL="$S4_DETAIL 4a rc=$S4A_RC want 2 (refused)"; }
[ -f "$F4A/VALIDATION.md" ] && { S4_OK=0; S4_DETAIL="$S4_DETAIL 4a wrote VALIDATION.md unexpectedly"; }

BH4A="$(python3 -c "import json;print(json.load(open('$F4A/DISPATCH.json'))['brief_sha256'])")"
write_return "$F4A" "$ID4A" "$BH4A" "done"
"$DCTL" confirm "$ID4A" --run >/dev/null 2>&1
"$DCTL" validate "$ID4A" --verdict accepted --reviewed-by "orchestrator (smoke)" --note "looks good" \
  >"$RESULTS_DIR/S4b-validate.out" 2>&1
S4B_RC=$?
[ $S4B_RC -eq 0 ] || { S4_OK=0; S4_DETAIL="$S4_DETAIL 4b rc=$S4B_RC"; }
[ -f "$F4A/VALIDATION.md" ] || { S4_OK=0; S4_DETAIL="$S4_DETAIL 4b VALIDATION.md not written"; }
grep -q "verdict: accepted" "$F4A/VALIDATION.md" 2>/dev/null || { S4_OK=0; S4_DETAIL="$S4_DETAIL 4b verdict missing"; }

if [ "$S4_OK" = "1" ]; then STATUS_S4="PASS"; else STATUS_S4="FAIL"; FAIL_ANY=1; fi
python3 - "$RESULTS_DIR/S4.json" "$STATUS_S4" "$S4_DETAIL" <<'PY'
import json, sys
out, status, detail = sys.argv[1:4]
json.dump({"status": status, "detail": detail}, open(out, "w"), indent=2, sort_keys=True)
PY
log "S4: $STATUS_S4 $S4_DETAIL"
unset DISPATCHCTL_CONFIG

# ================================== S5 -- list over the committed synthetic records ==
log "S5: list over a copy of fixtures/ shows every derived state and writes nothing"
S5_OK=1; S5_DETAIL=""
S5_DIR="$TMP_ROOT/s5"; cp -R "$HERE/fixtures" "$S5_DIR"
python3 - "$S5_DIR/efforts" <<'PY'
import glob, sys
root = sys.argv[1]
for p in glob.glob(root + "/*/DISPATCH.json"):
    s = open(p).read()
    if "__EFFORT_ROOT__" in s:
        open(p, "w").write(s.replace("__EFFORT_ROOT__", root))
PY
export DISPATCHCTL_CONFIG="$S5_DIR/dispatch.json"
# shasum is missing on some Linux images. With neither tool the step fails: two empty hashes are equal.
if command -v shasum >/dev/null 2>&1
then SHA_TOOL=shasum
elif command -v sha256sum >/dev/null 2>&1
then SHA_TOOL=sha256sum
else
  SHA_TOOL=""
  S5_OK=0
  S5_DETAIL="$S5_DETAIL no shasum or sha256sum"
fi
tree_hash() {
  [ -n "$SHA_TOOL" ] &&
    (cd "$S5_DIR" && find . -type f | LC_ALL=C sort | xargs "$SHA_TOOL" | "$SHA_TOOL")
}
BEFORE_HASH="$(tree_hash)"
"$DCTL" list >"$RESULTS_DIR/S5-list.out" 2>"$RESULTS_DIR/S5-list.err"
S5_RC=$?
[ $S5_RC -eq 0 ] || { S5_OK=0; S5_DETAIL="$S5_DETAIL list rc=$S5_RC"; }
[ -s "$RESULTS_DIR/S5-list.err" ] && { S5_OK=0; S5_DETAIL="$S5_DETAIL stderr: $(cat "$RESULTS_DIR/S5-list.err")"; }
for want in drafted dispatched running dead overdue returned confirmed accepted gap abandoned; do
  got="$(awk -v i="d-fixture-$want" '$2==i{print $1}' "$RESULTS_DIR/S5-list.out")"
  [ "$got" = "$want" ] || { S5_OK=0; S5_DETAIL="$S5_DETAIL [$want: got='$got']"; }
done
for extra in amended badamend; do
  got="$(awk -v i="d-fixture-$extra" '$2==i{print $1}' "$RESULTS_DIR/S5-list.out")"
  [ "$got" = "dispatched" ] || { S5_OK=0; S5_DETAIL="$S5_DETAIL [$extra: got='$got']"; }
done
grep -q "^unparsable .*20200101-unparsable" "$RESULTS_DIR/S5-list.out" || { S5_OK=0; S5_DETAIL="$S5_DETAIL no unparsable line"; }
"$DCTL" list --open >"$RESULTS_DIR/S5-list-open.out" 2>&1
grep -q "d-fixture-abandoned" "$RESULTS_DIR/S5-list-open.out" && { S5_OK=0; S5_DETAIL="$S5_DETAIL --open shows abandoned"; }
grep -q "d-fixture-accepted" "$RESULTS_DIR/S5-list-open.out" || { S5_OK=0; S5_DETAIL="$S5_DETAIL --open dropped accepted"; }
[ "$BEFORE_HASH" = "$(tree_hash)" ] || { S5_OK=0; S5_DETAIL="$S5_DETAIL list wrote to the records"; }

if [ "$S5_OK" = "1" ]; then STATUS_S5="PASS"; else STATUS_S5="FAIL"; FAIL_ANY=1; fi
python3 - "$RESULTS_DIR/S5.json" "$STATUS_S5" "$S5_DETAIL" <<'PY'
import json, sys
out, status, detail = sys.argv[1:4]
json.dump({"status": status, "detail": detail}, open(out, "w"), indent=2, sort_keys=True)
PY
log "S5: $STATUS_S5 $S5_DETAIL"
unset DISPATCHCTL_CONFIG

# ================================================== S6 -- dead effort-path refusal ==
log "S6: seal refuses a wrong-folder token; accepts a not-yet-existing in-folder one; lint warns on sealed history"
S6_OK=1; S6_DETAIL=""
S6_ROOT="$TMP_ROOT/s6-efforts"; mkdir -p "$S6_ROOT"
S6_CFG="$TMP_ROOT/s6-dispatch.json"; mk_cfg "$S6_CFG" "$S6_ROOT"
export DISPATCHCTL_CONFIG="$S6_CFG"

# 6a: dispatch with a clean check-cmd, then hand-edit acceptance_check.command to name a
# SIBLING folder under the same effort root that is not this dispatch's own -- seal must
# refuse, exit 2, message quoting E-SEAL-DEAD-PATH and the offending token; nothing recorded.
"$DCTL" dispatch --slug 6a --kind generic --mode A --model sonnet --agent worker-sonnet \
  --issue "SMOKE#6a" --check-cmd "true" --expect '{"exit":0}' --root "$S6_ROOT" >/dev/null
F6A="$S6_ROOT"/*-6a; F6A="$(echo $F6A)"
ID6A="$(get_id "$F6A")"
python3 - "$F6A/DISPATCH.json" "$S6_ROOT" <<'PY'
import json, sys
p, root = sys.argv[1], sys.argv[2]
r = json.load(open(p))
r["acceptance_check"]["command"] = f"cat {root}/20200101-some-other-dispatch/artifacts/x.txt"
json.dump(r, open(p, "w"), indent=1, sort_keys=True)
PY
"$DCTL" seal "$ID6A" >"$RESULTS_DIR/S6a-seal.out" 2>"$RESULTS_DIR/S6a-seal.err"
S6A_RC=$?
[ $S6A_RC -eq 2 ] || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6a rc=$S6A_RC want 2"; }
grep -q "E-SEAL-DEAD-PATH" "$RESULTS_DIR/S6a-seal.err" || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6a message missing E-SEAL-DEAD-PATH: $(cat "$RESULTS_DIR/S6a-seal.err")"; }
grep -q "20200101-some-other-dispatch" "$RESULTS_DIR/S6a-seal.err" || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6a message missing offending token"; }
BH6A="$(python3 -c "import json;print(json.load(open('$F6A/DISPATCH.json'))['brief_sha256'])")"
[ "$BH6A" = "None" ] || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6a brief_sha256 got written despite refusal ($BH6A)"; }

# 6b: check-cmd names a file that does not exist YET but is inside this dispatch's own
# folder -- dispatch and seal must both succeed (existence is never required, only the
# folder name matching).
"$DCTL" dispatch --slug 6b --kind generic --mode A --model sonnet --agent worker-sonnet \
  --issue "SMOKE#6b" --check-cmd "cat $S6_ROOT/$(date +%Y%m%d)-6b/artifacts/not-yet-created.txt" \
  --expect '{"exit":0}' --root "$S6_ROOT" >"$RESULTS_DIR/S6b-dispatch.out" 2>&1
S6B_DISPATCH_RC=$?
[ $S6B_DISPATCH_RC -eq 0 ] || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6b dispatch rc=$S6B_DISPATCH_RC: $(cat "$RESULTS_DIR/S6b-dispatch.out")"; }
F6B="$S6_ROOT"/*-6b; F6B="$(echo $F6B)"
ID6B="$(get_id "$F6B" 2>/dev/null)"
if [ -n "$ID6B" ]; then
  "$DCTL" seal "$ID6B" >"$RESULTS_DIR/S6b-seal.out" 2>&1
  S6B_SEAL_RC=$?
  [ $S6B_SEAL_RC -eq 0 ] || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6b seal rc=$S6B_SEAL_RC: $(cat "$RESULTS_DIR/S6b-seal.out")"; }
else
  S6_OK=0; S6_DETAIL="$S6_DETAIL 6b dispatch produced no dispatch_id"
fi
unset DISPATCHCTL_CONFIG

# 6c: lint over the records copied in S5. A record sealed with a dead effort path is a
# warning (L-D5), not the refusal code of seal; with a valid amendment it is info; with an
# amendment that is still wrong it is L-D6. The one finding is the unparsable record.
DISPATCHCTL_CONFIG="$S5_DIR/dispatch.json" "$DCTL" lint >"$RESULTS_DIR/S6c-lint.out" 2>&1
grep -q "^L-D5 d-fixture-deadpath: .*\[warning" "$RESULTS_DIR/S6c-lint.out" || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6c L-D5 warning missing"; }
grep -q "^L-D5 d-fixture-amended: .*\[info\]" "$RESULTS_DIR/S6c-lint.out" || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6c L-D5 info missing"; }
grep -q "^L-D6 d-fixture-badamend: .*\[warning\]" "$RESULTS_DIR/S6c-lint.out" || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6c L-D6 missing"; }
grep -q "E-SEAL-DEAD-PATH" "$RESULTS_DIR/S6c-lint.out" && { S6_OK=0; S6_DETAIL="$S6_DETAIL 6c lint used the seal refusal code"; }
# The two hand-written amendments in the fixtures carry no check_sha256.
for id in d-fixture-amended d-fixture-badamend; do
  grep -q "^L-D8 $id: .*\[warning\]" "$RESULTS_DIR/S6c-lint.out" || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6c L-D8 $id missing"; }
done
grep -q "^lint: 1 finding(s), 4 warning(s), 1 info(s)$" "$RESULTS_DIR/S6c-lint.out" || { S6_OK=0; S6_DETAIL="$S6_DETAIL 6c summary: $(tail -1 "$RESULTS_DIR/S6c-lint.out")"; }

if [ "$S6_OK" = "1" ]; then STATUS_S6="PASS"; else STATUS_S6="FAIL"; FAIL_ANY=1; fi
python3 - "$RESULTS_DIR/S6.json" "$STATUS_S6" "$S6_DETAIL" <<'PY'
import json, sys
out, status, detail = sys.argv[1:4]
json.dump({"status": status, "detail": detail}, open(out, "w"), indent=2, sort_keys=True)
PY
log "S6: $STATUS_S6 $S6_DETAIL"

# ================================================================= S7 -- amend-check ==
log "S7: amend-check refuses a non-path change; accepts a path-only fix; confirm --run executes it"
S7_OK=1; S7_DETAIL=""
S7_ROOT="$TMP_ROOT/s7-efforts"; mkdir -p "$S7_ROOT"
S7_CFG="$TMP_ROOT/s7-dispatch.json"; mk_cfg "$S7_CFG" "$S7_ROOT"
export DISPATCHCTL_CONFIG="$S7_CFG"

# Build a record shaped like one sealed BEFORE the dead-path refusal existed: dispatch and
# seal cleanly (so seal's own refusal does not fire), THEN hand-edit the now-sealed
# acceptance_check.command to carry a dead path.
"$DCTL" dispatch --slug 7fix --kind generic --mode A --model sonnet --agent worker-sonnet \
  --issue "SMOKE#7" --check-cmd "true" --expect '{"exit":0}' --root "$S7_ROOT" >/dev/null
F7="$S7_ROOT"/*-7fix; F7="$(echo $F7)"
ID7="$(get_id "$F7")"
FOLDER7="$(basename "$F7")"
"$DCTL" seal "$ID7" >/dev/null
mkdir -p "$S7_ROOT/20200101-wrongfolder/artifacts" "$F7/artifacts"
echo hi > "$S7_ROOT/20200101-wrongfolder/artifacts/x.txt"
echo hi > "$F7/artifacts/x.txt"
python3 - "$F7/DISPATCH.json" "$S7_ROOT" <<'PY'
import json, sys
p, root = sys.argv[1], sys.argv[2]
r = json.load(open(p))
r["acceptance_check"]["command"] = f"cat {root}/20200101-wrongfolder/artifacts/x.txt"
json.dump(r, open(p, "w"), indent=1, sort_keys=True)
PY

# 7a: same token count, a NON-path token changes (cat -> grep) -- refused.
"$DCTL" amend-check "$ID7" --command "grep $S7_ROOT/$FOLDER7/artifacts/x.txt" \
  --reason "wrong on purpose" >"$RESULTS_DIR/S7a-amend.out" 2>"$RESULTS_DIR/S7a-amend.err"
S7A_RC=$?
[ $S7A_RC -eq 2 ] || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7a rc=$S7A_RC want 2"; }
grep -q "E-AMEND-CHANGES-MORE-THAN-PATH" "$RESULTS_DIR/S7a-amend.err" || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7a message missing E-AMEND-CHANGES-MORE-THAN-PATH"; }
python3 -c "import json;assert 'acceptance_check_amended' not in json.load(open('$F7/DISPATCH.json'))" \
  || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7a wrote acceptance_check_amended despite refusal"; }

# 7b: path-only fix -- accepted.
"$DCTL" amend-check "$ID7" --command "cat $S7_ROOT/$FOLDER7/artifacts/x.txt" \
  --reason "corrected the folder date" >"$RESULTS_DIR/S7b-amend.out" 2>&1
S7B_RC=$?
[ $S7B_RC -eq 0 ] || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7b rc=$S7B_RC want 0: $(cat "$RESULTS_DIR/S7b-amend.out")"; }
AMENDED_CMD="$(python3 -c "import json;print(json.load(open('$F7/DISPATCH.json'))['acceptance_check_amended']['command'])" 2>/dev/null)"
[ "$AMENDED_CMD" = "cat $S7_ROOT/$FOLDER7/artifacts/x.txt" ] || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7b amended command mismatch: '$AMENDED_CMD'"; }
AMENDED_EXPECT="$(python3 -c "import json;print(json.load(open('$F7/DISPATCH.json'))['acceptance_check_amended']['expect'])" 2>/dev/null)"
SEALED_EXPECT="$(python3 -c "import json;print(json.load(open('$F7/DISPATCH.json'))['acceptance_check']['expect'])" 2>/dev/null)"
[ "$AMENDED_EXPECT" = "$SEALED_EXPECT" ] || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7b expect not copied unchanged: '$AMENDED_EXPECT' vs sealed '$SEALED_EXPECT'"; }

# 7c: confirm --run executes the amendment, not the still-dead sealed command.
BH7="$(python3 -c "import json;print(json.load(open('$F7/DISPATCH.json'))['brief_sha256'])")"
write_return "$F7" "$ID7" "$BH7" "done"
"$DCTL" confirm "$ID7" --run >"$RESULTS_DIR/S7c-confirm.out" 2>&1
S7C_RC=$?
[ $S7C_RC -eq 0 ] || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7c confirm rc=$S7C_RC: $(cat "$RESULTS_DIR/S7c-confirm.out")"; }
grep -q "matched=True" "$RESULTS_DIR/S7c-confirm.out" || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7c not matched -- amendment not used: $(cat "$RESULTS_DIR/S7c-confirm.out")"; }
grep -q "confirmed $ID7 (amended)" "$RESULTS_DIR/S7c-confirm.out" || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7c 'confirmed ... (amended)' line missing"; }
AR_AMENDED="$(python3 -c "import json;print(json.load(open('$F7/DISPATCH.json'))['acceptance_result']['amended'])" 2>/dev/null)"
[ "$AR_AMENDED" = "True" ] || { S7_OK=0; S7_DETAIL="$S7_DETAIL 7c acceptance_result.amended='$AR_AMENDED' want True"; }

if [ "$S7_OK" = "1" ]; then STATUS_S7="PASS"; else STATUS_S7="FAIL"; FAIL_ANY=1; fi
python3 - "$RESULTS_DIR/S7.json" "$STATUS_S7" "$S7_DETAIL" <<'PY'
import json, sys
out, status, detail = sys.argv[1:4]
json.dump({"status": status, "detail": detail}, open(out, "w"), indent=2, sort_keys=True)
PY
log "S7: $STATUS_S7 $S7_DETAIL"
unset DISPATCHCTL_CONFIG

# =========================================================================== SUMMARY ==
cat > "$RESULTS_DIR/SUMMARY.md" <<EOF
# dispatchctl smoke -- $TS

| Step | Status |
|---|---|
| S1 dispatch+seal / drafted-then-lint-clean | $STATUS_S1 |
| S2 list over every derived state | $STATUS_S2 |
| S3 confirm (pass / bad hash / failing check) | $STATUS_S3 |
| S4 validate (refuses unconfirmed / writes on confirmed) | $STATUS_S4 |
| S5 list over the synthetic records (read-only) | $STATUS_S5 |
| S6 dead effort-path refusal (seal refuse/accept + lint warning) | $STATUS_S6 |
| S7 amend-check (refuse non-path / accept path-only / confirm --run) | $STATUS_S7 |

## S1 detail
$S1_DETAIL

## S2 detail
$S2_DETAIL

## S3 detail
$S3_DETAIL

## S4 detail
$S4_DETAIL

## S5 detail
$S5_DETAIL

## S6 detail
$S6_DETAIL

## S7 detail
$S7_DETAIL


Throwaway effort roots under \`mktemp -d\`, own \`DISPATCHCTL_CONFIG\` per step, removed on exit.
EOF

log "SUMMARY written to $RESULTS_DIR/SUMMARY.md"

if [ "$FAIL_ANY" = "0" ]; then
  exit 0
else
  exit 1
fi
