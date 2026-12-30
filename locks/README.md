# Locks: advisory holds for several agents on one machine

`hold` lets agents (or people) say "I am working on this" before they touch a shared
object, and lets the others see it. A hold is a lease on a named key. It is advisory: it
coordinates workers who ask. It does not stop one who does not.

No daemon and no network. The tool is one bash script that needs bash (3.2 or later),
`git` (for `{git_main}` only) and `python3`. It runs on Linux and macOS.

## Scope

The lock is a `mkdir` on a local file system, so it coordinates workers **on one machine
only**. A folder that is synchronised between machines does not change that: two machines
can take the same hold at the same time.

## Quick start

`hold` is the script in this folder. There is no installer, so run it by its path. From this folder:

```bash
./hold init
./hold check   repo:src:parser
./hold acquire repo:src:parser 20260101-parser-fix "rewrite the tokenizer"
./hold renew   repo:src:parser 20260101-parser-fix
./hold release repo:src:parser 20260101-parser-fix
./hold list
```

The rest of this file writes `hold` for short.

`init` writes `locks.json` and creates the lock root. `check` exits 0 when nobody holds the key.
If you already ran `init` without `FOREMAN_LOCKS_CONFIG`, as the Foreman README's Quickstart says for
real workers, skip it. It would stop with `a configuration already exists`.

Check before you change a shared object. If `check` or `acquire` reports a live hold that
is not yours, do not proceed.

| Exit | Meaning |
|---|---|
| 0 | done. For `check`, no key is held live |
| 1 | refused: held by someone else (`CONFLICT`, `REFUSED`), a mutex of the key that is in use or was left by a killed command (`CONFLICT`), a hold folder with no readable `meta.json` (`CONFLICT`), not held (`NOT-HELD`), or `check` found a live hold (`HELD`) |
| 2 | the tool could not answer or act: bad arguments, no configuration, a missing or unreadable lock root, a hold that cannot be changed |

Exit 2 never means free. Stop and fix the cause.
A command that a signal stops exits with a status above 128, or with status 2 when the signal stopped
a Python helper of `hold` first (a Ctrl-C during `list` can). Either way, run `check` to see the state of
the key.

## Keys

`part:part[:part[:part[:part]]]`, two to five parts of `A-Za-z0-9._-`. No slash, no space.
A key must not start with a dot, and is at most 200 characters long: every verb refuses it with exit 2.
The directory name of a hold (the slug) is the key with every `:` replaced by `~`.
The whole key is tested, so a key with a newline is refused.

| Key | Meaning |
|---|---|
| `repo:file:README.md` | one file of a repository |
| `repo:src:parser` | one source folder |
| `repo:branch:fix-login` | one branch that a worker owns |
| `doc:page:install-guide` | one document |
| `db:schema:orders` | one database schema |
| `host:service:web-01` | one service on one machine |

Choose keys as narrow as the work. When a worker needs several keys, it takes them in
alphabetical order, which prevents two workers waiting on each other.

The holder name must be traceable to one thread of work. Where there is a task folder,
use `<yyyymmdd>-<task-slug>`.
The holder and the intent are one line each. A newline or a carriage return in either is
refused (exit 2).

## Configuration

The lock root is never guessed. The first of these is used:

1. `FOREMAN_HOLD_ROOT`: the lock root itself, as an absolute path. No file is needed.
2. `FOREMAN_LOCKS_CONFIG`: the path of a `locks.json`.
3. `$FOREMAN_CONFIG_DIR/locks.json`
4. `$XDG_CONFIG_HOME/foreman/locks.json`, or `~/.config/foreman/locks.json`

With none of them, `hold` stops with `E-CONFIG-NONE`. A file that is named is used or the
tool stops. A config folder that cannot be searched, at any level of its path, stops the
tool too. A `FOREMAN_CONFIG_DIR` that has no `locks.json`, a mistyped one included, is
passed over and the next step is searched. The lock root must exist and be readable. Only `hold init` creates one.
`hold init` never overwrites a configuration, and refuses when one is already found.

```json
{ "schema_version": 1, "lock_root": "~/.local/state/foreman/holds", "default_lease_minutes": 60 }
```

