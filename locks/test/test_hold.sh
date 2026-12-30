#!/usr/bin/env bash
# Test of ../hold, on Linux and macOS. Everything happens in a scratch folder with a
# scratch HOME and scratch lock roots; no real ledger or configuration is read.
#
#   bash test_hold.sh                       test ../hold
#   HOLD_UNDER_TEST=<file> bash test_hold.sh   the same cases against another script
#
# Needs bash (3.2 or later), git and python3. Exit 0 only if every case passes.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
H="${HOLD_UNDER_TEST:-$HERE/../hold}"
NAIVE="$HERE/hold-naive"
EXAMPLES="$HERE/../examples"
REPS="${REPS:-20}"

T="$(mktemp -d)" || exit 2
T="$(cd "$T" && pwd -P)"
trap 'chmod -R u+rwx "$T" 2>/dev/null; rm -rf "$T"' EXIT
# also any other *HOLD_ROOT variable, so a different script under test cannot reach a real ledger
for v in $(env | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*HOLD_ROOT\)=.*/\1/p'); do unset "$v"; done
unset FOREMAN_LOCKS_CONFIG FOREMAN_CONFIG_DIR XDG_CONFIG_HOME GIT_DIR GIT_WORK_TREE
export HOME="$T/home" GIT_CEILING_DIRECTORIES="$T" GIT_CONFIG_NOSYSTEM=1
mkdir -p "$HOME" "$T/cwd" || exit 2
cd "$T/cwd" || exit 2

pass=0; fail=0
ok()  { pass=$((pass+1)); echo "  ok   $1"; }
bad() { fail=$((fail+1)); echo "  FAIL $1"; }
eq()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1: got '$2', want '$3'"; fi; }
has() { case "$2" in *"$3"*) ok "$1" ;; *) bad "$1: '$3' not in '$2'" ;; esac; }
hasnot() { case "$2" in *"$3"*) bad "$1: '$3' in '$2'" ;; *) ok "$1" ;; esac; }
run() { OUT="$(bash "$H" "$@" 2>&1)"; RC=$?; }                    # current environment
on()  { local r="$1"; shift; OUT="$(FOREMAN_HOLD_ROOT="$r" bash "$H" "$@" 2>&1)"; RC=$?; }
files() { find "$1" 2>/dev/null | LC_ALL=C sort; }
meta() { python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1/meta.json" "$2" 2>/dev/null; }
seed_expired() { # root
  mkdir -p "$1/repo~src~parser"
  echo '{"key":"repo:src:parser","holder":"old","intent":"gone","acquired_at":"2000-01-01T00:00:00Z","lease_expires_at":"2000-01-01T01:00:00Z","renewals":0}' \
    > "$1/repo~src~parser/meta.json"
}
seconds_left() { python3 -I -c '
import datetime,sys
e=datetime.datetime.strptime(sys.argv[1],"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
print(int((e-datetime.datetime.now(datetime.timezone.utc)).total_seconds()))' "$1" 2>/dev/null || echo -1; }
near() { local s; s="$(seconds_left "$2")"; if [ "$s" -gt $(($3*60-90)) ] && [ "$s" -le $(($3*60+5)) ]; then ok "$1"; else bad "$1: $s s left, want about $3 min"; fi; }

echo "verbs"
L="$T/ledger"; mkdir "$L"; K=repo:src:parser; D="$L/repo~src~parser"
on "$L" check $K;                       eq "check a free key: exit" "$RC" 0; eq "check a free key: text" "$OUT" "FREE $K"
on "$L" list;                           eq "list an empty ledger" "$OUT" "(no holds)"
on "$L" acquire $K one "first intent";  eq "acquire a free key: exit" "$RC" 0; has "acquire a free key: text" "$OUT" "ACQUIRED $K by one until "
near "default lease is 60 minutes" "$(meta "$D" lease_expires_at)" 60
on "$L" acquire $K two "second";        eq "second holder: exit" "$RC" 1; has "second holder: CONFLICT" "$OUT" "CONFLICT $K is held by 'one'"
eq "first holder unchanged" "$(meta "$D" holder)" one
on "$L" check $K;                       eq "check a held key: exit" "$RC" 1; has "check a held key: text" "$OUT" "HELD $K by 'one'"
on "$L" list;                           has "list shows the live hold" "$OUT" "LIVE $K by 'one'"
on "$L" renew $K one 480;               eq "renew as holder: exit" "$RC" 0; has "renew as holder: text" "$OUT" "RENEWED $K by one until "
near "renewed lease is the one asked" "$(meta "$D" lease_expires_at)" 480
eq "renewals counted" "$(meta "$D" renewals)" 1
on "$L" renew $K two;                   eq "renew as another: exit" "$RC" 1; has "renew as another: REFUSED" "$OUT" "REFUSED"
on "$L" release $K two;                 eq "release as another: exit" "$RC" 1; has "release as another: REFUSED" "$OUT" "REFUSED"
eq "the hold remains" "$(meta "$D" holder)" one
on "$L" release $K one;                 eq "release as holder: exit" "$RC" 0; eq "release as holder: text" "$OUT" "RELEASED $K by one"
on "$L" check $K;                       eq "the key is free again" "$OUT" "FREE $K"
on "$L" renew $K one;                   eq "renew a free key: exit" "$RC" 1; eq "renew a free key: text" "$OUT" "NOT-HELD $K"
seed_expired "$L"
on "$L" check $K;                       eq "check an expired key: exit" "$RC" 0; has "check an expired key: text" "$OUT" "EXPIRED $K"
on "$L" acquire $K new "takes over";    eq "acquire an expired key: exit" "$RC" 0; has "acquire an expired key: text" "$OUT" "ACQUIRED $K by new"
eq "one RECLAIM.log line" "$(grep -c RECLAIM "$L/RECLAIM.log" 2>/dev/null)" 1

echo "an expired hold with a reclaim mutex that another process made: never removed by acquire"
for age in fresh old; do
  L="$T/mutex-$age"; seed_expired "$L"; MX="$L/.reclaim.repo~src~parser"; mkdir "$MX"
  [ "$age" = old ] && touch -t 200001010000 "$MX"
  on "$L" acquire repo:src:parser new "takes over"; eq "$age reclaim mutex: exit" "$RC" 1
  has "$age reclaim mutex: CONFLICT" "$OUT" "CONFLICT repo:src:parser: the hold expired, but a reclaim is in progress"
  has "$age reclaim mutex: names the folder" "$OUT" "($MX)"
  if [ -d "$MX" ]; then ok "$age reclaim mutex is kept"; else bad "$age reclaim mutex was removed"; fi
  eq "$age reclaim mutex: the expired hold is kept" "$(meta "$L/repo~src~parser" holder)" old
  rmdir "$MX"
  on "$L" acquire repo:src:parser new "takes over"; eq "$age reclaim mutex removed by hand: exit" "$RC" 0
  has "$age reclaim mutex removed by hand: ACQUIRED" "$OUT" "ACQUIRED repo:src:parser by new"
done
for badkey in "single" "a:b c" "a:b/c" 'a:~b' "a:b:c:d:e:f"; do
  on "$L" acquire "$badkey" h i;        eq "bad key '$badkey': exit" "$RC" 2
done

echo "a key that starts with a dot: refused, so no key can name the mutex of another"
L="$T/dot"; mkdir "$L"; on "$L" acquire repo:src A "a's work"; before="$(files "$L")"
dot_refused() { # verb key
  case $1 in acquire) on "$L" acquire "$2" X "x's work" ;; check) on "$L" check "$2" ;; *) on "$L" $1 "$2" X ;; esac
  eq "'$2', $1: exit" "$RC" 2
  has "'$2', $1: message" "$OUT" "bad key: $2 (a key must not start with a dot)"
}
for badkey in .reclaim.repo:src .hidden:key; do dot_refused acquire "$badkey"; done
# before the other verbs: on a script that accepts the key, X now holds the folder of A's mutex
on "$L" renew repo:src A;          eq "renew after the refused acquire: exit" "$RC" 0
for badkey in .reclaim.repo:src .hidden:key; do
  for verb in renew release check; do dot_refused $verb "$badkey"; done
done
eq "keys with a leading dot: nothing created" "$(files "$L")" "$before"
on "$L" release repo:src A;        eq "release after the refused acquire: exit" "$RC" 0
on "$L" acquire repo:.hidden h i;  eq "a dot after the first character is accepted" "$RC" 0

echo "a key of more than 200 characters is refused, so every key that is taken can be released"
L="$T/long"; mkdir "$L"
k200="a:$(printf '%0198d' 0)"; k201="${k200}0"
eq "the long keys have 200 and 201 characters" "${#k200} ${#k201}" "200 201"
on "$L" acquire "$k200" h i; eq "200 characters, acquire: exit" "$RC" 0
on "$L" renew "$k200" h;     eq "200 characters, renew: exit" "$RC" 0
on "$L" check "$k200";       eq "200 characters, check: exit" "$RC" 1
on "$L" release "$k200" h;   eq "200 characters, release: exit" "$RC" 0
before="$(files "$L")"
for verb in acquire renew release check; do
  case $verb in acquire) on "$L" acquire "$k201" h i ;; check) on "$L" check "$k201" ;; *) on "$L" $verb "$k201" h ;; esac
  eq "201 characters, $verb: exit" "$RC" 2
  has "201 characters, $verb: message" "$OUT" "bad key: a key is at most 200 characters, this one has 201"
done
eq "201 characters: nothing created" "$(files "$L")" "$before"

echo "newlines: the whole value is tested, not line by line"
L="$T/newline/a/ledger"; mkdir -p "$L"; before="$(files "$T/newline")"
NL=$'\n'; CR=$'\r'
# the second line has a later ../ part that would leave the ledger
on "$L" acquire "a:b${NL}Z/../../escaped" h i; eq "key with a newline and ../: exit" "$RC" 2
has "key with a newline and ../: message" "$OUT" "bad key"
eq "key with a newline and ../: nothing created" "$(files "$T/newline")" "$before"
for badkey in "a:b${NL}" "${NL}a:b" "a:b${NL}c:d" "a:b${CR}"; do
  for verb in acquire renew release check; do
    case $verb in acquire) on "$L" acquire "$badkey" h i ;; check) on "$L" check "$badkey" ;; *) on "$L" $verb "$badkey" h ;; esac
    eq "newline in a key, $verb: exit" "$RC" 2
  done
done
for bad_value in "w${NL}LIVE x:y by 'z'" "w${CR}x" "w${NL}"; do
  on "$L" acquire repo:src:x "$bad_value" i; eq "holder with a newline, acquire: exit" "$RC" 2
  has "holder with a newline, acquire: message" "$OUT" "bad holder"
  on "$L" acquire repo:src:x h "$bad_value"; eq "intent with a newline, acquire: exit" "$RC" 2
  has "intent with a newline, acquire: message" "$OUT" "bad intent"
