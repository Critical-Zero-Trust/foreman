# Concepts

## Roles

| Role | What it does |
|---|---|
| **Owner** | the person. Sets the aim and approves what cannot be undone |
| **Orchestrator** | the session that plans, gives work out, runs the checks and decides |
| **Worker** | does one piece of work and reports. Its report is a claim |
| **Critic** | a fresh agent that tries to break a result. It did not write it |

The author of a change and its reviewer must not share a context.

## The effort folder

One piece of work has one folder under a configured root:

```
<root>/<yyyymmdd>-<slug>/
├── BRIEF.md        the task, written by the orchestrator
├── DISPATCH.json   the record: facts only
├── work/           the worker's notes, and HEARTBEAT
├── artifacts/      deliverables, and the logs of the check
├── RETURN.md       the worker's report
└── VALIDATION.md   the orchestrator's verdict
```

A worker starts with no memory of the conversation, so the brief must stand alone. `dispatch`
writes a skeleton with seven headings: Objective, Context, Guardrails, Out of scope, Success
criteria, Workspace and Return protocol.

## The life of a piece of work

1. `dispatch` creates the folder and the record, and declares the acceptance check.
2. The orchestrator edits `BRIEF.md`.
3. `seal` records the hash of the brief and prints the hash of the check. Keep that hash outside the
   effort folder.
4. The worker does the work and writes `RETURN.md`.
5. `confirm --run --sealed <hash> --strict` checks the report's form and runs the check.
6. `validate` records the verdict.

`RETURN.md` starts with this block, then has an `## Evidence` section:

```
---
dispatch_id: <the id in the record>
brief_sha256: <the SHA-256 of BRIEF.md as sealed>
status: done | partial | blocked
---
```

## No stored verdicts

`DISPATCH.json` holds paths, hashes, times and names. It has no status field. Every state word is
worked out from the facts each time `list` is asked.

| State | Meaning |
|---|---|
| `drafted` | not sealed yet |
| `dispatched` | sealed, no heartbeat and no report yet |
| `running` | a fresh `work/HEARTBEAT` and no report |
| `dead` | the heartbeat is older than the record allows, and there is no report |
| `overdue` | past the expected time, with no report |
| `returned` | there is a report, and no matching result of the check |
| `confirmed` | the check was run and matched |
| `accepted`, `gap` | an orchestrator's verdict is on file |
| `abandoned` | sealed longer ago than `abandoned_after_h`, with no verdict and no successor |
| `unparsable` | `DISPATCH.json` is not valid JSON, is not a JSON object, is not a regular file, or has a field of the wrong type |

The heartbeat is a file the worker touches. Only its time is read.

## The acceptance check

The check is a shell command and an expected result. It runs in the repository that the effort folder
belongs to: the nearest folder above it that holds `.git`. If there is none, it runs in the effort
folder.

`expect` may hold `exit` and `stdout_contains`. Both are compared by the tool. Any other shape, an
empty `expect` or an empty `stdout_contains` gives `manual`: it does not count as a match until the
orchestrator gives its reason with `--accept-manual`. A check that reaches the time limit never
matches.

## The hold

A hold is a lease on a named key, such as `repo:src:parser`. Making a directory is the lock, so
exactly one of several callers gets it. A hold that expired can be taken over, and that is logged.
A live hold that is not yours is never removed by a worker. See [`locks/`](../locks/README.md).

## The method and the proof

The rules in [`claude/modules/`](../claude/modules/README.md) tell the orchestrator and the workers
how to behave. Rules are advice to a model. The dispatch check is what a report cannot talk its way
past, and [`proof/`](../proof/README.md) tests it.
