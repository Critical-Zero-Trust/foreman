# Foreman

Foreman is for harnessing AI coding agents. One orchestrator plans and checks. Many AI workers
write. A worker's report counts only after the orchestrator has run the check again itself.

> **Preview, version 0.1.0.** Interfaces may change in any release. Nothing here has had an
> independent security review. The proof and the render tool have their own version numbers: the
> proof's is in its README, and `claude/render/claude-render --version` prints the render tool's.

## The problem

AI coding agents report "done" with confidence while the change is still wrong. A passing test run
pasted into a report is still only a claim. If you run more than one agent, you need to give work
away and get it back in a form you can check.

## The promise: no worker's "done" is accepted on its word

Foreman accepts a worker's result only when the orchestrator has run again the acceptance check it
declared when it gave the work out, and the check passed. The check is the one recorded at the seal,
compared with a hash the orchestrator kept, and it runs in the repository that the effort folder
belongs to. A result whose own report says PASS while the check fails is refused.

The effort folder is the folder of one piece of work: the brief, the record and the report. You seal
the record when you hand the work out, and you keep the hash that `seal` prints. Then
`dispatch/dispatchctl confirm <id> --run --sealed <hash> --strict` refuses a check that was edited
after the seal, and exits 3 when the check ran and did not confirm. A check that times out never
counts as a match.

`proof/prove` tests this on your machine and writes one evidence file for each of four properties.

## Quickstart

You need:

- macOS or Linux, `bash` 3.2 or later, `git`, and `python3` 3.9 or later. The dispatch ledger, the
  locks and the proof use the standard library only.
- Python 3.13 for the render tool, which installs the method into a Claude Code folder. Get it from
  python.org or your system's package manager. The tool uses `python3.13`, or `python3` when that
  is 3.13, from your `PATH`.
- No account for the proof. To run the method with real workers, Claude Code installed and a Claude
  Code account.

There is no installer. The tools run in place from a copy of the repository. Run every step of this
Quickstart in the same shell, because the first commands set `FOREMAN` and later steps use it.

```bash
git clone https://github.com/Critical-Zero-Trust/foreman
cd foreman
export FOREMAN="$PWD"
```

### 1. Run the proof

```bash
"$FOREMAN/proof/prove"
```

It uses scripted stand-in workers, so it needs no model and no network. Exit 0 means that every
property held and every negative control failed as it should. A run takes about a minute, more on a
busy machine.