done
eq "refused holders and intents: nothing created" "$(files "$T/newline")" "$before"
on "$L" acquire repo:src:x h "an intent with spaces"; eq "a plain intent is accepted" "$RC" 0
for verb in renew release; do
  on "$L" $verb repo:src:x "h${NL}"; eq "holder with a newline, $verb: exit" "$RC" 2
  has "holder with a newline, $verb: message" "$OUT" "bad holder"
done
eq "the hold is unchanged" "$(meta "$L/repo~src~x" renewals)" 0
for goodkey in a:b repo:file:README.md host:service:web-01 A_1:b.c:d-e:f:g; do
  on "$L" acquire "$goodkey" h i; eq "valid key '$goodkey' still works" "$RC" 0
done

echo "a hold folder with no readable meta.json: a conflict, never reclaimed"
L="$T/nometa"; mkdir -p "$L/repo~src~x"; before="$(files "$L")"
on "$L" acquire repo:src:x h i;         eq "no meta.json: exit" "$RC" 1
has "no meta.json: CONFLICT" "$OUT" "CONFLICT repo:src:x: a hold directory exists with no readable meta.json; not reclaimed."
eq "no meta.json: folder left as it was" "$(files "$L")" "$before"
: >"$L/repo~src~x/meta.json"; before="$(files "$L")"
on "$L" acquire repo:src:x h i;         eq "empty meta.json, acquire: exit" "$RC" 1
has "empty meta.json, acquire: CONFLICT" "$OUT" "no readable meta.json; not reclaimed."
eq "empty meta.json, acquire: folder left as it was" "$(files "$L")" "$before"
if [ -s "$L/repo~src~x/meta.json" ]; then bad "empty meta.json was written"; else ok "empty meta.json stays empty"; fi

echo "leases"
L="$T/lease"; mkdir "$L"
for lease in 0 -1 abc 1.5 +5 " 5" 525601 99999999999999999999; do
  on "$L" acquire repo:src:x h i "$lease"; eq "lease '$lease' refused: exit" "$RC" 2
  eq "lease '$lease' refused: no hold written" "$(files "$L")" "$L"
done
on "$L" acquire repo:src:x h i 2880;    eq "a two day lease is accepted" "$RC" 0
on "$L" renew repo:src:x h abc;         eq "renew with a bad lease: exit" "$RC" 2
near "renew with a bad lease: hold unchanged" "$(meta "$L/repo~src~x" lease_expires_at)" 2880

race() { # script kind(free|expired) reps ; sets WINNERS LINES (one number per repetition)
  local script="$1" kind="$2" reps="$3" n i d pids
  WINNERS=""; LINES_=""
  for n in $(seq 1 "$reps"); do
    d="$(mktemp -d "$T/race.XXXXXX")"; mkdir "$d/ledger" "$d/out"
    [ "$kind" = free ] || seed_expired "$d/ledger"
    pids=""
    for i in 1 2 3 4 5 6 7 8; do
      ( : >"$d/ready.$i"
        while [ ! -e "$d/go" ]; do sleep 0.01; done
        FOREMAN_HOLD_ROOT="$d/ledger" bash "$script" acquire repo:src:parser "w$i" race 5 >"$d/out/$i" 2>&1 ) &
      pids="$pids $!"
    done
    while [ "$(ls "$d" | grep -c '^ready\.')" -lt 8 ]; do sleep 0.01; done
    : >"$d/go"
    wait $pids
    WINNERS="$WINNERS$(grep -l '^ACQUIRED' "$d"/out/* 2>/dev/null | wc -l | tr -d ' ') "
    LINES_="$LINES_$(cat "$d/ledger/RECLAIM.log" 2>/dev/null | wc -l | tr -d ' ') "
    rm -rf "$d"
  done
}
all() { local n="$1" i out=""; for i in $(seq 1 "$2"); do out="$out$n "; done; printf '%s' "$out"; }

echo "race: eight processes at a barrier, $REPS repetitions"
race "$H" free "$REPS"
eq "free key: exactly one ACQUIRED each time" "$WINNERS" "$(all 1 "$REPS")"
race "$H" expired "$REPS"
eq "expired key: exactly one ACQUIRED each time" "$WINNERS" "$(all 1 "$REPS")"
eq "expired key: exactly one RECLAIM.log line each time" "$LINES_" "$(all 1 "$REPS")"

echo "negative control: the same race against hold-naive must find a race"
race "$NAIVE" free 10
echo "       hold-naive winners per repetition: $WINNERS"
if printf '%s' "$WINNERS" | tr ' ' '\n' | grep -Eq '^([2-9]|[1-9][0-9]+)$'; then
  ok "more than one winner in at least one repetition"
else
  bad "the race test cannot see a race, so it proves nothing"
fi

echo "renew and release take the mutex of the key"
L="$T/held-mutex"; mkdir "$L"; on "$L" acquire repo:src:x A "a's work"; MX="$L/.reclaim.repo~src~x"
before="$(cat "$L/repo~src~x/meta.json")"; mkdir "$MX"   # as a reclaim that is in progress holds it
for verb in renew release; do
  on "$L" $verb repo:src:x A;     eq "$verb while the mutex is held: exit" "$RC" 1
  has "$verb while the mutex is held: CONFLICT" "$OUT" "CONFLICT repo:src:x:"
  has "$verb while the mutex is held: names the folder" "$OUT" "($MX)"
  eq "$verb while the mutex is held: hold unchanged" "$(cat "$L/repo~src~x/meta.json" 2>/dev/null)" "$before"
  if [ -d "$MX" ]; then ok "$verb keeps a mutex it did not make"; else bad "$verb removed a mutex it did not make"; fi
done
( sleep 1; rmdir "$MX" ) & waiter=$!
on "$L" renew repo:src:x A;       eq "renew waits for a mutex that goes: exit" "$RC" 0
wait $waiter
eq "renew waits for the mutex: renewed once" "$(meta "$L/repo~src~x" renewals)" 1
if [ -e "$MX" ]; then bad "renew left its mutex"; else ok "renew leaves no mutex"; fi
on "$L" release repo:src:x A;     eq "release after that: exit" "$RC" 0
if [ -e "$MX" ]; then bad "release left its mutex"; else ok "release leaves no mutex"; fi

echo "a release that cannot move the hold is an error"
L="$T/mvfail"; mkdir "$L" "$T/mvbin"; on "$L" acquire repo:src:x A i
printf '#!/bin/sh\nexit 1\n' >"$T/mvbin/mv"; chmod +x "$T/mvbin/mv"
OUT="$(PATH="$T/mvbin:$PATH" FOREMAN_HOLD_ROOT="$L" bash "$H" release repo:src:x A 2>&1)"; RC=$?
eq "failed mv: exit" "$RC" 2; hasnot "failed mv: not RELEASED" "$OUT" RELEASED
has "failed mv: says so" "$OUT" "cannot release repo:src:x"
eq "failed mv: the hold remains" "$(meta "$L/repo~src~x" holder)" A
if [ -e "$L/.reclaim.repo~src~x" ]; then bad "failed mv left a mutex"; else ok "failed mv leaves no mutex"; fi

echo "a hold that cannot be written is not reported as taken or renewed"
L="$T/nowrite"; mkdir "$L" "$T/failbin"; on "$L" acquire repo:src:x A i
printf '#!/bin/sh\ncase "$*" in *os.replace*meta.json*) exit 1 ;; esac\nexec "%s" "$@"\n' "$(command -v python3)" >"$T/failbin/python3"
chmod +x "$T/failbin/python3"
before="$(cat "$L/repo~src~x/meta.json")"
OUT="$(PATH="$T/failbin:$PATH" FOREMAN_HOLD_ROOT="$L" bash "$H" renew repo:src:x A 2>&1)"; RC=$?
eq "failed write, renew: exit" "$RC" 2; hasnot "failed write, renew: not RENEWED" "$OUT" RENEWED
eq "failed write, renew: hold unchanged" "$(cat "$L/repo~src~x/meta.json")" "$before"
OUT="$(PATH="$T/failbin:$PATH" FOREMAN_HOLD_ROOT="$L" bash "$H" acquire repo:src:y A i 2>&1)"; RC=$?
eq "failed write, acquire: exit" "$RC" 2; hasnot "failed write, acquire: not ACQUIRED" "$OUT" ACQUIRED
if [ -e "$L/repo~src~y" ]; then bad "failed write, acquire left a hold folder"; else ok "failed write, acquire leaves no hold folder"; fi

# A python3 that stops just before meta.json is written, until a file named go appears.
mkdir "$T/pybin"; REALPY="$(command -v python3)"
cat >"$T/pybin/python3" <<STUB
#!/usr/bin/env bash
if [ -n "\${PAUSE_DIR:-}" ]; then
  case "\$*" in *os.replace*meta.json*)
    : >"\$PAUSE_DIR/paused"; i=0
    while [ ! -e "\$PAUSE_DIR/go" ] && [ \$i -lt 300 ]; do sleep 0.1; i=\$((i+1)); done ;;
  esac
fi
exec "$REALPY" "\$@"
STUB
chmod +x "$T/pybin/python3"
# A signal that is ignored when a process starts stays ignored in its children, and bash
# cannot trap it. This suite can start that way (nohup, or a background job of a script,
# which ignores INT), so the renew under test is started with the signals set to default.
DEFSIG='import os,signal,sys
for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT, signal.SIGPIPE): signal.signal(s, signal.SIG_DFL)
os.execvp(sys.argv[1], sys.argv[1:])'
paused_renew() { # root pause_dir ; sets RPID
  mkdir "$2"
  PATH="$T/pybin:$PATH" PAUSE_DIR="$2" FOREMAN_HOLD_ROOT="$1" \
    "$REALPY" -I -c "$DEFSIG" bash "$H" renew repo:src:x A >"$2/out" 2>&1 &
  RPID=$!
  local i=0; while [ ! -e "$2/paused" ] && [ $i -lt 300 ]; do sleep 0.1; i=$((i+1)); done
}

echo "a release and an acquire in the middle of a renew"
L="$T/overlap"; mkdir "$L"; on "$L" acquire repo:src:x A "a's work"
paused_renew "$L" "$T/pause1"
( FOREMAN_HOLD_ROOT="$L" bash "$H" release repo:src:x A >"$T/pause1/rel" 2>&1
  FOREMAN_HOLD_ROOT="$L" bash "$H" acquire repo:src:x B "b's work" >"$T/pause1/b" 2>&1 ) & other=$!
