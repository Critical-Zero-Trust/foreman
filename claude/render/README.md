# `claude-render`

Builds the rule file, the agent files and the project-rule files of a Claude Code home folder from a set of
modules and one profile.

## When to use it, and when not

Use it after you change a module, an agent or a profile, to see and then install the result. Do not edit the
installed files by hand: put the change into a module or a profile and render again. It does not touch
`settings.json`, hooks or anything outside the target folder.

## Install and run

Nothing to install: Python 3.13, standard library only, an empty hash-pinned `requirements.txt`. The launcher
builds its environment under `$CLAUDE_RENDER_VENV_ROOT`. If that is not set, it uses `claude-render/venvs` under
`$XDG_CACHE_HOME`, or under `~/.cache`.

In the commands below, `claude-render` is the path of the launcher in this folder. `profiles/example` is relative to
the folder that holds `modules/`, `agents/` and `profiles/`, so run the commands there. In the Foreman repository that
folder is `claude/`, and the launcher is `render/claude-render`: for example
`render/claude-render plan --profile profiles/example --target /path/to/out`.

```
claude-render plan --profile profiles/example --target /path/to/out
claude-render apply --profile profiles/example --target /path/to/out
claude-render uninstall --target /path/to/out
claude-render selftest
```

To write into your real home folder, run `plan` first, read the difference, then run `apply --require-main`.
`--target` has no default. `--require-main` refuses a copied or changed profile, and a changed module, until the change
is committed and is in `origin/main`. Install those without `--require-main`, or from a fork whose `origin/main` holds
the change.

## What the commands do

- `plan` lists every output as create, update or unchanged, with a unified diff. It writes nothing under the target.
- `apply` writes `CLAUDE.md`, `agents/` and `templates/project-rules/`. A file that is already identical is not rewritten.
  Replaced content is kept under `<target>/.claude-render/backups/<time>/`.
- `apply` refuses as a whole if a file the profile selects was changed or deleted since its last apply. One exception: an edit
  that already equals the new render is accepted, and `uninstall` then leaves that file in place. To get past a
  refusal: port the edit into the module (`--require-main` then refuses until the change is in `origin/main`), or run `uninstall` (it leaves the edited file) and apply again, which
  backs the edited file up and replaces it. After that, a later `uninstall` puts back the edited file, not what the
  file held before the first `apply`.
- `uninstall` puts back what a file held before the tool first wrote it, or removes a file the tool created. It
  counts from the first `apply` after the last `uninstall`. A file edited since, or never written by the tool, is
  left with a message. A file the tool created has no backup of yours: if it is still there, delete it
  or move it elsewhere.
- Backups stay after `uninstall`. Their folders are named by the time of each `apply`, so the copy of a file you had
  before is normally in the oldest folder that holds it. Look there before you delete `.claude-render`.
- `--require-main` refuses unless `HEAD` equals `origin/main`, nothing in the sources folder or the tool folder is
  uncommitted, every file read or run equals its committed content, and the running tool is in the profile's checkout.

## Sources

The sources folder is the one that holds `profiles/`.

- A module is `modules/<name>.md`: a header (`name`, `version`, `placeholders`, `requires`) and a body. Bodies are
  joined in profile order with nothing added, so each body carries its own blank lines.
- A placeholder is `{{NAME}}`. Agent front matter may not hold one.
- A part is `agent-parts/<name>.md`: a header (`name`, `version`, `placeholders`) and a body. A line
  `{{part:<name>}}` in an agent or module body is replaced by that body when the profile lists the name under
  `agent_parts`, and dropped otherwise, without looking for the file. A listed name with no file is refused, and so
  is a listed part that no selected module or agent names.
- A value is one line of text: not empty or blank, without NUL, surrogates, `{{` or `}}`.
- A profile is `profiles/<name>/profile.yaml`, a strict YAML subset.

Exit status: 0 done, 1 a selftest failed, 2 refused or a bad command line, 3 wrong runtime,
5 the launcher gave up after about 5 minutes of waiting for another run to finish building its environment.

## Limits

- Anything that stops a run is checked before the first write, but a full disk or a crash can still stop an apply
  half way. Each file is written whole. Run `apply` again.
- Two runs at once on one target are not guarded against.
- `origin/main` is the ref as last fetched. The tool does not fetch.
- A file a profile no longer selects is left in place and never blocks `apply`. If it was already gone at an `apply`, a
  file put there later is not touched by `uninstall` either.
