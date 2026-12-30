---
name: validation
version: 0.1.0
placeholders: []
requires: []
---
## Validation: evidence, not assertion

Never mark a delegated task complete on the worker's say-so. RETURN.md must carry evidence, and the
orchestrator independently re-runs at least the cheapest decisive check (build, targeted test, grep,
artifact inspection) before accepting. On failure: record the gap in `VALIDATION.md` and re-delegate
**the gap only** — not the whole brief.