sleep 1.5; : >"$T/pause1/go"; wait $RPID; wait $other
has "overlap: A's renew finished first" "$(cat "$T/pause1/out")" "RENEWED repo:src:x by A"
has "overlap: B acquired" "$(cat "$T/pause1/b")" "ACQUIRED repo:src:x by B"
eq "overlap: the hold names B" "$(meta "$L/repo~src~x" holder)" B

echo "a signal during the write of a renew is ignored: the renew finishes and removes its mutex"
L="$T/sig"; mkdir "$L"; on "$L" acquire repo:src:x A i; n=0
for sig in INT TERM HUP QUIT; do
  n=$((n+1))
  paused_renew "$L" "$T/sig$n"
  if [ -d "$L/.reclaim.repo~src~x" ]; then ok "$sig: the mutex is held during a renew"; else bad "$sig: no mutex during a renew"; fi
  kill -$sig "$RPID"
  : >"$T/sig$n/go"; wait "$RPID" 2>/dev/null; rc=$?
  eq "$sig: exit" "$rc" 0
  has "$sig: the holder is told" "$(cat "$T/sig$n/out")" "RENEWED repo:src:x by A until "
  if [ -e "$L/.reclaim.repo~src~x" ]; then bad "$sig: the mutex was left"; rmdir "$L/.reclaim.repo~src~x"; else ok "$sig: the mutex is removed"; fi
done

echo "a signal while mkdir makes a mutex: no mutex is left"
# A mkdir that waits after it has made a mutex, so that the signal arrives while bash waits for it.
mkdir "$T/slowbin"; REALMKDIR="$(command -v mkdir)"
cat >"$T/slowbin/mkdir" <<STUB
#!/usr/bin/env bash
"$REALMKDIR" "\$@"; rc=\$?
case "\$*" in *.reclaim.*) : >"\$SLOW_FLAG"; sleep 1 ;; esac
exit \$rc
STUB
chmod +x "$T/slowbin/mkdir"
slow_signal() { # signal root verb args... (sets RC and OUT)
  local sig="$1" r="$2" i=0 p; shift 2
  rm -f "$r.made"
  PATH="$T/slowbin:$PATH" SLOW_FLAG="$r.made" FOREMAN_HOLD_ROOT="$r" \
    "$REALPY" -I -c "$DEFSIG" bash "$H" "$@" >"$r.out" 2>&1 &
  p=$!
  while [ ! -e "$r.made" ] && [ $i -lt 300 ]; do sleep 0.1; i=$((i+1)); done
  kill -$sig $p; wait $p 2>/dev/null; RC=$?; OUT="$(cat "$r.out")"
}
for sig in INT TERM HUP QUIT; do
  L="$T/slow-renew-$sig"; mkdir "$L"; on "$L" acquire repo:src:x A i
  slow_signal $sig "$L" renew repo:src:x A
  eq "$sig in the mkdir of renew: the command finishes" "$RC" 0
  if [ -e "$L/.reclaim.repo~src~x" ]; then bad "$sig in the mkdir of renew: the mutex was left"; else ok "$sig in the mkdir of renew: no mutex is left"; fi
  on "$L" renew repo:src:x A; eq "$sig in the mkdir of renew: the next renew works" "$RC" 0
  L="$T/slow-reclaim-$sig"; seed_expired "$L"
  slow_signal $sig "$L" acquire repo:src:parser new "takes over"
  eq "$sig in the mkdir of a reclaim: the command finishes" "$RC" 0
  if [ -e "$L/.reclaim.repo~src~parser" ]; then bad "$sig in the mkdir of a reclaim: the mutex was left"; else ok "$sig in the mkdir of a reclaim: no mutex is left"; fi
  on "$L" renew repo:src:parser new; eq "$sig in the mkdir of a reclaim: the next renew works" "$RC" 0
done

echo "a signal while acquire makes a hold: no hold folder without meta.json is left"
# Stubs that wait at one step of an acquire: the mkdir of the hold folder, the expiry (plus) and
# the write of meta.json. The signal goes to the process group, as a terminal sends it.
mkdir "$T/holdbin"
cat >"$T/holdbin/mkdir" <<STUB
#!/usr/bin/env bash
"$REALMKDIR" "\$@"; rc=\$?
if [ "\${SLOW_AT:-}" = mkdir ]; then case "\$*" in *.reclaim.*) ;; *repo~src~*) [ \$rc != 0 ] || { : >"\$SLOW_FLAG"; sleep 1; } ;; esac; fi
exit \$rc
STUB
cat >"$T/holdbin/python3" <<STUB
#!/usr/bin/env bash
case "\${SLOW_AT:-}|\$*" in
  plus\|*timedelta*|write\|*os.replace*meta.json*) : >"\$SLOW_FLAG"; sleep 1 ;;
  # the read for the ACQUIRED line: the only read of this expiry in a hold that is not the old one
  told\|*json.load*lease_expires_at) grep -q 2000-01-01 "\${@:\$#-1:1}" || { : >"\$SLOW_FLAG"; sleep 1; } ;;
esac
exec "$REALPY" "\$@"
STUB
REALSLEEP="$(command -v sleep)"
cat >"$T/holdbin/sleep" <<STUB
#!/usr/bin/env bash
[ "\${SLOW_AT:-}" != wait ] || : >"\$SLOW_FLAG"
exec "$REALSLEEP" "\$@"
STUB
chmod +x "$T/holdbin/mkdir" "$T/holdbin/python3" "$T/holdbin/sleep"
group_signal() { # signal step root verb args... (sets RC and OUT)
  local sig="$1" at="$2" r="$3" i=0 p; shift 3
  rm -f "$r.made"
  PATH="$T/holdbin:$PATH" SLOW_AT="$at" SLOW_FLAG="$r.made" FOREMAN_HOLD_ROOT="$r" \
    "$REALPY" -I -c "import os; os.setpgrp()
$DEFSIG" bash "$H" "$@" >"$r.out" 2>&1 &
  p=$!
  while [ ! -e "$r.made" ] && [ $i -lt 300 ]; do sleep 0.1; i=$((i+1)); done
  [ -e "$r.made" ] || bad "$sig at $at: the step was never reached"
  kill -$sig -- -$p; wait $p 2>/dev/null; RC=$?; OUT="$(cat "$r.out")"
}
whole() { # label root key~slug holder: the hold is complete, or there is no hold folder
  if [ ! -e "$2/$3" ]; then ok "$1: no hold folder"; else eq "$1: the hold folder has its meta.json" "$(meta "$2/$3" holder)" "$4"; fi
}
ulimit -c 0 2>/dev/null
for sig in INT TERM HUP QUIT; do
  for at in mkdir plus write told; do
    L="$T/g-acquire-$sig-$at"; mkdir "$L"
    group_signal $sig $at "$L" acquire repo:src:x A i
    eq "$sig at $at of acquire: the command finishes" "$RC" 0
    has "$sig at $at of acquire: the holder is told" "$OUT" "ACQUIRED repo:src:x by A until "
    whole "$sig at $at of acquire" "$L" repo~src~x A
    on "$L" release repo:src:x A; eq "$sig at $at of acquire: the holder can release" "$RC" 0
    L="$T/g-reclaim-$sig-$at"; seed_expired "$L"
    group_signal $sig $at "$L" acquire repo:src:parser new "takes over"
    eq "$sig at $at after a reclaim: the command finishes" "$RC" 0
    has "$sig at $at after a reclaim: the holder is told" "$OUT" "ACQUIRED repo:src:parser by new until "
    whole "$sig at $at after a reclaim" "$L" repo~src~parser new
    on "$L" release repo:src:parser new; eq "$sig at $at after a reclaim: the holder can release" "$RC" 0
  done
  # the signals act again once the mkdir has failed: here acquire waits for a meta.json
  L="$T/g-wait-$sig"; mkdir -p "$L/repo~src~x"
  group_signal $sig wait "$L" acquire repo:src:x A i
  # bash 5 can ignore QUIT on its own, so for QUIT the exit is not tested
  [ "$sig" = QUIT ] || { if [ "$RC" -gt 1 ]; then ok "$sig while acquire waits: the command is stopped"; else bad "$sig while acquire waits: exit $RC, $OUT"; fi; }
done

echo "a renew or release that a signal stops has changed nothing; one that is past that says so"
REALMV="$(command -v mv)"
cat >"$T/holdbin/mv" <<STUB
#!/usr/bin/env bash
"$REALMV" "\$@"; rc=\$?
if [ "\${SLOW_AT:-}" = mv ]; then case "\$*" in *.released.*) : >"\$SLOW_FLAG"; sleep 1 ;; esac; fi
exit \$rc
STUB
chmod +x "$T/holdbin/mv"
nomutex() { # label root key~slug: there is no mutex folder
  if [ -e "$2/.reclaim.$3" ]; then bad "$1: the mutex was left"; else ok "$1: no mutex is left"; fi
}
for sig in INT TERM HUP QUIT; do
  L="$T/early-$sig"; mkdir "$L"; on "$L" acquire repo:src:x A i; before="$(cat "$L/repo~src~x/meta.json")"
  group_signal $sig plus "$L" renew repo:src:x A
  eq "$sig before the write of renew: exit" "$RC" 130
  hasnot "$sig before the write of renew: not RENEWED" "$OUT" RENEWED
  eq "$sig before the write of renew: hold unchanged" "$(cat "$L/repo~src~x/meta.json")" "$before"
  nomutex "$sig before the write of renew" "$L" repo~src~x
  L="$T/write-$sig"; mkdir "$L"; on "$L" acquire repo:src:x A i
  group_signal $sig write "$L" renew repo:src:x A
  eq "$sig in the write of renew: exit" "$RC" 0
  has "$sig in the write of renew: told" "$OUT" "RENEWED repo:src:x by A until "
  eq "$sig in the write of renew: renewed" "$(meta "$L/repo~src~x" renewals)" 1
  nomutex "$sig in the write of renew" "$L" repo~src~x
  L="$T/mv-$sig"; mkdir "$L"; on "$L" acquire repo:src:x A i
  group_signal $sig mv "$L" release repo:src:x A
  eq "$sig in the mv of release: exit" "$RC" 0
  has "$sig in the mv of release: told" "$OUT" "RELEASED repo:src:x by A"
  if [ -e "$L/repo~src~x" ]; then bad "$sig in the mv of release: the hold is left"; else ok "$sig in the mv of release: released"; fi
  nomutex "$sig in the mv of release" "$L" repo~src~x
done

