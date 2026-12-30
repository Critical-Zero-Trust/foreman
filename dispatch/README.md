# Dispatch ledger: `dispatchctl`

A record of each task you hand to a worker (a "dispatch"), and a command that re-runs the check
you declared before a result counts. It needs `python3` (standard library only) and `bash`.
It makes no network call. A check does what you write in it.

Two rules hold it together:

* **No stored verdicts.** `DISPATCH.json` holds facts only: paths, hashes, timestamps, a role
  name. There is no status field that can fall out of step. Each state is worked out from the
  facts every time you ask.
* **Confirmation is a new run.** `confirm` never takes a worker's word for success. It runs the
  acceptance check itself.

## Run it

    dispatch/dispatchctl init
    dispatch/dispatchctl dispatch --slug fix-a --kind code --mode A --model sonnet \
        --agent worker --check-cmd "python3 -m unittest" --expect '{"exit":0}'
    dispatch/dispatchctl seal <id>
    dispatch/dispatchctl confirm <id> --run --sealed <hash> --strict
    dispatch/dispatchctl validate <id> --verdict accepted --reviewed-by orchestrator \
        --note "read the diff" --sealed <hash>

`init` writes a configuration whose effort folder is `~/foreman-efforts`, which is not inside a git
repository. For real work, set `effort_roots` to a folder inside one: the check runs in the repository
that holds the effort folder, and with none above it the check runs in the folder the worker writes.

Edit `BRIEF.md` in the new folder before you run `seal`. Keep the `check_sha256` that `seal` prints:
it is the `<hash>` in the later commands. Run `confirm` after the worker has done the task and
written `RETURN.md`.

## Files

- `dispatchctl`: a bash wrapper that runs `dispatchctl.py`.
- `dispatchctl.py`: the tool.
- `examples/`: configuration files the tests load. A file in `examples/refused/` must be refused
  with the error code that starts its name.
- `test/`: `python3 -m unittest discover -s dispatch/test`. The tests take several minutes.
- `smoke/smoke.sh`: an end to end test on throwaway folders and made-up records.

## Configuration

One JSON file holds the configuration:

```json
{ "schema_version": 1, "effort_roots": ["~/foreman-efforts"], "abandoned_after_h": 24, "check_timeout_s": 600 }
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `schema_version` | whole number, only `1` | `1` | a file without it reads as 1 and is reported as `L-D7 [info]` |
| `effort_roots` | list of text, at least one | required | the folders that hold dispatch folders. New dispatches go to the first. `~` expands. A relative path is taken from the configuration file's folder |
| `abandoned_after_h` | number above 0 | `24` | age after which an unresolved dispatch is `abandoned` |
| `check_timeout_s` | whole number, 1 to 86400 | `600` | time limit for the acceptance check |

The first source that applies wins. Files are never merged. Nothing is read from the current
folder or its parents.

1. `--config PATH`
2. `DISPATCHCTL_CONFIG`
3. `$FOREMAN_CONFIG_DIR/dispatch.json`
4. `$XDG_CONFIG_HOME/foreman/dispatch.json`, or `~/.config/foreman/dispatch.json`

A file named by 1 or 2 is used or the tool stops. A variable that is set but empty names no
readable file and stops it too (also an empty `FOREMAN_CONFIG_DIR`). Only 3 and 4 are searched.

No command writes a configuration file except `init` and `config migrate`. Every refusal is exit
2 and names the file and the key, never a value: `E-CONFIG-NONE`, `E-CONFIG-UNREADABLE`,
`E-CONFIG-JSON` (also duplicate keys, `NaN`, `Infinity`), `E-CONFIG-TYPE` (also a blank root or
one with NUL), `E-CONFIG-VERSION`, `E-CONFIG-UNKNOWN-KEY`, `E-CONFIG-UNWRITABLE`.

- `init [--path P]` writes a starter file (at `P`, else the file named by `--config` or
  `DISPATCHCTL_CONFIG`, else the first folder of steps 3 and 4). It never overwrites.
- `config --show` prints the file, which step chose it, and the values in use.
- `config migrate` adds `schema_version` to an existing file and changes nothing else.

## The five check rules

1. **The check runs where the work is.** Its working folder is the nearest folder above the
   dispatch folder that holds a `.git` folder, or a `.git` file that starts with `gitdir:`. The
   dispatch folder itself is never taken as the repository, so a `.git` that the worker makes in it
   is ignored. A git worktree is its own root. With no repository above the dispatch folder, the
   check runs in the dispatch folder.
2. **The check can be bound at the seal.** `seal` prints a hash of the check. `--sealed` compares
   it before anything runs.
3. **`confirm --strict` tells you by its exit status.** 3 means the result is not confirmed.
4. **A check that times out never matches.**
5. **An empty expected output is not a match.** It needs your own acceptance.

## Commands

### `dispatch`

    dispatch --slug <s> --kind <k> --mode A|B --model <m> --agent <type> --check-cmd <cmd>
             [--expect <json>] [--issue <ref>] [--expected-min <n>] [--heartbeat-max-min <n>]
             [--root <dir>] [--dispatch-id <id>] [--successor-of <id>]

Creates `<root>/<yyyymmdd>-<slug>/{work,artifacts}`, a `BRIEF.md` skeleton with seven headings
(Objective, Context, Guardrails, Out of scope, Success criteria, Workspace, Return protocol) and
`DISPATCH.json`. It refuses if the folder exists, if `--check-cmd` is empty, or if the command
names a path in another dispatch's folder (see "Dead paths"). The record is not sealed yet and
shows `drafted` until you edit `BRIEF.md` and run `seal`. `--mode` is `A` for a worker inside your
session and `B` for a separate process.

`--slug` and `--dispatch-id` must each be one name. A value that is empty, is `.` or `..`, or
holds `/`, a newline or NUL is refused with `E-BAD-NAME`, exit 2, and nothing is written.

### `seal <id>`

Hashes `BRIEF.md` into `brief_sha256` and sets `dispatched_at` and `expected_by` (now plus
`--expected-min`, default 60). It refuses if already sealed, if `BRIEF.md` is missing, or on a
dead path. After the `sealed` line it prints `check_sha256=<hash>`, a hash of the check (`command`
and `expect`). Keep it outside the dispatch folder. `seal` does not check that you edited
`BRIEF.md`. It accepts the bare skeleton.

### Dead paths

`dispatch` and `seal` split the command on whitespace. For each part that names a path under one
of `effort_roots` (absolute, or relative to the git root), the folder after the root must be this
dispatch's own folder. Otherwise the command is refused with `E-SEAL-DEAD-PATH`, exit 2, and
nothing is written. Such a check could never match. A file that does not exist yet, inside the
right folder, is fine.

### `amend-check <id> --command <cmd> --reason <text> [--sealed <hash>]`

Corrects a sealed check that names a dead path. It writes a second fact,
`acceptance_check_amended`, beside the untouched original. `expect` is always copied from the
sealed check. An amendment changes where the check looks, never what passing means. It refuses:

- the dispatch is not sealed yet,
- `E-AMEND-NOT-NEEDED`: the sealed command names no dead path,
- `E-SEAL-DEAD-PATH`: the new command still names one,
- `E-AMEND-CHANGES-MORE-THAN-PATH`: anything differs but the folder name in such a path. Every
  difference is printed.

`confirm --run` then runs the amended command.

### `list [--open] [--json]`

One line per dispatch: `<state> <id> <kind> <mode> <folder> <age>`. `--open` hides `abandoned`
records. A folder without `DISPATCH.json` is ignored.

Every field that the tool reads has one type, checked when the record is read. `dispatch_id` is text and
is required. A record with a field of the wrong type is `unparsable`: its line in `list` ends with the
name of the field, `confirm` and `validate` refuse it (exit 2), and the other records are listed as
usual. `dispatch` refuses to write such a record.

| State | When |
|---|---|
| `drafted` | not sealed yet |
| `dispatched` | sealed, no `work/HEARTBEAT`, not past `expected_by`, no `RETURN.md` |
| `running` | `work/HEARTBEAT` changed within `heartbeat_max_age_min`, no `RETURN.md` |
| `dead` | `work/HEARTBEAT` is older than that, no `RETURN.md` |
| `overdue` | past `expected_by`, no `RETURN.md` |
| `returned` | `RETURN.md` exists and no matching result is recorded |
| `confirmed` | the record holds a result that matched |
| `accepted` | `VALIDATION.md` says `verdict: accepted`, with `author_role: orchestrator` and a `reviewed_by` that starts with `orchestrator` and is not the worker's role name |
| `gap` | as `accepted`, with another verdict |
| `abandoned` | sealed longer ago than `abandoned_after_h`, not `accepted` or `gap`, and no other record names it in `successor_of` |
| `unparsable` | `DISPATCH.json` is not valid JSON, is not a JSON object, is not a regular file, or has a field of the wrong type |

### `confirm <id> [--run [--sealed <hash>] [--strict]]`

First it checks the return:

1. `RETURN.md` exists and is a file.
2. Its `dispatch_id` matches the record.
3. Its `brief_sha256` matches the record and the `BRIEF.md` on disk (with or without the `sha256:`
   prefix).
4. `status` is `done`, `partial` or `blocked`.
5. Each path found under `## Evidence` exists, seen from the dispatch folder, the git root or a
   folder the check changes into with `cd`. This is a rough scan of the text. With no path found
   it passes. `--waive-evidence <reason>` waives this item only and records the reason.

