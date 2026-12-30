# Troubleshooting

## Dispatch

| Message or sign | Cause | What to do |
|---|---|---|
| `E-CONFIG-NONE` | no configuration file was found | run `dispatch/dispatchctl init`, or name one with `--config` |
| `E-CONFIG-UNREADABLE` | a named file is missing, or a variable is set and empty | fix the path or unset the variable |
| `E-CONFIG-JSON`, `-TYPE`, `-VERSION`, `-UNKNOWN-KEY` | the file is wrong. The message names the file and the key | compare with [configuration](configuration.md) |
| `E-SEAL-DEAD-PATH` | the check names another effort's folder | use this effort's folder. For a sealed record, `amend-check` |
| `E-CHECK-CHANGED` | the check is not the one that was sealed | do not accept the result. Find out who edited the record |
| `already sealed` | a record is sealed once | make a new one with `--successor-of` |
| `refused: folder already exists` | the slug was used today | choose another `--slug` |
| `well-formed: False` | a form check of `RETURN.md` failed | read the five lines above it. The usual cause is a wrong `brief_sha256`, or a brief edited after the seal |
| `5_evidence_paths_resolve: False` | a checked path in the evidence does not exist. Checked: a quoted path with a folder part and an extension, such as `work/out.log`. Not checked: a bare file name such as `out.log` | fix the report, or `--waive-evidence` with a reason |
| `matched=manual` | the tool cannot compare `expect` | read the log in `artifacts/`, then `--accept-manual` with your reason |
| `matched=False` with a time limit | the check did not finish within `check_timeout_s` | make the check faster or raise the limit |
| `confirm` exits 0 but the check failed | no `--strict` | always use `--sealed` and `--strict` |
| `validate` says `is not confirmed` | there is no matching result. The message says what the last `confirm --run` recorded | do what the message says |
| `not found or unparsable` | the id is not under a configured root, or its record cannot be used | check `effort_roots` with `config --show`. If the message names a field of the record, do not accept the result |

A check cannot open a terminal, so a password prompt fails. The programs a check starts are stopped
with it at the time limit, with the exceptions listed in [`dispatch/README.md`](../dispatch/README.md).

## Locks

| Message | What to do |
|---|---|
| `E-CONFIG-NONE` | run `hold init`, or set `FOREMAN_HOLD_ROOT` |
| `CONFLICT` | somebody holds the key, or a mutex or a hold folder is in the way. Do not proceed. The message says which |
| `CONFLICT` that names a `.reclaim.` folder | another `hold` command is changing the hold, or a stopped command left the folder (see "The mutex." in [`locks/README.md`](../locks/README.md)). Remove it only when no `hold` command for the key and no helper of one is running. "The mutex." there gives the check |
| `no readable meta.json` | an `acquire` was stopped in a way with no promise, for example by `kill -9`, by a signal that `hold` does not trap, such as USR1, or by a machine that stopped, and the folder was left. An `acquire` that is still running looks the same for a moment: the folder is then a second or two old, so run `hold list` again. `hold list` shows the age and path of a left folder. It never expires. Check that no `acquire` for that key is running (`ps ax \| grep '[h]old acquire'`), then remove it: `rm -r '<lock root>/<slug>'` |
| `REFUSED` | only the holder may renew or release |
| `cannot be read or searched`, `NOT-HELD`, `CONFLICT` or a holder of `''` for a good hold, on Linux after a QUIT (`Ctrl-\`) | a QUIT to a `hold` command can cause this. Run the command again |
| `ledger not found` | the lock root does not exist. `init` creates the default one. A folder you name in `FOREMAN_HOLD_ROOT` you create yourself |

Exit 2 never means that a key is free.

## Proof

| Exit | What to do |
|---|---|
| 2 | a tool is missing or setup failed. Read the `setup:` line |
| 4 | the evidence folder cannot be written. Give `--evidence-dir` |
| 1, 3, 5, 6 | read every `FAIL[n]` line, and see [`proof/README.md`](../proof/README.md) |

## Render

| Message or exit | What to do |
|---|---|
| exit 3, `no Python 3.13 found` | install Python 3.13 |
| exit 5, `another build holds` | wait. If no build is running, remove the folder the message names |
| the environment cannot be created | set `CLAUDE_RENDER_VENV_ROOT` to a folder you may write to |
| `refused, nothing was written` | a selected file in the target was changed or deleted since the last apply. Move your edit into the module (`apply --require-main` then refuses until the change is committed and is in `origin/main`), or run `uninstall` and apply again. After that, `uninstall` puts back your edited copy. A file you had before the first apply is normally in the oldest folder under `.claude-render/backups/` that holds it. With `--require-main`, the same first line is also printed for files under `claude/` that are uncommitted, or untracked and not ignored by git, and for a clone that is not at `origin/main`. The full message names the cause |