echo "a signal at the end of renew, release or a reclaim: no mutex is left"
# A copy of the script that waits once at a named point: "entry" is the start of drop_mutex,
# "after" is just after the RENEWED or RELEASED line.
PH="$T/hold.paused"
python3 -I -c '
import re,sys
s=open(sys.argv[1]).read()
pz="pz() { if [ \"${PAUSE_AT:-}\" = \"$1\" ] && [ ! -e \"$PAUSE_FLAG\" ]; then : >\"$PAUSE_FLAG\"; sleep 1; fi; }\n"
s,a=re.subn(r"(?m)^MUTEX=\"\"$", lambda m: pz+m.group(0), s)
s,b=re.subn(r"(?m)^drop_mutex\(\) \{ ", "drop_mutex() { pz entry; ", s)
s,c=re.subn(r"(?m)^(\s*echo \"(?:RELEASED|RENEWED) .*?); exit 0", r"\1; pz after; exit 0", s)
if (a,b,c)!=(1,1,2): sys.exit("cannot add the pauses: %s" % ((a,b,c),))
open(sys.argv[2],"w").write(s)' "$H" "$PH" || bad "cannot make the paused copy"
mkdir "$T/pausebin"
cat >"$T/pausebin/mkdir" <<STUB
#!/usr/bin/env bash
"$REALMKDIR" "\$@"; rc=\$?
case "\$*" in *.reclaim.*) [ -z "\${GONE:-}" ] || rm -f "\$GONE" ;; esac
exit \$rc
STUB
cat >"$T/pausebin/python3" <<STUB
#!/usr/bin/env bash
case "\${FAIL_PLUS:-}|\$*" in 1\|*timedelta*) exit 1 ;; esac
exec "$REALPY" "\$@"
STUB
printf '#!/bin/sh\n[ -z "${FAIL_MV:-}" ] || exit 1\nexec "%s" "$@"\n' "$REALMV" >"$T/pausebin/mv"
chmod +x "$T/pausebin/mkdir" "$T/pausebin/python3" "$T/pausebin/mv"
pause_signal() { # signal point root verb args... (sets RC, OUT and MUTEX_AT, the mutex during the pause)
  local sig="$1" at="$2" r="$3" i=0 p; shift 3
  rm -f "$r.made"
  PATH="$T/pausebin:$PATH" PAUSE_AT="$at" PAUSE_FLAG="$r.made" FOREMAN_HOLD_ROOT="$r" \
    "$REALPY" -I -c "import os; os.setpgrp()
$DEFSIG" bash "$PH" "$@" >"$r.out" 2>&1 &
  p=$!
  while [ ! -e "$r.made" ] && [ $i -lt 300 ]; do sleep 0.1; i=$((i+1)); done
  [ -e "$r.made" ] || bad "$sig at $at of $1: the point was never reached"
  MUTEX_AT="$(find "$r" -maxdepth 1 -name '.reclaim.*')"
  kill -$sig -- -$p; wait $p 2>/dev/null; RC=$?; OUT="$(cat "$r.out")"
}
for sig in INT TERM HUP QUIT; do
  for at in entry after; do
    L="$T/p-release-$sig-$at"; mkdir "$L"; on "$L" acquire repo:src:x A i
    pause_signal $sig $at "$L" release repo:src:x A
    eq "$sig at $at of release: exit" "$RC" 0
    has "$sig at $at of release: told" "$OUT" "RELEASED repo:src:x by A"
    if [ -e "$L/repo~src~x" ]; then bad "$sig at $at of release: the hold is left"; else ok "$sig at $at of release: released"; fi
    nomutex "$sig at $at of release" "$L" repo~src~x
    [ $at = entry ] || eq "$sig: the mutex is gone before RELEASED is printed" "$MUTEX_AT" ""
    L="$T/p-renew-$sig-$at"; mkdir "$L"; on "$L" acquire repo:src:x A i
    pause_signal $sig $at "$L" renew repo:src:x A
    eq "$sig at $at of renew: exit" "$RC" 0
    has "$sig at $at of renew: told" "$OUT" "RENEWED repo:src:x by A until "
    eq "$sig at $at of renew: renewed" "$(meta "$L/repo~src~x" renewals)" 1
    nomutex "$sig at $at of renew" "$L" repo~src~x
    [ $at = entry ] || eq "$sig: the mutex is gone before RENEWED is printed" "$MUTEX_AT" ""
  done
  # the ways out that change nothing: the signal lands at the start of drop_mutex, which comes before
  # their line, so the command is stopped with no line
  for verb in renew release; do
    L="$T/p-refused-$sig-$verb"; mkdir "$L"; on "$L" acquire repo:src:x A i
    pause_signal $sig entry "$L" $verb repo:src:x B
    eq "$sig at a refused $verb: stopped" "$RC" 130
    nomutex "$sig at a refused $verb" "$L" repo~src~x
    eq "$sig at a refused $verb: the holder stays" "$(meta "$L/repo~src~x" holder)" A
    L="$T/p-gone-$sig-$verb"; mkdir "$L"; on "$L" acquire repo:src:x A i
    GONE="$L/repo~src~x/meta.json" pause_signal $sig entry "$L" $verb repo:src:x A
    eq "$sig when $verb finds the hold gone: stopped" "$RC" 130
    nomutex "$sig when $verb finds the hold gone" "$L" repo~src~x
  done
  L="$T/p-die-renew-$sig"; mkdir "$L"; on "$L" acquire repo:src:x A i
  FAIL_PLUS=1 pause_signal $sig entry "$L" renew repo:src:x A
  eq "$sig when renew stops with an error: stopped" "$RC" 130
  nomutex "$sig when renew stops with an error" "$L" repo~src~x
  L="$T/p-die-release-$sig"; mkdir "$L"; on "$L" acquire repo:src:x A i
  FAIL_MV=1 pause_signal $sig entry "$L" release repo:src:x A
  eq "$sig when release cannot move the hold: exit" "$RC" 2
  nomutex "$sig when release cannot move the hold" "$L" repo~src~x
  L="$T/p-reclaim-$sig"; seed_expired "$L"
  pause_signal $sig entry "$L" acquire repo:src:parser new "takes over"
  nomutex "$sig at the end of a reclaim" "$L" repo~src~parser
done

echo "a second signal while the EXIT trap starts: no mutex is left"
# A copy of the script that waits twice: just after a mutex is held, and at the start of drop_mutex
# once the first signal has been sent. The first signal goes to the process group in the first wait,
# the second one in the second wait. "-" is one signal alone.
TW="$T/hold.twice"
python3 -I -c '
import re,sys
s=open(sys.argv[1]).read()
fn="""pz_held() { [ -z "${PD:-}" ] || [ -e "$PD/held" ] || { : >"$PD/held"; sleep 1; }; }
pz_wait() { if [ -n "${QUIET:-}" ]; then (trap "" INT TERM HUP QUIT; exec sleep 1); else sleep 1; fi; }
pz_exit() { if [ -n "${PD:-}" ] && [ -e "$PD/sig1" ] && [ ! -e "$PD/leaving" ]; then : >"$PD/leaving"; pz_wait; fi; }
"""
s,a=re.subn(r"(?m)^MUTEX=\"\"$", lambda m: fn+m.group(0), s)
s,b=re.subn(r"(?m)^drop_mutex\(\) \{ ", "drop_mutex() { pz_exit; ", s)
s,c=re.subn(r"(?m)^([ \t]*)(trap \x27[^\x27\n]*exit 130\x27 INT TERM HUP QUIT)$",
            lambda m: m.group(0)+"\n"+m.group(1)+"[ -z \"$MUTEX\" ] || pz_held", s)
if (a,b,c)!=(1,1,3): sys.exit("cannot add the pauses: %s" % ((a,b,c),))
open(sys.argv[2],"w").write(s)' "$H" "$TW" || bad "cannot make the copy with two pauses"
mkdir "$T/twice"
OUT="$("$REALPY" -I -c '
import json,os,shutil,signal,subprocess,sys,time
hold,paused,base=sys.argv[1:4]
def default():
    for s in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP,signal.SIGQUIT,signal.SIGPIPE): signal.signal(s,signal.SIG_DFL)
def wait_for(path,p):
    end=time.time()+30
    while not os.path.exists(path) and p.poll() is None and time.time()<end: time.sleep(0.02)
    return os.path.exists(path)
pairs=[("HUP","HUP"),("HUP","TERM"),("TERM","TERM"),("INT","INT"),("QUIT","HUP")]
singles=[(s,"-") for s in ("INT","TERM","HUP","QUIT")]
n=0
for verb in ("renew","release","reclaim"):
    for first,second in pairs+singles:
        n+=1
        root=os.path.join(base,"root%d" % n); pd=os.path.join(base,"pd%d" % n); os.makedirs(root); os.makedirs(pd)
        env=dict(os.environ,FOREMAN_HOLD_ROOT=root)
        if verb=="reclaim":
            key,slug="repo:src:parser","repo~src~parser"; os.makedirs(os.path.join(root,slug))
            with open(os.path.join(root,slug,"meta.json"),"w") as f:
                json.dump(dict(key=key,holder="old",intent="gone",acquired_at="2000-01-01T00:00:00Z",
                               lease_expires_at="2000-01-01T01:00:00Z",renewals=0),f)
            args=["acquire",key,"new","takes over"]
        else:
            key,slug="repo:src:x","repo~src~x"
            subprocess.run(["bash",hold,"acquire",key,"A","i"],env=env,stdout=subprocess.PIPE,check=True)
            args=[verb,key,"A"]
        p=subprocess.Popen(["bash",paused]+args,env=dict(env,PD=pd),stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT,preexec_fn=default,start_new_session=True)
        reached=wait_for(os.path.join(pd,"held"),p)
        open(os.path.join(pd,"sig1"),"w").close()
        def send(name):
            try: os.killpg(p.pid,getattr(signal,"SIG"+name))
            except (ProcessLookupError,PermissionError): pass
        send(first)
        reached=wait_for(os.path.join(pd,"leaving"),p) and reached
        if second!="-": send(second)
        try: out=p.communicate(timeout=30)[0].decode()
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL); out=p.communicate()[0].decode()+" TIMEOUT"
        left=sum(name.startswith(".reclaim.") for name in os.listdir(root))
        told=any(word in out for word in ("RENEWED ","RELEASED ","ACQUIRED "))
        print("%s %s+%s: reached=%d mutex=%d line-matches-exit=%d" % (verb,first,second,reached,left,told==(p.returncode==0)))
        sys.stdout.flush()' "$H" "$TW" "$T/twice" 2>&1)"
for verb in renew release reclaim; do
  for pair in HUP+HUP HUP+TERM TERM+TERM INT+INT QUIT+HUP INT+- TERM+- HUP+- QUIT+-; do
    got="$(printf '%s\n' "$OUT" | grep "^$verb $pair:" | sed 's/^[^:]*: //')"
    eq "$verb, signals $pair" "$got" "reached=1 mutex=0 line-matches-exit=1"
  done
done

