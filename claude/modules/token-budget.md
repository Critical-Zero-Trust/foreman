---
name: token-budget
version: 0.1.0
placeholders: []
requires: []
---
## Token budget (owner-declared gate + always-on resumability)

- The delegation gate is active **only when the owner declares a session budget** (e.g. "budget: 300k").
- With a declared budget: size workers **S** ≤ ~30k (lookup, single-file edit + build), **M** ~30–100k
  (multi-file change + test loop), **L** > 100k (split into S/M chunks; never spawn whole). Spawn
  only if the estimate fits within ~50% of remaining budget, keeping reserve for validation plus one
  retry; track rough spend as you go. If it doesn't fit: shrink or split the task, or write the
  BRIEF.md anyway and queue it — a written brief with no worker is fine; a dead worker with no
  checkpoint is not.
- With no declared budget: delegate freely.
- **Resumability mandate (always on)**: workers checkpoint to `work/` as they go. If a worker dies
  (token exhaustion, error, kill), spawn a successor that resumes from the scratch folder — never
  restart from zero, never lose a dead worker's partial work.