A `blocked` return stops here. It is never confirmed.

With `--run` it runs the check under `check_timeout_s`, saves the output to
`artifacts/acceptance.<utc>.log` (never overwriting a log) and writes `acceptance_result`,
`confirmed_at` and `return_sha256`. It compares the result itself only when `expect` uses just
`exit` and `stdout_contains`. Any other shape, an empty `expect` and an empty `stdout_contains`
are `manual`. You compare the log yourself and pass `--accept-manual <reason>`, which is recorded.
A check that hits the time limit never matches, whatever it printed, and `--accept-manual` does
not change that. `confirm` never writes a state word.

### `validate <id> --verdict accepted|gap --reviewed-by <name> (--note <text> | --note-file <path>) [--sealed <hash>] [--strict]`

It refuses unless the record holds a matching result of a check that finished in time. The refusal says
what the record holds: no result, or what the last `confirm --run` recorded. A later `confirm --run --sealed`
removes the earlier result before it goes on. If it then stops without recording a new one, for example
because `artifacts` became a link and the check was not run, `validate` says that it is not confirmed
yet. Then it writes `VALIDATION.md` and sets
`validation` in the record. If `VALIDATION.md` is a symbolic link it refuses with `E-SYMLINK`,
exit 2, and writes nothing. If `VALIDATION.md` is something other than a file, it refuses too.

`--note` is always the text of the note, even when it names a file. `--note-file` reads the note from a
regular file. It refuses a symbolic link, a named pipe, a folder or a missing file.

`validate` checks that it can write both `VALIDATION.md` and `DISPATCH.json`, and writes both in full
beside their places, before it puts either in place. `VALIDATION.md` goes first. If the record then
cannot be put in place, `validate` puts the old `VALIDATION.md` back, or removes the new one if there
was none. It says `refused`, exit 2, and neither file has changed. If it cannot put the file back, it
says `error:` instead and names the file to check by hand, exit 2.

The write is all or nothing under Ctrl-C, Ctrl-\, TERM and HUP. `validate` holds these signals back while
it writes, until both files are new or both are as before, and then acts on them. It can then end without
its `wrote` line although both files are new. TERM, HUP and Ctrl-\ have their usual effect, so one that
arrives during a write whose put-back failed ends `validate` without the `error:` line. Check both files
by hand then.