echo "the three ways out that write a line under the mutex: the line and the status"
# REFUSED, NOT-HELD (the hold goes once the mutex is made) and die (the expiry cannot be computed).
for verb in renew release; do
  L="$T/line-refused-$verb"; mkdir "$L"; on "$L" acquire repo:src:x A i
  on "$L" $verb repo:src:x B; eq "$verb, REFUSED: exit" "$RC" 1; has "$verb, REFUSED: the line" "$OUT" "REFUSED repo:src:x is held by 'A'"
  nomutex "$verb, REFUSED" "$L" repo~src~x
  L="$T/line-gone-$verb"; mkdir "$L"; on "$L" acquire repo:src:x A i
  OUT="$(PATH="$T/pausebin:$PATH" GONE="$L/repo~src~x/meta.json" FOREMAN_HOLD_ROOT="$L" bash "$H" $verb repo:src:x A 2>/dev/null)"; RC=$?
  eq "$verb, NOT-HELD under the mutex: exit" "$RC" 1; eq "$verb, NOT-HELD under the mutex: the line" "$OUT" "NOT-HELD repo:src:x"
  nomutex "$verb, NOT-HELD under the mutex" "$L" repo~src~x
done
L="$T/line-die"; mkdir "$L"; on "$L" acquire repo:src:x A i
OUT="$(PATH="$T/pausebin:$PATH" FAIL_PLUS=1 FOREMAN_HOLD_ROOT="$L" bash "$H" renew repo:src:x A 2>&1 >/dev/null)"; RC=$?
eq "die under the mutex: exit" "$RC" 2; eq "die under the mutex: the line on stderr" "$OUT" "hold: cannot compute the lease expiry"
nomutex "die under the mutex" "$L" repo~src~x

echo "a line that meets a closed pipe, or a full one: no mutex is left, and the write can be stopped"
# The copy with two pauses from above, with only the pause at the start of drop_mutex. "closed" gives
# the line a pipe with no reader, and may send a signal in that pause. "full" gives it a pipe that
# takes nothing more, so the write blocks, and then sends a signal. QUIET makes the sleep of the pause
# ignore the signal: bash 5 writes a line about a sleep that a signal killed, and that line would meet
# the closed pipe before the line under test.
OUT="$(PATH="$T/pausebin:$PATH" "$REALPY" -I -c '
import os,signal,subprocess,sys,time
hold,paused,base=sys.argv[1:4]
def default():
    for s in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP,signal.SIGQUIT,signal.SIGPIPE): signal.signal(s,signal.SIG_DFL)
def wait_for(cond,p,secs=30):
    end=time.time()+secs
    while not cond() and p.poll() is None and time.time()<end: time.sleep(0.02)
    return cond()
def full_pipe():
    r,w=os.pipe(); os.set_blocking(w,False)
    for size in (4096,1):
        try:
            while True: os.write(w,b"x"*size)
        except BlockingIOError: pass
    os.set_blocking(w,True)
    return r,w
runs=[("closed",way,sig) for way in ("refused-release","refused-renew","gone","die") for sig in ("-","HUP","TERM")]
runs+=[("full",way,sig) for way in ("refused-release","gone","die") for sig in ("INT","TERM","HUP")]
for n,(kind,way,sig) in enumerate(runs):
    root=os.path.join(base,"root%d" % n); pd=os.path.join(base,"pd%d" % n); os.makedirs(root); os.makedirs(pd)
    env=dict(os.environ,FOREMAN_HOLD_ROOT=root,QUIET="1")
    subprocess.run(["bash",hold,"acquire","repo:src:x","A","i"],env=env,stdout=subprocess.PIPE,check=True)
    args=["release" if way=="refused-release" else "renew","repo:src:x","B" if way.startswith("refused") else "A"]
    if way=="gone": env["GONE"]=os.path.join(root,"repo~src~x","meta.json")
    if way=="die": env["FAIL_PLUS"]="1"
    for name in ("held","sig1"): open(os.path.join(pd,name),"w").close()
    if kind=="closed":
        r,w=os.pipe(); os.close(r); r=None
    else: r,w=full_pipe()
    streams=dict(stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    streams["stderr" if way=="die" else "stdout"]=w
    p=subprocess.Popen(["bash",paused]+args,env=dict(env,PD=pd),preexec_fn=default,start_new_session=True,**streams)
    os.close(w)
    def send():
        try: os.killpg(p.pid,getattr(signal,"SIG"+sig))
        except (ProcessLookupError,PermissionError): pass
    def mutex(): return any(x.startswith(".reclaim.") for x in os.listdir(root))
    reached=wait_for(lambda: os.path.exists(os.path.join(pd,"leaving")),p,90)   # long: a loaded machine
    blocked=1
    if kind=="closed":
        if sig!="-": send()
    else:
        wait_for(lambda: not mutex(),p)
        time.sleep(0.5); blocked=int(p.poll() is None)
        # sent again each second: one that lands before the signals are set back is ignored
        for i in range(10):
            if p.poll() is not None: break
            send(); wait_for(lambda: False,p,1)
    stopped=1
    try: p.wait(timeout=90 if kind=="closed" else 1)
    except subprocess.TimeoutExpired:
        stopped=0; os.killpg(p.pid,signal.SIGKILL); p.wait()
    if r is not None: os.close(r)
    extra=" sigpipe=%d" % (p.returncode==-signal.SIGPIPE) if kind=="closed" and sig=="-" else ""
    print("%s %s %s: reached=%d blocked=%d stopped=%d mutex=%d%s" % (kind,way,sig,reached,blocked,stopped,mutex(),extra))
    sys.stdout.flush()' "$H" "$TW" "$(mktemp -d "$T/pipes.XXXXXX")" 2>&1)"
for way in refused-release refused-renew gone die; do
  for sig in - HUP TERM; do
    want="reached=1 blocked=1 stopped=1 mutex=0"; [ $sig != - ] || want="$want sigpipe=1"
    eq "closed pipe, $way, signal $sig" "$(printf '%s\n' "$OUT" | sed -n "s/^closed $way $sig: //p")" "$want"
  done
done
for way in refused-release gone die; do
  for sig in INT TERM HUP; do
    eq "full pipe, $way, signal $sig" "$(printf '%s\n' "$OUT" | sed -n "s/^full $way $sig: //p")" "reached=1 blocked=1 stopped=1 mutex=0"
  done
done

echo "a child of hold that runs the signal trap leaves the mutex to hold"
# bash 3.2 can run the signal trap of hold in the child of a command substitution, when the signal
# lands while the child is made. That moment cannot be hit at will, so a copy of the script runs
# the trap it has just set in such a child, and notes whether the mutex is still there.
CH="$T/hold.child"
python3 -I -c '
import re,sys
s=open(sys.argv[1]).read()
fn="""as_child() {
  local t x; trap -p HUP >"$CHILD_OUT.trap"; read -r t <"$CHILD_OUT.trap"; eval "set -- $t"
  x="$(eval "$3")"
  if [ -d "$MUTEX" ]; then echo kept >>"$CHILD_OUT"; else echo gone >>"$CHILD_OUT"; fi
}
"""
s,a=re.subn(r"(?m)^MUTEX=\"\"$", lambda m: fn+m.group(0), s)
s,b=re.subn(r"(?m)^([ \t]*)(trap \x27[^\x27\n]*exit 130\x27 INT TERM HUP QUIT)$",
            lambda m: m.group(0)+"\n"+m.group(1)+"[ -z \"$MUTEX\" ] || as_child", s)
if (a,b)!=(1,3): sys.exit("cannot add the child calls: %s" % ((a,b),))
open(sys.argv[2],"w").write(s)' "$H" "$CH" || bad "cannot make the child copy"
for verb in renew release reclaim; do
  L="$T/child-$verb"; mkdir "$L"
  case $verb in
    reclaim) seed_expired "$L"; args=(acquire repo:src:parser new "takes over") ;;
    *) on "$L" acquire repo:src:x A i; args=($verb repo:src:x A) ;;
  esac
  CHILD_OUT="$L.child" FOREMAN_HOLD_ROOT="$L" bash "$CH" "${args[@]}" >"$L.out" 2>&1; RC=$?
  eq "$verb, trap run in a child: exit" "$RC" 0
  eq "$verb, trap run in a child: the mutex is kept" "$(cat "$L.child" 2>/dev/null)" kept
done

echo "a HUP at a random moment of a renew: only hold itself removes its mutex"
# An rmdir first on PATH that notes its caller. A caller that is not the hold process is a child of it.
mkdir "$T/logbin"; REALRMDIR="$(command -v rmdir)"
printf '#!/bin/sh\ncase "$*" in *.reclaim.*) echo "$PPID" >>"$RMDIRLOG" ;; esac\nexec "%s" "$@"\n' "$REALRMDIR" >"$T/logbin/rmdir"
chmod +x "$T/logbin/rmdir"
OUT="$(PATH="$T/logbin:$PATH" "$REALPY" -I -c '
import os,random,shutil,signal,subprocess,sys,time
hold,root,runs=sys.argv[1],sys.argv[2],int(sys.argv[3])
log=root+".rmdir"
env=dict(os.environ,FOREMAN_HOLD_ROOT=root,RMDIRLOG=log)
def default():
    for s in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP,signal.SIGQUIT,signal.SIGPIPE): signal.signal(s,signal.SIG_DFL)
def fresh():
    shutil.rmtree(root,ignore_errors=True); os.makedirs(root)
    subprocess.run(["bash",hold,"acquire","repo:src:x","A","i"],env=env,stdout=subprocess.PIPE,check=True)
def renew():
    if os.path.exists(log): os.unlink(log)
    return subprocess.Popen(["bash",hold,"renew","repo:src:x","A"],env=env,stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,preexec_fn=default,start_new_session=True)
def callers():
    return open(log).read().split() if os.path.exists(log) else []
fresh(); t=time.time(); p=renew(); p.communicate(); span=time.time()-t
own=int(callers()==[str(p.pid)]); other=left=0
for i in range(runs):
    fresh(); p=renew(); time.sleep(random.uniform(0,span))
    try: os.killpg(p.pid,signal.SIGHUP)
    except (ProcessLookupError,PermissionError): pass
    p.communicate()
    other+=sum(c!=str(p.pid) for c in callers())
    left+=os.path.isdir(os.path.join(root,".reclaim.repo~src~x"))
print("own=%d other=%d left=%d" % (own,other,left))' "$H" "$T/rmlog" "${HUP_RUNS:-60}" 2>&1)"
eq "random HUP: rmdir calls on the mutex by a child, and mutexes left" "$OUT" "own=1 other=0 left=0"