| Key | Type | Meaning |
|---|---|---|
| `schema_version` | integer, default 1 | only 1 is accepted |
| `lock_root` | text, required | `~` expands, a relative path is relative to the file, and `{git_main}` is the main checkout of the repository `hold` runs in |
| `default_lease_minutes` | integer 1 to 1440, default 60 | lease when the command names none |

An unknown key is refused (`E-CONFIG-UNKNOWN-KEY`), as are a wrong type or value
(`E-CONFIG-TYPE`), another version (`E-CONFIG-VERSION`), invalid JSON (`E-CONFIG-JSON`)
and a file that cannot be read (`E-CONFIG-UNREADABLE`). Examples are in
[`examples/`](examples/). Files the tool must refuse are in `examples/refused/`.

Put the lock root **outside every git repository** where you can. A tracked folder is
copied into each `git worktree`, so a hold taken in one copy is invisible in another. If
the ledger has to live in the repository, use `{git_main}` so that every worktree uses the
main checkout's folder.

A lease given on the command line is a whole number of minutes from 1 to 525600.

## The ledger

```
<lock root>/
├── <slug>/meta.json    one directory per hold, removed at release
└── RECLAIM.log         one line each time an expired hold is taken over
```

`meta.json`:

```json
{
  "key": "repo:src:parser",
  "holder": "20260101-parser-fix",
  "intent": "rewrite the tokenizer",
  "acquired_at": "2026-01-01T14:03:00Z",
  "lease_expires_at": "2026-01-01T15:03:00Z",
  "renewals": 0
}
```

Times are UTC, ISO 8601 with `Z`. Only an expiry written exactly in that form can expire.
A missing or malformed one counts as live.

One directory per hold, not one shared file: two writers of one file can each read, then
write, and lose a hold. `mkdir` succeeds for exactly one caller, so the directory is the
lock and `meta.json` only describes it. Never check first and create second.

## Lifecycle

**Acquire.** `mkdir` of the slug, then `meta.json`. If the directory exists and the lease is
live, the answer is `CONFLICT`. For a moment after `mkdir` there is no `meta.json` yet. That
is not an expired hold: `hold` waits up to 1 s for it (10 times 0.1 s), and if it never
appears reports a conflict and reclaims nothing.

**A hold folder with no readable `meta.json`.** It can be left by an `acquire` that is stopped in a
way with no promise (see "The mutex." below), for example by `kill -9`, by a signal that `hold` does
not trap, such as USR1, or by a machine that stops. `list` shows it as
`LIVE <key>: no readable meta.json`, with its age and its path. It never expires, and no verb removes
it: `acquire` answers `CONFLICT`, `check` reports `HELD` by `''`, and `renew` and `release` answer
`NOT-HELD` when `meta.json` is missing or has size 0 (a named pipe or a device has size 0), and `REFUSED`
when it has a size but cannot be read as a hold.
An `acquire` that is still running looks the same for a moment: the folder is then a second or two
old, so run `hold list` again. Check that no `acquire` for that key is running, then remove the folder that `list` names:

```bash
ps ax | grep '[h]old acquire'
rm -r '<lock root>/<slug>'
```

**Renew.** Holder only. The expiry is set from now and `renewals` goes up by one.

**Release.** Holder only. The directory is renamed to `.released.<slug>.<pid>`, then removed. The
name starts with a dot, so no key can have it and `list` does not show it. If it
cannot be renamed, `release` stops with exit 2 and the hold stays.

**The mutex.** `renew` and `release` take a per-key mutex, the directory `.reclaim.<slug>`, before
they read the holder, and keep it until the hold is written or moved. The takeover of an expired hold
takes the same one. `renew` and `release` wait about 5 s for it (51 tries) and the takeover makes 20 tries,
all longer under load. Then, if the mutex is still there, they report `CONFLICT` and name it. If it goes
just as the wait ends, the takeover reports the hold as held. In that case `renew` and `release` stop with
`cannot make <mutex>` and exit 2. They have changed nothing, and running the command again is right.

