# Security

## What this document covers

Foreman gives work to AI workers and accepts a result only after the orchestrator has run the
acceptance check again. This file summarises its threat model, says how to report a problem, and
says what is out of scope.

## Status of review

This project has had no independent security review and holds no audit or certification. Its tests
show the specific properties listed under "What is tested". They do not show that there are no other
flaws.

## What is in scope

| Part | What it does |
|---|---|
| `dispatch/` | the record of each task given out, and the run of its check |
| `locks/` | advisory holds with leases |
| `proof/` | the tests of the dispatch check |
| `claude/render/` | the tool that writes the method into a Claude Code folder |

## Threat model summary

- **Assets:** the decision to accept a worker's result. The files the render tool writes.
- **Trust boundaries:** everything a worker writes, including its report and, if it can reach it, the
  record. A sealed check is a command that runs with your rights.
- **Defended against:** a report that says PASS while the check fails. A check or expected output
  edited after the seal. A forged result in the record, when the check is run again. A check that
  prints the expected text and never finishes. Two workers taking the same lock on one machine while
  its lease is live.
- **Not defended against:** a worker that can write the record and whose result nobody runs again. A
  check that is too weak. A worker that can write outside its own effort folder, for example a `.git`
  folder above it or a file that the check reads, and so changes what the check sees. An effort
  folder with no repository above it, where the check runs in the folder the worker writes. A worker
  that ignores a lock. A command-line agent with all tools allowed.

The lock defence has limits. The locks are advisory. They work on one machine, among workers that use
`hold` with the same lock root. A hold is only as good as that: a worker that does not ask, or that
changes the ledger by other means, is not stopped. `renew`, `release` and the takeover of an expired
hold take one mutex for the key, so none of them changes a hold while another does, unless one is
stopped in a way that [`locks/README.md`](locks/README.md) gives no promise for. A holder name is
not proved: a worker that gives another holder's name can renew or release that hold. A worker whose
lease has expired can lose the key while it is still working, and is not told until it runs `renew` or
`release`. Renew before the lease ends.

A sealed check runs as you, in the repository of the effort folder. Read a check before you run it.
Do not run `confirm --run` on a record from somebody you do not trust.

## What is tested

| Property | Evidence file written by `proof/prove` |
|---|---|
| a result whose check passes is accepted | `honest-result-accepted.json` |
| a result that reports PASS while the check fails is refused | `false-result-refused.json` |
| an edited check or a forged result is refused | `edited-check-refused.json` |
| a check that does not finish is refused | `timed-out-check-refused.json` |

The files are written to `~/.local/state/foreman/proof/evidence/`, or to
`$XDG_STATE_HOME/foreman/proof/evidence/` when `XDG_STATE_HOME` is set. The locks have their own test,
`locks/test/test_hold.sh`, and the render tool has `claude/render/claude-render selftest`.

## Reporting a vulnerability

Report privately through this repository's private vulnerability reporting (the Security tab, "Report
a vulnerability"). Do not open a public issue for a vulnerability. If the button is not there, open
an issue that says only that you have a security report, with no details, and wait for a reply.
Include the version, the platform and the steps to reproduce.

Response targets are in [`MAINTENANCE.md`](MAINTENANCE.md). The maintainer decides whether a report
is accepted, and publishes a fix and a note in [`CHANGELOG.md`](CHANGELOG.md) when one is made.

## Out of scope

- Compromise of your operating system, your account, your Git host or your administrator rights
- What a model or an agent does outside the check, including what it sends to its provider
- A command you put into a check yourself
- Use of Foreman to avoid an obligation to an organisation you are accountable to