echo "a signal right after the rmdir of a mutex: the mutex that another command made next stays"
# P1 (a refused release) waits just after its rmdir of the mutex. P2 (a takeover) then makes the
# mutex and waits before it moves the hold. One USR1, which hold does not trap, ends P1.
mkdir "$T/dm1bin" "$T/dm2bin"; REALMV="$(command -v mv)"
cat >"$T/dm1bin/rmdir" <<STUB
#!/bin/sh
"$REALRMDIR" "\$@"; rc=\$?
case "\$*" in *.reclaim.*) if [ ! -e "\$DM/at1" ]; then
  : >"\$DM/at1"; i=0; while [ ! -e "\$DM/go1" ] && [ \$i -lt 600 ]; do sleep 0.1; i=\$((i+1)); done
fi ;; esac
exit \$rc
STUB
cat >"$T/dm2bin/mv" <<STUB
#!/bin/sh
case "\$1" in */repo~src~parser)
  : >"\$DM/at2"; i=0; while [ ! -e "\$DM/go2" ] && [ \$i -lt 600 ]; do sleep 0.1; i=\$((i+1)); done ;;
esac
exec "$REALMV" "\$@"
STUB
chmod +x "$T/dm1bin/rmdir" "$T/dm2bin/mv"
DM="$T/dm"; L="$DM/ledger"; mkdir -p "$L"; seed_expired "$L"
waitfor() { local i=0; while [ ! -e "$1" ] && [ $i -lt 600 ]; do sleep 0.1; i=$((i+1)); done; }
PATH="$T/dm1bin:$PATH" DM="$DM" FOREMAN_HOLD_ROOT="$L" "$REALPY" -I -c 'import signal,sys,os
signal.signal(signal.SIGUSR1, signal.SIG_DFL); os.execvp(sys.argv[1], sys.argv[1:])' \
  bash "$H" release repo:src:parser intruder >"$DM/p1" 2>&1 & p1=$!
waitfor "$DM/at1"
PATH="$T/dm2bin:$PATH" DM="$DM" FOREMAN_HOLD_ROOT="$L" \
  bash "$H" acquire repo:src:parser new "takes over" >"$DM/p2" 2>&1 & p2=$!
waitfor "$DM/at2"
if [ -d "$L/.reclaim.repo~src~parser" ]; then ok "the second command holds the mutex"; else bad "the second command has no mutex"; fi
kill -USR1 $p1; : >"$DM/go1"; wait $p1 2>/dev/null; rc=$?
if [ $rc -gt 128 ]; then ok "the signal ended the first command"; else bad "the signal did not end the first command: exit $rc"; fi
if [ -d "$L/.reclaim.repo~src~parser" ]; then ok "the second command's mutex is still there"; else bad "the second command's mutex was removed"; fi
on "$L" renew repo:src:parser old
eq "renew by the old holder meanwhile: exit" "$RC" 1; has "renew by the old holder meanwhile: CONFLICT" "$OUT" "CONFLICT repo:src:parser"
: >"$DM/go2"; wait $p2
has "the takeover finishes" "$(cat "$DM/p2")" "ACQUIRED repo:src:parser by new"

echo "a signal that hold does not trap, while a helper changes a hold: the mutex stays"
# A stub first on PATH waits before the real mv or before the real write of meta.json. One USR1 goes
# to hold alone and ends it. The helper goes on only after the other commands have run.
mkdir "$T/chmv" "$T/chpy"
cat >"$T/chmv/mv" <<STUB
#!/bin/sh
case "\$1" in */repo~src~parser)
  : >"\$CH_DIR/paused"; i=0; while [ ! -e "\$CH_DIR/go" ] && [ \$i -lt 1200 ]; do sleep 0.1; i=\$((i+1)); done
  "$REALMV" "\$@"; rc=\$?; : >"\$CH_DIR/done"; exit \$rc ;;
esac
exec "$REALMV" "\$@"
STUB
cat >"$T/chpy/python3" <<STUB
#!/bin/sh
case "\$*" in *os.replace*meta.json*)
  : >"\$CH_DIR/paused"; i=0; while [ ! -e "\$CH_DIR/go" ] && [ \$i -lt 1200 ]; do sleep 0.1; i=\$((i+1)); done
  "$REALPY" "\$@"; rc=\$?; : >"\$CH_DIR/done"; exit \$rc ;;
esac
exec "$REALPY" "\$@"
STUB
chmod +x "$T/chmv/mv" "$T/chpy/python3"
paused_change() { # ledger stubdir args... ; sets CPID
  local l="$1" stub="$2"; shift 2; mkdir "$l.ch"
  PATH="$stub:$PATH" CH_DIR="$l.ch" FOREMAN_HOLD_ROOT="$l" "$REALPY" -I -c 'import os,signal,sys
for s in (signal.SIGTERM, signal.SIGUSR1): signal.signal(s, signal.SIG_DFL)
os.execvp(sys.argv[1], sys.argv[1:])' bash "$H" "$@" >"$l.ch/out" 2>&1 &
  CPID=$!; waitfor "$l.ch/paused"
}
K=repo:src:parser
for verb in release takeover renew; do
  L="$T/changing-$verb"; mkdir "$L"; seed_expired "$L"; MX="$L/.reclaim.repo~src~parser"
  case $verb in
    release) paused_change "$L" "$T/chmv" release $K old ;;
    takeover) paused_change "$L" "$T/chmv" acquire $K A "takes over" ;;
    renew) paused_change "$L" "$T/chpy" renew $K old 30 ;;
  esac
  if [ -e "$L.ch/paused" ] && [ -d "$MX" ]; then ok "$verb: the helper is paused under the mutex"; else bad "$verb: the helper is not paused under the mutex"; fi
  kill -USR1 $CPID; wait $CPID 2>/dev/null; rc=$?
  if [ $rc -gt 128 ] && [ ! -e "$L.ch/done" ]; then ok "$verb: the signal ended hold while its helper ran"; else bad "$verb: exit $rc, or the helper is done"; fi
  on "$L" acquire $K B "second"
  eq "$verb, a second command meanwhile: exit" "$RC" 1
  has "$verb, a second command meanwhile: CONFLICT" "$OUT" "CONFLICT $K"
  hasnot "$verb, a second command meanwhile: not told ACQUIRED" "$OUT" ACQUIRED
  told=""; case "$OUT" in ACQUIRED*) told=B ;; esac
  : >"$L.ch/go"; waitfor "$L.ch/done"
  if [ -e "$L.ch/done" ] && [ -d "$MX" ]; then ok "$verb: the mutex is still there when the helper is done"; else bad "$verb: no mutex when the helper is done"; fi
  on "$L" acquire $K C "third"; case "$OUT" in ACQUIRED*) told="$told${told:+ }C" ;; esac
  # after a release or a takeover the key is free, so C gets it. A renew leaves it with old.
  case $verb in renew) want=""; holder=old ;; *) want=C; holder=C ;; esac
  eq "$verb: who is told ACQUIRED" "$told" "$want"
  eq "$verb: the ledger names" "$(meta "$L/repo~src~parser" holder)" "$holder"
done

echo "a TERM to hold while the takeover moves the hold: the mutex is removed"
L="$T/changing-term"; mkdir "$L"; seed_expired "$L"
paused_change "$L" "$T/chmv" acquire $K A "takes over"
kill -TERM $CPID; : >"$L.ch/go"; wait $CPID 2>/dev/null; rc=$?
eq "TERM in a takeover: exit" "$rc" 130
if [ -e "$L/.reclaim.repo~src~parser" ]; then bad "TERM in a takeover: the mutex was left"; else ok "TERM in a takeover: the mutex is removed"; fi

echo "a move or a write that fails removes the mutex"
mkdir "$T/nomv" "$T/nowrite"
printf '#!/bin/sh\ncase "$1" in */repo~src~parser) exit 1 ;; esac\nexec "%s" "$@"\n' "$REALMV" >"$T/nomv/mv"
printf '#!/bin/sh\ncase "$*" in *os.replace*meta.json*) exit 1 ;; esac\nexec "%s" "$@"\n' "$REALPY" >"$T/nowrite/python3"
chmod +x "$T/nomv/mv" "$T/nowrite/python3"
for verb in release renew; do
  L="$T/fails-$verb"; mkdir "$L"; on "$L" acquire $K A i
  case $verb in release) stub="$T/nomv" ;; *) stub="$T/nowrite" ;; esac
  OUT="$(PATH="$stub:$PATH" FOREMAN_HOLD_ROOT="$L" bash "$H" $verb $K A 2>&1)"; RC=$?
  eq "failed $verb: exit" "$RC" 2; has "failed $verb: the error line" "$OUT" "hold: cannot $verb $K"
  if [ -e "$L/.reclaim.repo~src~parser" ]; then bad "failed $verb: the mutex was left"; else ok "failed $verb: the mutex is removed"; fi
  eq "failed $verb: the hold is kept" "$(meta "$L/repo~src~parser" holder)" A
done