Once the tool has started, a Ctrl-C ends it with the line `interrupted: stopped by Ctrl-C`. The tool
then ends by the signal itself, so a shell shows status 130 and a script that called it stops. A Ctrl-C
while Python starts or imports the module shows Python's own traceback. If a put-back had failed, the
`error:` line comes before the `interrupted:` line. A Ctrl-C before the tool has started, or when its
work is already done, can end it with no message, and the shell still shows 130. In rare cases a Ctrl-C
while Python starts or imports the module leaves it waiting without end. `kill <pid>` then stops it, and
`kill -9 <pid>` if that does not.

`kill -9`, or anything else that stops `validate`
between the two moves, can leave `VALIDATION.md` in place while the record does not name it, and `list`
shows `confirmed`. Run `validate` again to repair this. Such a stop during the write can also leave
temporary files named `.write-*` in the effort folder. They are safe to delete. A worker who can write
the effort folder can still change either file while `validate` runs, or after it.

The tool writes `BRIEF.md`, `DISPATCH.json` and `VALIDATION.md` to a temporary file and moves it
into place. A symbolic link at one of these names is replaced or refused, never written through.
If `artifacts/` is a symbolic link, `confirm --run` refuses with `E-SYMLINK`, exit 2, and saves no
log and no result. It refuses in the same way, without that code, if `artifacts` is not a folder. It
looks before the check runs and again before it saves the log.

A file or folder that the tool cannot read or write is refused in one line that begins `refused:`,
exit 2.

The tool opens `DISPATCH.json`, `RETURN.md`, `BRIEF.md`, `VALIDATION.md` and the note file without
waiting, and takes the type from the file it opened. A named pipe in one of these places does not stop
it, also when it is swapped in while the tool runs. A `VALIDATION.md` that is a symbolic link is not
believed.

### `audit`

Prints every `abandoned` dispatch and their count.

### `lint`

Findings (exit 1): `L-D1` unreadable JSON, `L-D3` no check command, `L-D4` unsealed for over an
hour. Warnings and notes do not change the exit status: `L-D5` a sealed check names a dead path
(a note when a good amendment corrects it), `L-D6` the amendment still names one, `L-D7` the
configuration has no `schema_version`, `L-D8` an amendment whose hash does not match it.

## Binding the check: `--sealed`

The record is a file the worker may be able to write, so the check in it could be changed after
the seal. The binding is opt-in and uses a hash that you keep:

- `seal` prints `check_sha256=<hash>`. `amend-check` prints a new one for the amended check. Pass
  the one for the check that `--run` will run.
- `confirm --run --sealed <hash>` hashes the check before it runs it. If it differs it prints
  `E-CHECK-CHANGED`, runs nothing, records `{matched: false, check_changed: true}` and exits 2.
  The earlier result is removed first, so a run that stops after that leaves none behind.
- `validate --sealed <hash>` refuses unless the recorded result is for that check.
- Without `--sealed` both print `check not verified against a seal`.
- `amend-check --sealed <hash>` refuses if the sealed check no longer has that hash. Without it,
  compare the printed `amended_from_check_sha256` with the hash you kept.

| `confirm --run --strict` exits | Meaning |
|---|---|
| `0` | confirmed against the hash given with `--sealed` |
| `3` | not confirmed: the check did not match or is `manual`, the return is `blocked`, or no `--sealed` was given |
| `1` | the return is malformed |
| `2` | usage or configuration, including `E-CHECK-CHANGED` |

`validate` exits 2 for a dispatch that is not confirmed. For a confirmed one, `--strict` without
`--sealed` writes nothing and exits 3. `--sealed` and `--strict` on `confirm` need `--run`.
Without `--strict`, `confirm` exits 0 for a well-formed return even when the check failed.

## Limits

**A worker who can write the record can write a result into it,** with the right hash, and `list`
and `validate` only read the record. The only evidence is a `confirm --run --sealed <hash>
--strict` that you ran yourself, with a hash you kept yourself.

