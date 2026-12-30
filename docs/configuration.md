# Configuration

Foreman has two configuration files, one for `dispatch/` and one for `locks/`. Both are JSON. An
unknown key is refused. There is no configuration for the proof.

## `dispatch/`

```json
{ "schema_version": 1, "effort_roots": ["~/foreman-efforts"], "abandoned_after_h": 24, "check_timeout_s": 600 }
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `schema_version` | whole number, only `1` | `1` | a file without it reads as 1, and `lint` says so |
| `effort_roots` | list of folders, at least one | required | where effort folders live. New work goes into the first. `~` expands. A relative path is taken from the configuration file's folder. Put them inside a git repository: the check runs in the repository that holds the effort folder. The starter file's `~/foreman-efforts` is not in one |
| `abandoned_after_h` | number above 0 | `24` | the age in hours after which unresolved work is `abandoned` |
| `check_timeout_s` | whole number from 1 to 86400 | `600` | the time limit of the acceptance check, in seconds |

The first source that applies is used. Files are never merged, and nothing is read from the current
folder or its parents.

1. `--config PATH`
2. the variable `DISPATCHCTL_CONFIG`
3. `$FOREMAN_CONFIG_DIR/dispatch.json`
4. `$XDG_CONFIG_HOME/foreman/dispatch.json`, or `~/.config/foreman/dispatch.json`

A file named by 1 or 2 is used or the tool stops. A variable that is set and empty stops it too.

### Commands and options

Every command takes `--config PATH`, before or after the command name, and `-h` for help.

| Command | Options | What it does |
|---|---|---|
| `init` | `--path PATH` | writes a starter file. Never overwrites |
| `config` | `--show`, or `migrate` | shows the file in use, or adds `schema_version` to it |
| `dispatch` | `--slug`, `--kind`, `--mode A\|B`, `--model`, `--agent`, `--check-cmd` (all required), `--expect JSON`, `--issue TEXT`, `--expected-min N`, `--heartbeat-max-min N`, `--root DIR`, `--dispatch-id ID`, `--successor-of ID` | creates the effort folder, a brief skeleton and the record |
| `seal` | `ID` | hashes the edited brief and prints `check_sha256` |
| `amend-check` | `ID`, `--command CMD`, `--reason TEXT` (required), `--sealed HASH` | corrects a check that names another effort's folder. Only the folder name may change |
| `list` | `--open`, `--json` | one line per record. `--open` hides `abandoned` |
| `confirm` | `ID`, `--run`, `--sealed HASH`, `--strict`, `--accept-manual REASON`, `--waive-evidence REASON` | checks the report's form. With `--run`, runs the check |
| `validate` | `ID`, `--verdict accepted\|gap`, `--reviewed-by NAME`, `--note TEXT` or `--note-file PATH` (one is required), `--sealed HASH`, `--strict` | writes `VALIDATION.md` for confirmed work |
| `audit` | | lists abandoned work |
| `lint` | | reports problems in the records |

Notes on the options of `dispatch`:

- `--mode` is `A` for a worker inside your session and `B` for a separate process.
- `--kind`, `--model`, `--agent` and `--issue` are free text that is recorded. Nothing is started.
- `--expected-min` is the expected duration in minutes, default 60. `--heartbeat-max-min` is how old
  a heartbeat may be, default 15.
- `--expect` is `{}` when you give none, which makes the result `manual`.

Notes on `confirm` and `validate`:

- `--sealed` and `--strict` need `--run` on `confirm`.
- `--waive-evidence` waives only the fifth form check, the scan for file names in the evidence.
- A `--reviewed-by` name counts for the state `accepted` or `gap` only if it starts with
  `orchestrator` and is not the worker's `--agent` value.

Exit status of `confirm --run --strict`: `0` confirmed against the hash, `3` not confirmed or no hash
given, `1` the report is malformed, `2` usage, configuration or a changed check. Without `--strict`,
`confirm` exits 0 for a well-formed report even when the check failed.

A script of your own can add options and record fields: see
[Extensions](../dispatch/README.md#extensions).

## `locks/`

```json
{ "schema_version": 1, "lock_root": "~/.local/state/foreman/holds", "default_lease_minutes": 60 }
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `schema_version` | whole number, only `1` | `1` | |
| `lock_root` | text | required | the folder of the holds. `~` expands. A relative path is taken from the file's folder. `{git_main}` is the main checkout of the repository `hold` runs in |
| `default_lease_minutes` | whole number from 1 to 1440 | `60` | the lease when the command gives none |

The first of these is used:

1. `FOREMAN_HOLD_ROOT`: the lock root itself, as an absolute path. No file is needed. The folder must exist: `hold init` does not create it.
2. `FOREMAN_LOCKS_CONFIG`: the path of a `locks.json`.
3. `$FOREMAN_CONFIG_DIR/locks.json`
4. `$XDG_CONFIG_HOME/foreman/locks.json`, or `~/.config/foreman/locks.json`

### Commands

| Command | What it does |
|---|---|
| `hold init` | writes a starter file and creates the lock root. Never overwrites |
| `hold acquire <key> <holder> <intent> [minutes]` | takes a hold |
| `hold renew <key> <holder> [minutes]` | sets a new expiry. Holder only |
| `hold release <key> <holder>` | ends the hold. Holder only |
| `hold check <key> [<key> ...]` | exit 0 if none is held live, 1 if any is |
| `hold list` | every hold, live or expired |

A lease given on the command line is from 1 to 525600 minutes. A key has two to five parts of
`A-Za-z0-9._-`, joined by `:`, does not start with a dot and is at most 200 characters long. Exit 0 done, 1 refused or held, 2 the tool could not answer.

## The proof

`proof/prove` takes these options. It reads no configuration.

| Option | Meaning |
|---|---|
| `--tool PATH` | the `dispatchctl` to test. Default: `dispatch/dispatchctl` beside `proof/` |
| `--evidence-dir DIR` | where to write the evidence. Default: `~/.local/state/foreman/proof/evidence` (under `XDG_STATE_HOME` if set) |
| `--verifier NAME` | shows what one verifier in `proof/verifiers/` does with the honest and the false result. No pass or fail |

Exit codes are in [`proof/README.md`](../proof/README.md).

## The render tool

```
claude/render/claude-render plan --profile <folder> --target <folder>
claude/render/claude-render apply --profile <folder> --target <folder> [--require-main]
claude/render/claude-render uninstall --target <folder>
claude/render/claude-render selftest
claude/render/claude-render --version
```

The launcher needs Python 3.13. It builds a small virtual environment on first use, under the folder
that `CLAUDE_RENDER_VENV_ROOT` names. Without the variable it uses `claude-render/venvs` under
`$XDG_CACHE_HOME`, or under `~/.cache`. A profile is a folder with a `profile.yaml`. See
[`claude/render/README.md`](../claude/render/README.md).