echo "a locks.json that is a named pipe is refused at once"
if command -v mkfifo >/dev/null 2>&1; then
  mkdir -p "$T/cfifo/.config/foreman"; F="$T/cfifo/.config/foreman/locks.json"; mkfifo "$F"
  no_wait() { # label env... -- verb args... (sets RC and OUT)
    local label="$1" i=0 p; shift
    local e=(); while [ "$1" != -- ]; do e+=("$1"); shift; done; shift
    env "${e[@]}" bash "$H" "$@" >"$T/cfifo/out" 2>&1 &
    p=$!
    while kill -0 $p 2>/dev/null && [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done
    if kill -0 $p 2>/dev/null; then
      bad "$label: waits on the named pipe"
      # a writer that comes and goes lets the reader finish
      i=0
      while kill -0 $p 2>/dev/null && [ $i -lt 50 ]; do
        python3 -I -c 'import os,sys; os.close(os.open(sys.argv[1],os.O_WRONLY|os.O_NONBLOCK))' "$F" 2>/dev/null
        sleep 0.1; i=$((i+1))
      done
    else ok "$label: does not wait"; fi
    wait $p; RC=$?; OUT="$(cat "$T/cfifo/out")"
  }
  for how in named default; do
    if [ $how = named ]; then e=(FOREMAN_LOCKS_CONFIG="$F"); else e=(HOME="$T/cfifo"); fi
    for args in "acquire repo:src:x A i" "renew repo:src:x A" "release repo:src:x A" "check repo:src:x" list; do
      # unquoted on purpose: the words are the arguments
      no_wait "$how pipe, ${args%% *}" "${e[@]}" -- $args
      eq "$how pipe, ${args%% *}: exit" "$RC" 2
      has "$how pipe, ${args%% *}: refused" "$OUT" "hold: E-CONFIG-UNREADABLE "
    done
    no_wait "$how pipe, init" "${e[@]}" -- init
    eq "$how pipe, init: exit" "$RC" 2
    has "$how pipe, init: not overwritten" "$OUT" "a configuration already exists"
  done
else
  echo "  SKIP named pipe: no mkfifo"
fi

echo "list and check do not wait on a meta.json that is a named pipe"
if command -v mkfifo >/dev/null 2>&1; then
  L="$T/fifo"; mkdir -p "$L/repo~src~x"; on "$L" acquire repo:src:y h i
  mkfifo "$L/repo~src~x/meta.json"
  FOREMAN_HOLD_ROOT="$L" bash "$H" list >"$L.out" 2>&1 &
  p=$!; i=0
  while kill -0 $p 2>/dev/null && [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done
  if kill -0 $p 2>/dev/null; then
    bad "list waits on a named pipe"
    # a writer that comes and goes lets the reader finish
    python3 -I -c 'import os,sys; os.close(os.open(sys.argv[1],os.O_WRONLY|os.O_NONBLOCK))' "$L/repo~src~x/meta.json"
  else ok "list does not wait"; fi
  wait $p; RC=$?; OUT="$(cat "$L.out")"
  eq "named pipe, list: exit" "$RC" 0
  has "named pipe, list: shown as no readable meta.json" "$OUT" "LIVE repo:src:x: no readable meta.json, hold folder "
  has "named pipe, list: the other hold is listed" "$OUT" "LIVE repo:src:y by 'h'"
  FOREMAN_HOLD_ROOT="$L" bash "$H" check repo:src:x >"$L.chk" 2>&1 &
  p=$!; i=0
  while kill -0 $p 2>/dev/null && [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done
  if kill -0 $p 2>/dev/null; then
    bad "check waits on a named pipe"
    # each read of a field waits again: a writer that comes and goes ends each one
    i=0
    while kill -0 $p 2>/dev/null && [ $i -lt 20 ]; do
      python3 -I -c 'import os,sys; os.close(os.open(sys.argv[1],os.O_WRONLY|os.O_NONBLOCK))' "$L/repo~src~x/meta.json" 2>/dev/null
      sleep 0.1; i=$((i+1))
    done
  else ok "check does not wait"; fi
  wait $p; RC=$?; OUT="$(cat "$L.chk")"
  eq "named pipe, check: exit" "$RC" 1
  has "named pipe, check: reported as held by ''" "$OUT" "HELD repo:src:x by ''"
else
  echo "  SKIP named pipe: no mkfifo"
fi

echo "list shows a hold folder with no readable meta.json"
L="$T/list-nometa"; mkdir -p "$L/repo~src~x"; touch -t 200001010000 "$L/repo~src~x"
on "$L" list; eq "no meta.json, list: exit" "$RC" 0
has "no meta.json, list: shown as such" "$OUT" "LIVE repo:src:x: no readable meta.json, hold folder "
has "no meta.json, list: names the folder" "$OUT" "($L/repo~src~x)"
hasnot "no meta.json, list: not empty" "$OUT" "(no holds)"
age="${OUT#*hold folder }"; age="${age%%s old*}"
if [ "$age" -gt 1000000 ] 2>/dev/null; then ok "no meta.json, list: the age of the folder"; else bad "no meta.json, list: age '$age'"; fi
on "$L" acquire repo:src:y h i; on "$L" list
has "no meta.json, list: the other hold is listed too" "$OUT" "LIVE repo:src:y by 'h'"
has "no meta.json, list: still shown" "$OUT" "LIVE repo:src:x: no readable meta.json"
echo 'not json' >"$L/repo~src~x/meta.json"
on "$L" list; has "meta.json that is not JSON, list: shown as such" "$OUT" "LIVE repo:src:x: no readable meta.json"

echo "list reads a lease as check does"
L="$T/list-newline"; mkdir -p "$L/repo~src~x"
printf '%s\n' '{"key":"repo:src:x","holder":"old","intent":"gone","lease_expires_at":"2000-01-01T00:00:00Z\n"}' >"$L/repo~src~x/meta.json"
on "$L" check repo:src:x; has "lease that ends in a newline, check: expired" "$OUT" "EXPIRED repo:src:x"
on "$L" list;             eq "lease that ends in a newline, list: expired" "$OUT" "EXPIRED repo:src:x by 'old' until 2000-01-01T00:00:00Z: gone"

echo "race: a renew by A against a release by A and an acquire by B, ${RENEW_REPS:-32} runs"
two=0; told=0
for i in $(seq 1 "${RENEW_REPS:-32}"); do
  L="$(mktemp -d "$T/rr.XXXXXX")"
  FOREMAN_HOLD_ROOT="$L" bash "$H" acquire repo:src:x A "a's work" 60 >/dev/null
  FOREMAN_HOLD_ROOT="$L" bash "$H" renew repo:src:x A 60 >"$L/renew.out" 2>&1 &
  r=$!
  sleep "0.$(printf '%02d' $(( (i % 16) * 2 )))"
  FOREMAN_HOLD_ROOT="$L" bash "$H" release repo:src:x A >/dev/null 2>&1
  on "$L" acquire repo:src:x B "b's work" 60; brc=$RC
  wait $r
  [ "$brc" != 0 ] || told=$((told+1))
  [ "$brc" != 0 ] || [ "$(meta "$L/repo~src~x" holder)" = B ] || two=$((two+1))
  rm -rf "$L"
done
eq "renew race: B acquired in every run" "$told" "${RENEW_REPS:-32}"
eq "renew race: no run ends with a hold that does not name B" "$two" 0

echo "lock root: never guessed, never silently empty"
rm -rf "$HOME"; mkdir -p "$HOME"
for verb in "check repo:src:x" "list" "acquire repo:src:x h i" "renew repo:src:x h" "release repo:src:x h"; do
  run $verb
  eq "no variable and no file, $verb: exit" "$RC" 2; has "no variable and no file, $verb: code" "$OUT" "E-CONFIG-NONE"
done
eq "no variable and no file: nothing created" "$(files "$HOME")" "$HOME"
on "$T/nowhere" check repo:src:x;       eq "named root does not exist: exit" "$RC" 2; hasnot "named root does not exist: not FREE" "$OUT" FREE
on "$T/nowhere" acquire repo:src:x h i; eq "acquire on a missing root: exit" "$RC" 2
if [ -e "$T/nowhere" ]; then bad "missing root was created"; else ok "nothing created"; fi
: >"$T/afile"; on "$T/afile" check repo:src:x; eq "root is a file: exit" "$RC" 2
# a configuration that would work, so that a wrong fall-through would succeed
mkdir -p "$HOME/.config/foreman" "$T/fallback"
echo "{\"lock_root\": \"$T/fallback\"}" >"$HOME/.config/foreman/locks.json"
OUT="$(FOREMAN_HOLD_ROOT= bash "$H" check repo:src:x 2>&1)"; RC=$?
eq "FOREMAN_HOLD_ROOT set but empty: exit" "$RC" 2; hasnot "FOREMAN_HOLD_ROOT set but empty: not FREE" "$OUT" FREE
OUT="$(FOREMAN_LOCKS_CONFIG= bash "$H" check repo:src:x 2>&1)"; RC=$?
eq "FOREMAN_LOCKS_CONFIG set but empty: exit" "$RC" 2; hasnot "FOREMAN_LOCKS_CONFIG set but empty: not FREE" "$OUT" FREE
OUT="$(FOREMAN_LOCKS_CONFIG="$T/typo.json" bash "$H" check repo:src:x 2>&1)"; RC=$?
eq "named config missing: exit" "$RC" 2; has "named config missing: code" "$OUT" "E-CONFIG-UNREADABLE"

if [ "$(id -u)" -eq 0 ]; then
  echo "  SKIP permission cases: running as root, which reads everything"
else
  L="$T/perm"; mkdir "$L"; on "$L" acquire repo:src:x h i
  for mode in 000 300 600; do
    chmod $mode "$L"
    for verb in "check repo:src:x" list "acquire repo:src:x two i"; do
      on "$L" $verb
      eq "root mode $mode, $verb: exit" "$RC" 2
      hasnot "root mode $mode, $verb: not reported free" "$OUT" "FREE"
      hasnot "root mode $mode, $verb: not reported empty" "$OUT" "(no holds)"
    done
    chmod 700 "$L"
  done
  chmod 000 "$L/repo~src~x"
  on "$L" list; eq "unreadable hold, list: exit" "$RC" 2; hasnot "unreadable hold, list: not empty" "$OUT" "(no holds)"
  on "$L" check repo:src:x; hasnot "unreadable hold, check: not FREE" "$OUT" "FREE"
  chmod 700 "$L/repo~src~x"
  chmod 000 "$HOME/.config/foreman"
  run check repo:src:x; eq "unsearchable config folder: exit" "$RC" 2
  mkdir -p "$T/cdir"; chmod 000 "$T/cdir"
  chmod 700 "$HOME/.config/foreman"
  OUT="$(FOREMAN_CONFIG_DIR="$T/cdir" bash "$H" check repo:src:x 2>&1)"; RC=$?
  eq "unsearchable FOREMAN_CONFIG_DIR does not fall through: exit" "$RC" 2
  chmod 700 "$T/cdir"
fi

echo "expiry: only a well-formed timestamp expires"
L="$T/expiry"; mkdir -p "$L/repo~src~x"
for v in 0 '"0"' '" 2099-01-01T00:00:00Z"' '"2000-01-01"' '""' null; do
  echo "{\"key\":\"repo:src:x\",\"holder\":\"h\",\"intent\":\"i\",\"lease_expires_at\":$v}" >"$L/repo~src~x/meta.json"
  on "$L" check repo:src:x;       eq "expiry $v, check: held" "$RC" 1
  on "$L" list;                   hasnot "expiry $v, list: not EXPIRED" "$OUT" EXPIRED; has "expiry $v, list: LIVE" "$OUT" "LIVE repo:src:x"
  on "$L" acquire repo:src:x two i; eq "expiry $v, acquire: conflict" "$RC" 1
done
: >"$L/repo~src~x/meta.json"
on "$L" check repo:src:x;         eq "empty meta.json, check: held" "$RC" 1
on "$L" list;                     hasnot "empty meta.json, list: not EXPIRED" "$OUT" EXPIRED; has "empty meta.json, list: LIVE" "$OUT" LIVE
has "empty meta.json, list: shown as such" "$OUT" "no readable meta.json"

echo "relative lock root"
mkdir -p "$T/cwd/.holds"
on .holds check repo:src:x;       eq "relative FOREMAN_HOLD_ROOT: exit" "$RC" 2; hasnot "relative FOREMAN_HOLD_ROOT: not FREE" "$OUT" FREE

echo "list while holds are released and taken"
L="$T/churn"; mkdir -p "$L/zz~stable"
echo '{"key":"zz:stable","holder":"s","intent":"i","lease_expires_at":"2999-01-01T00:00:00Z"}' >"$L/zz~stable/meta.json"
python3 -I -c '
import os,sys,time
L=sys.argv[1]; stop=sys.argv[2]; end=time.time()+600; n=0
while time.time()<end and not os.path.exists(stop):
    n+=1
    for i in range(6):
        d="%s/a%d" % (L,i); os.mkdir(d)
        with open(d+"/meta.json","w") as f: f.write("{}")
    time.sleep(0.02)
    for i in range(6):
        d="%s/a%d" % (L,i); gone="%s.released.%d" % (d,n)
        os.rename(d,gone); os.unlink(gone+"/meta.json"); os.rmdir(gone)
    time.sleep(0.005)' "$L" "$T/churn.stop" &
churn=$!
died=0; lost=0
for i in $(seq 1 "${CHURN_RUNS:-60}"); do
  on "$L" list
  [ "$RC" = 0 ] || died=$((died+1))
  case "$OUT" in *"LIVE zz:stable"*) ;; *) lost=$((lost+1)) ;; esac
done
: >"$T/churn.stop"; wait $churn
eq "list never fails while holds come and go" "$died" 0
eq "list never drops the hold that stays" "$lost" 0

# the narrow window: a folder that goes between two looks at it
python3 -I -c '
import os,sys,time
L=sys.argv[1]; stop=sys.argv[2]; end=time.time()+600
while time.time()<end and not os.path.exists(stop):
    for i in range(40): os.mkdir("%s/k%d" % (L,i))
    for i in range(40): os.rmdir("%s/k%d" % (L,i))' "$L" "$T/churn2.stop" &
churn=$!
died=0
for i in $(seq 1 "${NARROW_RUNS:-200}"); do
  on "$L" list
  [ "$RC" = 0 ] || died=$((died+1))
done
: >"$T/churn2.stop"; wait $churn
eq "list never fails on a folder that vanishes while it looks" "$died" 0

if [ "$(id -u)" -ne 0 ]; then
  echo "cannot be reached is not absent"
  # a config under a parent that cannot be searched, and another ledger to fall through to
  mkdir -p "$T/u/p/cfg/foreman" "$T/u/real" "$T/u/other" "$HOME/.config/foreman"
  echo "{\"lock_root\": \"$T/u/real\"}" >"$T/u/p/cfg/locks.json"
  echo "{\"lock_root\": \"$T/u/real\"}" >"$T/u/p/cfg/foreman/locks.json"
  echo "{\"lock_root\": \"$T/u/other\"}" >"$HOME/.config/foreman/locks.json"
  chmod 000 "$T/u/p"
  for v in FOREMAN_CONFIG_DIR XDG_CONFIG_HOME; do
    OUT="$(env "$v=$T/u/p/cfg" bash "$H" check repo:src:x 2>&1)"; RC=$?
    eq "$v under an unsearchable parent: exit" "$RC" 2; hasnot "$v under an unsearchable parent: not FREE" "$OUT" FREE
  done
  on "$T/u/p/cfg" check repo:src:x;  eq "lock root under an unsearchable parent: exit" "$RC" 2
  chmod 700 "$T/u/p"
  # one hold that cannot be stat-ed inside a ledger that can
  mkdir -p "$T/u/locked/h" "$T/u/l2"; ln -s "$T/u/locked/h" "$T/u/l2/repo~src~y"; chmod 000 "$T/u/locked"
  for verb in "check repo:src:y" "release repo:src:y h" "renew repo:src:y h" "list"; do
    on "$T/u/l2" $verb
    eq "hold that cannot be stat-ed, $verb: exit" "$RC" 2
    hasnot "hold that cannot be stat-ed, $verb: not free" "$OUT" "FREE"
  done
  chmod 700 "$T/u/locked"
  rm -rf "$HOME/.config"
fi

echo "search order"
rm -rf "$HOME"; mkdir -p "$HOME/.config/foreman" "$T/o/xdg/foreman" "$T/o/dir" "$T/o/r1" "$T/o/r2" "$T/o/r3" "$T/o/r4" "$T/o/r5"
cfg() { echo "{\"schema_version\": 1, \"lock_root\": \"$2\"}" >"$1"; }
cfg "$T/o/explicit.json" "$T/o/r2"; cfg "$T/o/dir/locks.json" "$T/o/r3"
cfg "$T/o/xdg/foreman/locks.json" "$T/o/r4"; cfg "$HOME/.config/foreman/locks.json" "$T/o/r5"
where() { # label root env...
  local label="$1" root="$2"; shift 2
  OUT="$(env "$@" bash "$H" acquire repo:src:x h i 2>&1)"; RC=$?
  if [ "$RC" = 0 ] && [ -d "$root/repo~src~x" ]; then ok "$label"; else bad "$label: exit $RC, $OUT"; fi
  rm -rf "$T"/o/r?/repo*
}
ALL=(FOREMAN_HOLD_ROOT="$T/o/r1" FOREMAN_LOCKS_CONFIG="$T/o/explicit.json" FOREMAN_CONFIG_DIR="$T/o/dir" XDG_CONFIG_HOME="$T/o/xdg")
where "1 FOREMAN_HOLD_ROOT"    "$T/o/r1" "${ALL[@]}"
where "2 FOREMAN_LOCKS_CONFIG" "$T/o/r2" "${ALL[@]:1}"
where "3 FOREMAN_CONFIG_DIR"   "$T/o/r3" "${ALL[@]:2}"
where "4 XDG_CONFIG_HOME"      "$T/o/r4" "${ALL[@]:3}"
where "4 ~/.config"            "$T/o/r5" _UNUSED=1
where "FOREMAN_CONFIG_DIR without locks.json goes on" "$T/o/r4" FOREMAN_CONFIG_DIR="$T/o" XDG_CONFIG_HOME="$T/o/xdg"
mkdir -p "$T/o/rel/holds"; echo '{"lock_root": "holds"}' >"$T/o/rel/locks.json"
where "relative lock_root is relative to the file" "$T/o/rel/holds" FOREMAN_LOCKS_CONFIG="$T/o/rel/locks.json"

echo "configuration"
rm -rf "$HOME"; mkdir -p "$HOME/holds" "$HOME/.local/state/foreman/holds"
git init -q "$T/repo" && mkdir "$T/repo/.holds" \
  && git -C "$T/repo" -c user.name=t -c user.email=t@localhost commit -q --allow-empty -m init \
  && git -C "$T/repo" -c user.name=t -c user.email=t@localhost worktree add -q "$T/wt" -b wt >/dev/null 2>&1 || bad "cannot make the scratch repository"
found=0
for f in "$EXAMPLES"/*.json; do
  [ -e "$f" ] || continue; found=$((found+1))
  OUT="$(cd "$T/wt" && FOREMAN_LOCKS_CONFIG="$f" bash "$H" acquire repo:src:x h i 2>&1)"; RC=$?
  eq "example $(basename "$f") is accepted" "$RC" 0
  case "$f" in
    *in-repo*)
      if [ -d "$T/repo/.holds/repo~src~x" ]; then ok "{git_main} is the main checkout, also from a worktree"; else bad "{git_main}: $OUT"; fi
      near "default_lease_minutes is used" "$(meta "$T/repo/.holds/repo~src~x" lease_expires_at)" 120
      OUT="$(FOREMAN_LOCKS_CONFIG="$f" bash "$H" check repo:src:x 2>&1)"; RC=$?
      eq "{git_main} outside a repository: exit" "$RC" 2; hasnot "{git_main} outside a repository: not FREE" "$OUT" FREE ;;
  esac
done
eq "both examples were loaded" "$found" 2
found=0
for f in "$EXAMPLES"/refused/*.json; do
  [ -e "$f" ] || continue; found=$((found+1))
  code="$(basename "$f")"; code="${code%%.*}"
  OUT="$(FOREMAN_LOCKS_CONFIG="$f" bash "$H" check repo:src:x 2>&1)"; RC=$?
  eq "refused $(basename "$f"): exit" "$RC" 2; has "refused $(basename "$f"): code" "$OUT" "$code"
done
if [ "$found" -ge 7 ]; then ok "refused examples were loaded ($found)"; else bad "only $found refused examples"; fi

echo "a repository path with an & in it"
git init -q "$T/R&D repo" && mkdir "$T/R&D repo/.holds"
echo '{"lock_root": "{git_main}/.holds"}' >"$T/amp.json"
OUT="$(cd "$T/R&D repo" && FOREMAN_LOCKS_CONFIG="$T/amp.json" bash "$H" acquire repo:src:x h i 2>&1)"; RC=$?
if [ "$RC" = 0 ] && [ -d "$T/R&D repo/.holds/repo~src~x" ]; then ok "{git_main} with an & in the path"; else bad "{git_main} with &: exit $RC, $OUT"; fi

echo "init"
rm -rf "$HOME"; mkdir -p "$HOME"
run init;   eq "init: exit" "$RC" 0
C="$HOME/.config/foreman/locks.json"
if [ -f "$C" ] && [ -d "$HOME/.local/state/foreman/holds" ]; then ok "init writes locks.json and the lock root"; else bad "init wrote nothing: $OUT"; fi
run check repo:src:x; eq "the written configuration works" "$OUT" "FREE repo:src:x"
echo '{"lock_root": "~/mine"}' >"$C"
run init;   eq "second init: exit" "$RC" 2; eq "second init: file not overwritten" "$(cat "$C" 2>/dev/null)" '{"lock_root": "~/mine"}'
mkdir "$T/other"
OUT="$(FOREMAN_CONFIG_DIR="$T/other" bash "$H" init 2>&1)"; RC=$?
eq "init does not shadow an existing configuration: exit" "$RC" 2
if [ -e "$T/other/locks.json" ]; then bad "a shadowing file was written"; else ok "no shadowing file"; fi
OUT="$(FOREMAN_LOCKS_CONFIG="$T/other/named.json" bash "$H" init 2>&1)"; RC=$?
eq "init writes the named file: exit" "$RC" 0
if [ -f "$T/other/named.json" ]; then ok "named file written"; else bad "named file missing: $OUT"; fi

# renew and release refuse an empty holder, so a meta.json that cannot be read is never released by ''
EH="$T/emptyholder"; mkdir -p "$EH/repo~src~x"; printf '[]' > "$EH/repo~src~x/meta.json"
for verb in renew release; do
  on "$EH" $verb repo:src:x '';         eq "$verb with an empty holder: exit" "$RC" 2; has "$verb with an empty holder: text" "$OUT" "holder is required"
  if [ -f "$EH/repo~src~x/meta.json" ]; then ok "$verb with an empty holder: hold kept"; else bad "$verb with an empty holder removed the hold"; fi
done
on "$EH" release repo:src:x A;          eq "release of an unreadable hold: exit" "$RC" 1; has "release of an unreadable hold: REFUSED" "$OUT" "REFUSED repo:src:x is held by ''"

echo
echo "passed $pass, failed $fail"
[ "$fail" -eq 0 ]