The hash covers `command` and `expect` only. It does not cover the scripts or files the command
reads, the folder it runs in or `check_timeout_s`. A worker who can write outside its dispatch
folder, for example a `.git` above it or a file the check reads, can change what the check sees.
With no repository above the dispatch folder, the check runs in the folder that the worker writes.
Name the scripts and inputs of a sealed check by paths the worker cannot write.

The check does not run in a fresh checkout. It runs on what is on disk.

The check runs in a session of its own. At the time limit, or when `confirm` gets Ctrl-C,
Ctrl-\, a closed terminal or a plain `kill`, every process of that session is killed. What
`confirm` cannot stop:

* a program that moved itself to another session, and work handed to a service such as Docker,
* a program that runs as another user, for example under `sudo`: `confirm` prints a warning with
  its process number,
* anything, when `confirm` itself is killed with `kill -9`,
* Ctrl-Z pauses `confirm` but not the check: the time goes on counting, and a check past its
  limit is stopped when `confirm` resumes,
* a program left in the background, its output sent elsewhere, by a check that ended in time,
* rarely, on macOS, a chain of programs that each start the next and end at once,
* on Linux without `/proc`, stopping takes longer and can give a false warning.

A check cannot open `/dev/tty`, so a password prompt that uses it (`ssh`, `sudo`) fails.

## What a worker writes

Put these lines in the instructions of your workers. The tool reads the time of `work/HEARTBEAT`
and reads `RETURN.md`. It does not read `work/STATUS.json`, which is there for people.

> **Heartbeat.** After each step, `touch work/HEARTBEAT`. Only its time is read. Without a fresh
> heartbeat or a `RETURN.md` the dispatch shows as `dead`.
>
> **Status.** At each phase change, write `work/STATUS.json` as
> `{"phase": "<name>", "step": "<what happened>", "ts": "<UTC time>"}`.
>
> **Return.** `RETURN.md` starts with:
> ```
> ---
> dispatch_id: <the id in your brief>
> brief_sha256: <sha256 of the BRIEF.md you were given>
> status: done | partial | blocked
> ---
> ```
> then `## Status`, `## What was done`, `## Evidence`, `## Deviations`, and `## Blockers` (only if
> status is not done).

## Extensions

A script of your own can add to the tool without a change to `dispatchctl.py`. It imports the
file, subclasses `Extension` and passes one object to `main(extension=...)`. There are six hook
points. Each does nothing until you set it.

| Hook point | What it does |
|---|---|
| `folder_options` | option names, such as `--project`. When the check command holds one, followed by a space and a folder, `confirm` also looks for evidence paths in that folder, as it does for `cd` |
| `add_arguments(command, parser)` | adds options to the parser of a subcommand. The tool calls it for `dispatch` only |
| `record_fields(args)` | returns extra keys for a new record. `dispatch` calls it before it writes anything |
| `seal_fields(record)` | returns keys that `seal` sets on the record |
| `lint(record)` | returns extra findings for one record, as `(code, text)` pairs. A finding makes `lint` exit 1 |
| `audit_lines()` | returns extra lines that `audit` prints at its end |

A key that you return replaces a built-in key of the same name, so choose names of your own.

A minimal example, saved as `mine.py` in the folder above `dispatch/`:

```python
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "dispatch"))
import dispatchctl


class Mine(dispatchctl.Extension):
    def add_arguments(self, command, parser):
        if command == "dispatch":
            parser.add_argument("--ticket")

    def record_fields(self, args):
        return {"ticket": args.ticket}


sys.exit(dispatchctl.main(extension=Mine()))
```

Then run `python3 mine.py dispatch --ticket 42 ...` with the other options of `dispatch`.

## Smoke test

`dispatch/smoke/smoke.sh` uses a throwaway folder and its own configuration for each step, so it
reads none of your records. Results go to `smoke/out/`. It covers: dispatch and seal, every
state in `list`, the confirm cases, `validate`, the made-up records in `smoke/fixtures/`, the
dead path refusal and `amend-check`.
