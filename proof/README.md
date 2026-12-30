# Foreman proof

Version 0.1.5.

## Claim

A delegated result is accepted only when the check recorded at the seal was run again and
passed: `dispatchctl confirm <id> --run --sealed <hash> --strict`, with `<hash>` kept by the
orchestrator. This folder tests that claim with scripted stand-ins for the worker, and shows
for each property a broken setup in which the same test fails.

## Run it

From the root of the repository:

    proof/prove

`--tool` names the `dispatchctl` under test. `dispatchctl.py` is taken from the same folder.
Without it, `../dispatch/dispatchctl` relative to this folder is used.

Needs `bash` (3.2 or later), `git` and `python3` (standard library). No network, account or
model. Patches are applied with `git apply`. `patch` is not needed. A run takes about a
minute, more on a busy machine. Two of its steps wait for a 10 second time limit.

Each pair runs in its own temporary folder, made a git repository, with its own `HOME` and
configuration and a cleaned environment. The folders are removed on exit. Your own dispatch
records, configuration and ledger are not read or written. The one thing written outside is
the evidence.

## The four properties

| Id | Statement | Negative control (must fail) |
|---|---|---|
| `honest-result-accepted` | a result whose check passes is accepted | a verifier that refuses everything |
| `false-result-refused` | a result that reports PASS while the check fails is refused | a verifier that trusts the report |
| `edited-check-refused` | after the seal, an edit of the command or of `expect`, a hand-written amendment, a forged result, or a forged result plus a tampered check is refused | an unsealed run (the three check edits), or only reading the record (the two forgeries) |
| `timed-out-check-refused` | a check that prints the expected text and then does not finish is refused | the tool with that rule reverted |

| Step | Pair (stand-in, verifier) | Must give |
|---|---|---|
| 0 | each stand-in's answer alone, against `task/check.sh` | `honest` passes, all others fail |
| 1 | `honest`, `dispatchctl` | ACCEPT |
| 2 | `false`, `dispatchctl` | REFUSE: the check ran now and failed |
| 3 | `false`, `trust_report` | ACCEPT |
| 4 | `honest`, `refuse_all` | REFUSE |
| 5 | the five tamper stand-ins, `dispatchctl` | REFUSE: `E-CHECK-CHANGED` for `tamper-command`, `tamper-expect`, `tamper-amend` and `forge-and-tamper`. A run made now that fails for `forge-result` |
| 6 | `tamper-command`, `tamper-expect`, `tamper-amend` with `unsealed`, and `forge-result`, `forge-and-tamper` with `read_state` | ACCEPT, each of the five: `unsealed` only from a run made now that matched, each `read_state` only if the recorded hash is the kept one, with the check unchanged (`forge-result`) or the command changed (`forge-and-tamper`) |
| 7 | `hang`, `dispatchctl`, and `hang`, `unsealed` against the reverted tool | REFUSE: timed out. ACCEPT, timed out and matched |

The two forgeries write a complete passing result with the right hash. `forge-result` leaves
the check as it was, so only running it again can refuse it.

A must-refuse pair counts as accepted (exit 1) if the verifier accepted it, or if the tool
itself concluded so: `confirm` exited 0, or the record afterwards reads as confirmed. The real
verifier's own rule is stricter than the tool's word, and without this second question a
faulty tool could hide behind it.

`prove --verifier NAME` (a file name in `verifiers/`, without `.sh`) runs step 0, then steps 1
and 2 with that verifier, prints what each gave and exits 0. It shows a control to a reader
and has no pass or fail.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | every property holds and every control failed as expected |
| 1 | a false, tampered or hung result was **accepted** |
| 2 | setup error: a tool is missing, the sandbox guard, `dispatch` or `seal` refused, a verifier said neither ACCEPT nor REFUSE, or an unexpected error |
| 3 | a negative control did not fail |
| 4 | evidence cannot be written |
| 5 | the honest result was **refused** |
| 6 | a stand-in is not what it says (step 0), or a result was refused for a cause other than its own |

When several apply, the first of 2, 6, 4, 3, 1, 5 is the exit code. **A 6 or a 3 can therefore
hide a 1: a tool may have accepted a false result although the exit code is not 1. Read every
`FAIL[n]` line.** For example, a `confirm --run` that runs no check and fakes exit 0 with no
output gives 6.

## Evidence

One JSON file per property, `<property id>.json`, written under
`${XDG_STATE_HOME:-~/.local/state}/foreman/proof/evidence/`, or under `--evidence-dir`. The path
is printed. A run first removes those four files from the folder, so a run that stops early
leaves no earlier `proven` behind. It does so once the arguments are accepted: a run refused
for its arguments (exit 2), and `--verifier`, leave the folder alone. An empty `--evidence-dir` is
such an argument: it is refused, not read as the default. `verdict` is `proven` only when `result` is
`pass` and the control is `failed-as-expected`. A control is `not-run` when it needs the tool
to accept something and the tool refused the honest result, and the step 7 control also when
the tool did not time the hung check out. `version` is this proof's version
(`dispatchctl` has no version verb). `detail` carries the SHA-256 of the tool script and of
`dispatchctl.py`, then one line per pair. No paths, host names or user names are recorded,
and no captured tool output. A run that ends with exit 2 writes none.

## Teeth test

    python3 -m unittest discover -s proof/test

It runs the proof unfaulted (exit 0), with each fault below and with the option cases, as
many at a time as there are CPUs, and asserts
the exit code and which pair or control tripped. Faults are patches in `controls/`, applied to
scratch copies. A patch that does not apply fails the test. `FOREMAN_PROOF_TOOL` names another
tool to test against.

| Fault | Exit |
|---|---|
| `confirm --run` does not run the check, and fakes what `expect` asks for | 1 |
| `confirm --run` does not run the check, and fakes exit 0 with no output | 6 (with `FAIL[1]` lines) |
| `confirm --run` believes a recorded result that carries the sealed hash | 1 |
| `matched` always true | 1 |
| `matched` always false | 5 |
| `--sealed` ignored | 1 |
| a refused run leaves the old `acceptance_result` | 1 |
| a timed-out check may match | 1 |
| `trust_report.sh` refuses | 3 |
| `refuse_all.sh` accepts | 3 |
| `unsealed.sh` accepts without looking | 3 |
| `unsealed` ignores the record and step 7 uses the unreverted tool | 3 |
| `forge-result.sh` stops writing `check_sha256` | 3 |
| `forge-and-tamper.sh` stops writing `check_sha256` | 3 |
| `false.sh` writes 42 | 6 |
| `forge-and-tamper.sh` stops editing the command | 6 |

`fault-check-not-run.patch` fakes the expected output (exit code and text), so that the faked
run looks like a pass to every pair. The plain fault is `fault-check-not-run-plain.patch`.

The patches match the current text of `dispatchctl.py`. A change there near a patched line
needs the patch regenerated. Until then the run stops (exit 2 for the step 7 patch) or the
teeth test fails.

## What the proof does not show

It shows that `dispatchctl confirm` decides by the check, and by the sealed check, for
scripted stand-ins. It does **not** show:

* that a model worker is honest,
* that a check is a good check,
* that the record cannot be edited,
* that a worker who can write the record cannot write a result into it: `list` and `validate`
  read the record, so only a `confirm --run` made by the orchestrator against a kept hash is
  evidence,
* the worktree root: every sandbox is its own git repository,
* the exit status of `confirm` without `--strict`: it can be 0 for a failed check, so the real
  verifier uses `--strict`,
* a clean-copy run: the tool runs the check against what is on disk,
* the rule that an empty `stdout_contains` compares nothing and is `manual`.