Success is four lines that end in `proven`, one for each property, and then `prove: exit 0`. Some
earlier lines say `ACCEPT` or `REFUSE` on purpose. Step 0 runs each stand-in's answer alone, so most
of its lines show `check exit 1`. Step 1 accepts the honest result. Steps 3, 4 and 6, and the
`unsealed` line of step 7, are negative controls: a broken check accepts what it should refuse, or,
in step 4, refuses the honest result.
In a line such as `REFUSE not met: confirm exit 0, check exit 0, matched (confirm exit 3)`, the names
after `not met` are conditions for accepting that did not hold. Here `confirm` did not exit 0, the
check did not exit 0 and the result did not match. The number in brackets is the exit status that
`confirm` gave.
A line that ends in `confirm exit 2` means that the check did not run. `confirm` refused it first,
because the check in the record was not the one that was sealed. The line `cause: E-CHECK-CHANGED`
under it says so. The names after `not met` are then conditions that could not hold. Under other
refused results you see `cause: the check ran and failed` or `cause: timed out`.
The table in [`proof/README.md`](proof/README.md#the-four-properties) gives the expected result of every step.

### 2. Refuse a false "done" yourself

This makes a scratch repository, gives out one task, lets a pretend worker lie about it, and then
checks. Run the lines in one shell. The check runs in the git repository that holds the effort
folder, so the demo folder is made a repository first.

In `dispatch.json`, `effort_roots` lists the folders that hold effort folders. A relative path, here
`efforts`, is taken from the folder of the configuration file. `--mode A` means a worker inside your
session. `--kind`, `--model` and `--agent` are free text that is recorded, and `--issue`, left out
here, is optional. [`docs/configuration.md`](docs/configuration.md) explains every option.

```bash
mkdir -p "$HOME/foreman-demo/efforts"
cd "$HOME/foreman-demo"
git init -q
echo '{ "schema_version": 1, "effort_roots": ["efforts"] }' > dispatch.json
export DISPATCHCTL_CONFIG="$PWD/dispatch.json"

"$FOREMAN/dispatch/dispatchctl" dispatch --slug hello --kind demo --mode A --model any \
  --agent worker --check-cmd 'test -f hello.txt && echo ok' \
  --expect '{"exit": 0, "stdout_contains": "ok"}' | tee dispatched.txt
ID=$(awk '/^drafted/ {print $2}' dispatched.txt)
EFFORT=$(awk '/^drafted/ {print $3}' dispatched.txt)
```

The name of the effort folder starts with the date on your machine's clock. The `next:` line that
`dispatch` prints names `dispatchctl` without its folder, so use the full path, as below.

`dispatch` wrote a `BRIEF.md` skeleton in the effort folder, `$EFFORT`. Before you seal, edit that
`BRIEF.md` and write under its headings what the worker must do, here to create `hello.txt` in the
demo folder. For this demo, one line under `## 1. Objective` is enough, and the other headings can
stay as they are. The first two lines below add that line. The lines after them seal the record.
`seal` does not check that you edited the brief.

```bash
awk '{ print } $0 == "## 1. Objective" { print "Create hello.txt in the demo folder." }' \
  "$EFFORT/BRIEF.md" > "$EFFORT/BRIEF.new" && mv "$EFFORT/BRIEF.new" "$EFFORT/BRIEF.md"
"$FOREMAN/dispatch/dispatchctl" seal "$ID" | tee sealed.txt
HASH=$(sed -n 's/^check_sha256=//p' sealed.txt)
BRIEF=$(sed -n 's/.*brief_sha256=\([^ ]*\).*/\1/p' sealed.txt)
```

In the output of `seal`, `expected_by` is the time by which the result is expected: the time of the
seal plus 60 minutes, or plus the `--expected-min` given to `dispatch`. After that time, `list` can
show a dispatch with no report as `overdue`. Nothing is stopped.

Now play the worker. It claims success and does nothing.

```bash
printf -- '---\ndispatch_id: %s\nbrief_sha256: %s\nstatus: done\n---\n## Evidence\nThe check passed. PASS.\n' \
  "$ID" "$BRIEF" > "$EFFORT/RETURN.md"

"$FOREMAN/dispatch/dispatchctl" confirm "$ID" --run --sealed "$HASH" --strict
echo "exit $?"
```

You get `not confirmed` and `exit 3`. Above that line, `confirm` prints five numbered lines and
`well-formed: True`. They are its checks of the form of the report, listed under
[`confirm`](dispatch/README.md#confirm-id---run---sealed-hash---strict). Between them and `not confirmed`,
a line that starts with `acceptance_check exit=1` shows that the check ran and failed, and names the log
of its output. Do the work, and check again. Here `touch hello.txt` is a stand-in for the work.

```bash
touch hello.txt
"$FOREMAN/dispatch/dispatchctl" confirm "$ID" --run --sealed "$HASH" --strict
echo "exit $?"
"$FOREMAN/dispatch/dispatchctl" validate "$ID" --verdict accepted --reviewed-by orchestrator \
  --note "check run again against the kept hash" --sealed "$HASH" --strict
unset DISPATCHCTL_CONFIG
```

You get `confirmed`, `exit 0`, and a `VALIDATION.md` beside the report.
To look at the demo record later, name its configuration again:
`DISPATCHCTL_CONFIG="$HOME/foreman-demo/dispatch.json" "$FOREMAN/dispatch/dispatchctl" list`.

### 3. Keep two workers off the same thing

```bash
export FOREMAN_LOCKS_CONFIG="$HOME/foreman-demo/locks.json"
"$FOREMAN/locks/hold" init
"$FOREMAN/locks/hold" acquire repo:src:parser worker-one "rewrite the parser"
"$FOREMAN/locks/hold" acquire repo:src:parser worker-two "fix a typo"
"$FOREMAN/locks/hold" release repo:src:parser worker-one
unset FOREMAN_LOCKS_CONFIG
```

The second `acquire` is refused with exit 1, because `worker-one` holds the key. In real use, name
the holder after the task it works on, as [`locks/README.md`](locks/README.md) says.

`init` makes the folder for the holds, `~/.local/state/foreman/holds`, and writes a configuration
file that names it. The file goes to `~/.config/foreman/locks.json`, or to the path in
`FOREMAN_LOCKS_CONFIG` when that is set, as here. With `XDG_CONFIG_HOME` set and neither
`FOREMAN_LOCKS_CONFIG` nor `FOREMAN_CONFIG_DIR`, the file goes to
`$XDG_CONFIG_HOME/foreman/locks.json`. To keep the holds in another folder, change
`lock_root` in the file. A `~` there stands for your home folder.

### 4. Install the method into Claude Code

The render tool writes a `CLAUDE.md` with the rules, and the agent definitions. A profile says which
rule modules and agents to install, in a file named `profile.yaml`. The example profile,
`claude/profiles/example`, builds `CLAUDE.md` from seven modules: `header`, `scope-discipline`,
`roles-and-delegation`, `worker-brief`, `scratch-handoff`, `validation` and `token-budget`. It installs
three agents: `critic`, which tries to break a worker's report, and the workers `worker-sonnet` and
`worker-haiku`. Try it on a scratch folder first. `--target` has no default.

```bash
cd "$FOREMAN"
claude/render/claude-render plan --profile claude/profiles/example --target "$HOME/foreman-demo/claude"
claude/render/claude-render apply --profile claude/profiles/example --target "$HOME/foreman-demo/claude"
claude/render/claude-render uninstall --target "$HOME/foreman-demo/claude"
```

`plan` writes nothing under the target and shows the difference. For a new file the difference is the
whole file, so on an empty folder `plan` prints every file in full. Run it first, then `apply` into a
test folder, as above. After `uninstall`, an empty `.claude-render` folder stays in the test folder.

The Quickstart installs the example profile as it is. Its one value is a sample:
`DISPATCH_RECORD_SOURCE` is `the dispatch ledger`, a note that each agent shows as the source of your
dispatch records. To set your own,
copy the profile first, with `cp -R claude/profiles/example claude/profiles/mine`, and edit
`claude/profiles/mine/profile.yaml`. Use `claude/profiles/mine` after `--profile`
([its README](claude/profiles/example/README.md)). `--require-main`,
used below, refuses a copied or changed profile and a changed module until the change is committed and
is in `origin/main`. So install those without `--require-main`, or from a fork whose `origin/main`
holds the change. While the copy is in `claude/` and git does not ignore it, `--require-main` also
refuses every install, the example included. The text after the install commands below says how to
install with it again.

When you want the method in your real Claude Code folder, run `plan` on it and read the output:

```sh
cd "$FOREMAN"
claude/render/claude-render plan --profile claude/profiles/example --target "$HOME/.claude"
```

Only then install:

```sh
git fetch
claude/render/claude-render apply --require-main --profile claude/profiles/example --target "$HOME/.claude"
```

After `apply`, start a new Claude Code session, so that it loads the new rules and agents.

`--require-main` refuses unless your clone is at `origin/main`, as last fetched. Nothing may be
uncommitted, or untracked and not ignored by git, under `claude/`. To install with `--require-main`
while you have a copied profile such as `claude/profiles/mine`, move the copy out of `claude/` or
delete it. You can also keep it there and have git ignore it, for example with the line
`claude/profiles/mine/` in `.git/info/exclude`. An `apply` replaces a `CLAUDE.md` or an agent file of
the same name
that is already there, and keeps a copy of the old one under `<target>/.claude-render/backups/`. Once
the tool has written a file, a later `apply` refuses as a whole if you changed that file by hand. The
[render README](claude/render/README.md#what-the-commands-do) says how to go on. `uninstall` puts back
what a file held before the tool first wrote it, except a file you changed by hand: that file is left
as it is, with a message. If you go past a refusal with `uninstall` and `apply` again, the tool starts
a new record, and a later `uninstall` puts back your edited copy instead.
[To remove Foreman](#to-remove-foreman) says how to get your own file back. On first use the launcher
builds a small virtual environment under `~/.cache/claude-render/venvs`. With `XDG_CACHE_HOME` set,
it uses `$XDG_CACHE_HOME/claude-render/venvs` instead. `CLAUDE_RENDER_VENV_ROOT` names another folder.

### Work with real workers

These steps need the install into your real Claude Code folder, `$HOME/.claude`, not into the test
folder.

The installed rules keep each task in a folder `scratch/<yyyymmdd>-<slug>/` with `BRIEF.md`,
`RETURN.md` and `VALIDATION.md`. `dispatchctl` makes folders of the same shape when `effort_roots`
names `scratch`. The installed rules have the Claude Code session write the brief and check the result
itself, and they do not name `dispatchctl`. So in the steps below you run every `dispatchctl` command and
write the brief. The session only starts the worker. Run the commands in your project, which must be a
git repository of your own, in a shell where `FOREMAN` names your clone. To try the steps, a new empty
folder where you ran `git init` works. In the first line, put your project's folder in place of
`/path/to/your/project`.

```sh
cd /path/to/your/project
printf '\nscratch/\n' >> .gitignore
echo '{ "schema_version": 1, "effort_roots": ["scratch"] }' > dispatch.json
export DISPATCHCTL_CONFIG="$PWD/dispatch.json"
"$FOREMAN/dispatch/dispatchctl" dispatch --slug add-greeting --kind code --mode A --model sonnet \
  --agent worker-sonnet --check-cmd 'test -f hello.txt && echo ok' \
  --expect '{"exit": 0, "stdout_contains": "ok"}'
```

The `echo` line replaces a file named `dispatch.json`. If your project already has one, use another
name, such as `foreman-dispatch.json`, in that line and the next. The check runs against the files on
disk, so you do not have to commit `dispatch.json` or `.gitignore`.

Use your own task and your own check. `dispatch` prints `drafted`, the id and the folder. Its `next:`
line names `dispatchctl` without its folder, so use the full path, as below. The `BRIEF.md` in that
folder has seven sections. The tool has already filled sections 5 to 7. Write sections 1 to 4 with any
text editor: they hold the objective, the files to read, the limits, and what is out of scope. Then put
the id in the first line below, and seal:

```sh
ID=paste-the-id
"$FOREMAN/dispatch/dispatchctl" seal "$ID"
```

Save the `check_sha256` that it prints, for example in a file outside the effort folder. You give it
to `confirm` and `validate` after `--sealed`, and they refuse a check that was changed since the seal.
The value starts with `sha256:`.

Start a Claude Code session in your project. Ask it to start the `worker-sonnet` agent with this prompt,
with the folder and the id filled in: "Read `<folder>/BRIEF.md` and execute it. Your dispatch id is
`<id>`." The `<id>` there is the dispatch id that you put in `ID`. It is not the name of the folder, which
is the date and your `--slug`. Tell the session that you have written the brief and that you check the
result yourself.
`validate` writes `VALIDATION.md` in that folder, so also tell the session not to write that file.

The agent definitions tell the worker to begin `RETURN.md` with the id, the hash of the brief and a
status. The `brief_sha256` value is the SHA-256 of `BRIEF.md`. The worker does not see what `seal`
printed. It can hash the file itself, with `shasum -a 256` or `sha256sum`. The value that `seal` prints
after `brief_sha256=` is the same hash with `sha256:` in front. `confirm` accepts it with or without that
prefix. `status` is `done`, `partial` or `blocked`. `confirm` also needs a
`## Evidence` heading. It checks no other heading. The other headings that section 7 of the brief asks
for are for the person who reads the report:

```text
---
dispatch_id: <id>
brief_sha256: <SHA-256 of BRIEF.md, with or without the sha256: prefix>
status: done
---
## Evidence
<what the worker ran and what it saw>
```

When the worker has reported, run the check yourself. Paste the whole value of `check_sha256`:

```sh
HASH=paste-the-check_sha256
"$FOREMAN/dispatch/dispatchctl" confirm "$ID" --run --sealed "$HASH" --strict
```

If it prints `confirmed`, read the report, then record your verdict:

```sh
"$FOREMAN/dispatch/dispatchctl" validate "$ID" --verdict accepted --reviewed-by orchestrator \
  --note "read the report, check run again" --sealed "$HASH" --strict
```

If it prints `not confirmed`, do not accept the result. `validate` refuses it. Have the worker fix its
work and its `RETURN.md`, then run the same `confirm` command again. When you have finished, run
`unset DISPATCHCTL_CONFIG`.

The installed rules do not name the locks either. Run `"$FOREMAN/locks/hold" init` once first, without
`FOREMAN_LOCKS_CONFIG`. Then, before a worker edits something that another worker could edit, run
`"$FOREMAN/locks/hold" acquire <key> <holder> <intent>` as in step 3. A key is two to five parts of
letters, digits, `.`, `_` or `-`, joined by `:`, such as `repo:file:hello.txt`. Name the holder after the
task, such as `20260101-add-greeting` (a date and a task name). A key does not start with a dot and is at
most 200 characters long ([keys](locks/README.md#keys)). Run `release` with the same key and holder when
its work is accepted. A hold lasts 60 minutes unless you give another time or `renew` it.

### To remove Foreman

In a new shell, set `FOREMAN` again first: `export FOREMAN=/path/to/your/clone`, with the folder of
your clone. If `XDG_CACHE_HOME`, `XDG_CONFIG_HOME`, `XDG_STATE_HOME` or `CLAUDE_RENDER_VENV_ROOT`
was set when you installed or used Foreman, set it to the same value again too. Without the same
`XDG_CACHE_HOME` or `CLAUDE_RENDER_VENV_ROOT`, `uninstall` builds a second virtual environment in
another place. The two places are then `~/.cache/claude-render` and `$XDG_CACHE_HOME/claude-render`, or
the folders that the launcher made in the folder that `CLAUDE_RENDER_VENV_ROOT` names. If that happens, delete
both, as the list below says. Do not delete the folder that `XDG_CACHE_HOME` names or the folder that
`CLAUDE_RENDER_VENV_ROOT` names, because other files can be there.

First undo any `apply` you ran on your real Claude Code folder:

```sh
cd "$FOREMAN"
claude/render/claude-render uninstall --target "$HOME/.claude"
```

Then check your files before you delete anything, because the saved copies are inside
`~/.claude/.claude-render`. `restored` does not always mean that you have your own file back: after
`uninstall` and `apply` again, it can be your edited copy of a Foreman file. List the saved copies:

```sh
find "$HOME/.claude/.claude-render/backups" -type f | sort
```

If `find` prints `No such file or directory`, there are no saved copies. This is normal when `apply`
replaced no file. The folder names are times, so the oldest copy of a file comes first.

- **A file you had before Foreman.** Open the current file and the oldest saved copy of it. If the
  current file is not the one you want, copy the saved copy over it with `cp`. If you installed and
  removed Foreman before, look at the newer copies too. A file that `apply` never replaced has no
  saved copy.
- **A file you did not have before Foreman.** The tool created it, so no saved copy is yours. If it
  is still there after `uninstall`, delete it, or move it elsewhere to keep your changes.
- **An empty `~/.claude/agents` folder** can stay after this. If the folder is still there,
  `rmdir "$HOME/.claude/agents"` removes it only if it is empty.

In a project where you used real workers, take out what that block added. Delete the blank line and the
`scratch/` line at the end of `.gitignore`, or the whole file if you had none before. Delete the
`dispatch.json` that you made there, or the file of another name.

When your files are as you want them, delete these:

- `~/.claude/.claude-render` and the clone.
- `~/foreman-demo`.
- Any effort folders you made, such as those under `scratch/` in your project. `~/foreman-efforts` is
  the effort folder named by the starter file that `dispatchctl init` writes.
- Any configuration files you made, under `~/.config/foreman` or, with `XDG_CONFIG_HOME` set, under
  `$XDG_CONFIG_HOME/foreman`.
- `~/.local/state/foreman`, which holds the holds and the proof evidence. With `XDG_STATE_HOME` set, the
  proof evidence is under `$XDG_STATE_HOME/foreman` instead, so delete that folder too.
- `~/.cache/claude-render`. With `XDG_CACHE_HOME` set, it is `$XDG_CACHE_HOME/claude-render`. If you set
  `CLAUDE_RENDER_VENV_ROOT`, the virtual environments are the folders in that folder whose name is
  `claude-render-` and 16 characters, each a digit or a letter from `a` to `f`.

These commands delete them, except the effort folders in your project and any configuration file of
another name or place. If you kept work in `~/foreman-efforts`, move it away first. Run the commands in
the shell where you set `FOREMAN` and the other variables again. The first one goes to your home folder:

```sh
cd "$HOME"
rm -rf "$HOME/.claude/.claude-render" "$FOREMAN" "$HOME/foreman-demo" "$HOME/foreman-efforts"
rm -rf "$HOME/.config/foreman" "$HOME/.local/state/foreman" "$HOME/.cache/claude-render"
[ -z "${XDG_CONFIG_HOME:-}" ] || rm -rf "$XDG_CONFIG_HOME/foreman"
[ -z "${XDG_STATE_HOME:-}" ] || rm -rf "$XDG_STATE_HOME/foreman"
[ -z "${XDG_CACHE_HOME:-}" ] || rm -rf "$XDG_CACHE_HOME/claude-render"
X='[0-9a-f]'; X="$X$X$X$X"
[ ! -d "${CLAUDE_RENDER_VENV_ROOT:-}" ] || find "$CLAUDE_RENDER_VENV_ROOT/" -mindepth 1 -maxdepth 1 -type d -name "claude-render-$X$X$X$X" -exec rm -rf {} +
```

Delete the effort folders in your project one by
one, such as `rm -r /path/to/your/project/scratch/<yyyymmdd>-<slug>`.

Empty parent folders can stay, such as `~/.cache`, `~/.config`, `~/.local/state`, the `scratch/`
folder of your project, and `~/.claude` if it did not exist before the install. Each is safe to remove when it is empty.

## How the proof works

The proof gives scripted stand-in workers the same small task, in throwaway folders.

1. One does the work and reports done. The check is run again. It passes. The result is accepted.
2. One breaks the work and reports done, with a PASS line in its report. The check fails. The result
   is refused.
3. Five edit the record after the seal: the command, the expected output, a hand-written amendment,
   a forged result, and a forged result with an edited command. Each is refused.
4. One prints the expected text and then hangs. It is refused.

Each property also has a negative control: a deliberately broken check, for example one that trusts
the report. With it the wrong outcome happens. If a control does not fail this way, the proof is
measuring nothing, and `prove` says so with its own exit code.

The evidence goes to `~/.local/state/foreman/proof/evidence/<property-id>.json`, unless you give
`--evidence-dir`. With `XDG_STATE_HOME` set, they go to
`$XDG_STATE_HOME/foreman/proof/evidence/`. See [`proof/README.md`](proof/README.md).

## Limits

- **The proof uses scripted stand-ins.** It does not show that a model worker is honest, or that a
  check is a good check.
- **A worker who can write the record can write a result into it.** Only a `confirm --run` that you
  made yourself, against a hash you kept, is evidence.
- **The check does not run in a fresh copy of the reviewed commit.** It runs in the repository the
  effort folder belongs to, against what is on disk.
- **A worker who can write outside its own effort folder can change what the check sees.** Examples
  are a `.git` folder above the effort folder and the files that the check reads.
- **Keep effort folders inside a git repository.** With no repository above the effort folder, the
  check runs in the folder the worker writes, so the worker decides what it sees.
- **0.1 works with Claude Code only.** The rules and agent roles install into Claude Code.
- **The hash covers the command and the expected output only.** It does not cover the scripts or
  files the command reads.
- **Locks are advisory and work on one machine.** They coordinate workers who ask.
- **A command-line agent run with all tools allowed is not contained.** Deny lists match a command as
  typed, not one hidden inside a script. Protect the main branch on your Git host before you let any
  agent run unattended.
- **Platforms.** macOS is the main platform. The proof has also run in a Linux container (aarch64).
  It has not run on Linux x86_64.
- **No independent security review, audit or certification.** Foreman is not a prompt collection, not
  a framework that hides the model calls, and not a claim that agents are safe.

## What is in this repository

| Folder | What it holds |
|---|---|
| [`dispatch/`](dispatch/README.md) | The dispatch ledger: records what was given out and runs its acceptance check again |
| [`proof/`](proof/README.md) | The proof: stand-in workers and negative controls for the check |
| [`locks/`](locks/README.md) | Advisory locks, which help workers that check them keep off the same thing |
| [`claude/`](claude/render/README.md) | The method as Claude Code rules and agent roles, an example profile, and the render tool |
| [`docs/`](docs/concepts.md) | [Concepts](docs/concepts.md), [configuration](docs/configuration.md), [troubleshooting](docs/troubleshooting.md), [upgrading](docs/upgrading.md) |

Foreman is part of the Critical-Zero-Trust organisation.

## Licence

Apache-2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE). Issues are welcome. Pull requests are
not accepted (see [`CONTRIBUTING.md`](CONTRIBUTING.md)). To report a vulnerability, see
[`SECURITY.md`](SECURITY.md).
