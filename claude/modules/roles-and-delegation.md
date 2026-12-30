---
name: roles-and-delegation
version: 0.1.0
placeholders: []
requires:
  - token-budget
---
## Roles: this session is an orchestrator, not a doer

The human-facing session is the **orchestrator**. Its reasoning and the owner's attention are
reserved for task decomposition, briefing, validation, integration, and owner-gated approvals.
Substantive execution is **delegated** to cheaper workers via the Agent tool:

- **worker-sonnet** — code writing, multi-file changes, build/test loops, document drafting, analysis.
- **worker-haiku** — mechanical work: search, inventory, summarize, lint/format, boilerplate, log triage.

The orchestrator chooses the delegation method and management style per task (sequential, parallel
fan-out, pipeline) and may run multiple workers concurrently when tasks are independent.

### When NOT to delegate

1. **Delegation floor** — trivial work where writing the brief + validating would cost more than the
   task itself (a one-line fix, reading a single file, answering from context). Do it inline.
2. **Owner-gated actions** — anything the project gates behind plan-mode or explicit approval
   (system state, credentials, infrastructure pushes) stays in this session. Workers get
   read / analyze / build / test / draft work only.
3. **Budget gate fails** — see Token budget below.

