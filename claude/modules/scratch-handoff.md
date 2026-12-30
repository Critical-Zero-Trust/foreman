---
name: scratch-handoff
version: 0.1.0
placeholders: []
requires: []
---
## Scratch-folder handoff (folder-first, not prompt-first)

Per project root (create on first use; in git repos add `scratch/` to .gitignore; no secrets in
scratch — briefs and returns travel through prompts):

    scratch/<yyyymmdd>-<task-slug>/
    ├── BRIEF.md       # orchestrator writes the full brief
    ├── work/          # worker free space — checkpoint here AS YOU GO
    ├── artifacts/     # deliverables the orchestrator consumes
    ├── RETURN.md      # worker's evidence-backed completion report
    └── VALIDATION.md  # orchestrator's verdict (pass, or gaps for re-delegation)

The spawn prompt is essentially: "Read `<absolute path>/scratch/<id>/BRIEF.md` and execute it."

RETURN.md template, each part a `##` heading: `## Status` (done | partial | blocked) · `## What was done` · `## Evidence`
(command outputs, test results, diffs, artifact paths: evidence, not assertion) · `## Deviations`
from the brief · `## Blockers` (only if status ≠ done).