For a stopped command there is one promise. A command that one INT (Ctrl-C), QUIT (`Ctrl-\`), TERM or
HUP stops removes its own mutex, as long as its standard error is not a pipe with no reader. The first
of these makes it ignore all four while it leaves. The four are also ignored, and the command goes on,
when they arrive during any attempt to make the mutex, in `renew`, `release` or the takeover, while
the mutex is removed, or in one of three windows: from
just before the `mkdir` of a hold folder until the `ACQUIRED` line is printed, from just before
`renew` writes the hold until the `RENEWED` line is printed, and from just before `release` moves the
hold folder until the `RELEASED` line is printed. So a `renew` or `release` that one of the four stops
either changed nothing or prints its line. If a command fails inside a window, the hold is unchanged
and it prints an error line, unless a signal stops it first. A Ctrl-C can make a helper of `hold`
print a Python traceback or "Fatal Python error" lines, and the rule about the line and the change
still holds.

The promise has one exception, seen with bash 5.2.37 on Linux. A signal that arrives while bash reads a
command substitution can make bash fail with a parse error. `hold` can then go on and finish, with the
signal lost. This was seen with HUP and QUIT during a takeover and with INT during `renew`. It can also stop
without removing its mutex. In 10,000 runs that sent one HUP to a takeover of an expired hold, one run left
the mutex. In 5,000 runs with TERM, none did. A small test script without Foreman code did not show the
fault with bash 3.2.57 on macOS. If a mutex is left, `renew`, `release` and the takeover name it, and you
remove it as described below.

Any other stop has no promise. Examples are a signal that `hold` does not trap, such as USR1, ALRM or
PROF, alone or with a second signal, `kill -9`, a standard error that is a pipe with no reader, and a
machine that stops. Such a stop can leave the mutex, leave a hold folder with no `meta.json`, or make
the change without printing its line. Run `check` to see the state of the key. With a mutex left,
`renew` and `release` of a hold of that key, and the takeover of an expired one, answer `CONFLICT` and
name the folder. Remove it by hand only when no `hold` command for the key, and no helper of one, is
running. A helper is an `mv` or a Python process whose arguments name the hold folder. To end a command
that stalls in a window, use `kill -9`. It leaves any mutex in place, and a helper can go on after it.
Which signals stop a write that blocks depends on the shell.

To look for a running command and a helper, search for the key and for the slug. A `hold` command has the
key in its arguments, and a helper has the slug. Do not search for a path, because a symbolic link can
give the lock root a second path. On a file system that ignores case, as macOS does by default, keys that
differ only in case are one hold. So the search ignores case. For the key `repo:src:x`:

```bash
ps axww | grep -i -e '[r]epo:src:x' -e '[r]epo~src~x'
```

The brackets around the first letter keep the search from finding itself. Each line it prints is a
process that names the key or the slug. The search can also list a command of the same key in another lock
root, or of a longer key, and if you cannot tell such a line from your own, wait. `ps` is in the `procps`
package on Debian and Ubuntu, and a small image can lack it. On Linux without `ps`, this prints a file name
for each such process:

```bash
grep -ails -e '[r]epo:src:x' -e '[r]epo~src~x' /proc/[0-9]*/cmdline
```

**Reclaim an expired hold.** `acquire` does it, under the per-key mutex, and reads the lease again
inside the mutex. It appends a line to
`RECLAIM.log`, renames the directory to `.stale.<slug>.<pid>`, removes it and takes the key
with a normal `mkdir`. Without the second read, a slow worker can remove the hold that a
faster one has just taken. It gives up after 20 attempts. Only the process that made a mutex
removes it, because a mutex cannot show whether its maker has died or only stalled. A child process of
`hold` that gets a signal only exits, and leaves the mutex to `hold`.

**What the locks defend, and what they do not.** While a lease is live, `acquire` refuses the key,
and `renew`, `release` and the takeover of an expired hold never change a hold at the same time,
unless one of them is stopped in a way with no promise (see "The mutex."). This holds on one machine, among workers that use `hold` with the same lock root. The locks are advisory:
a worker that does not ask is not stopped. A holder name is not proved, so a worker that gives another
holder's name can renew or release that hold. A worker whose lease has expired can lose the key while
it is still working, and is not told until it runs `renew` or `release`. Renew before the lease ends.

**A live hold you do not own is never removed by a worker.** Ask the person who owns the
repository. The tool has no command for it.

## Test

```bash
bash test/test_hold.sh
```

It runs in a scratch folder with a scratch `HOME`. It includes eight processes racing for
one key, and a negative control: the same race against `test/hold-naive`, a copy that
tests and then creates, which must produce more than one winner.
The test takes several minutes.
