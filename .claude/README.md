# Claude Code setup

| Path | What |
|---|---|
| `commands/*.md` | Slash commands (`/ship`, `/tdd`, `/prepr`, `/grill-me`, …) |
| `commands/ship.md` | End-to-end workflow: plan → TDD → `verifier` → `/code-review` → `/prepr` → human review → lessons |
| `agents/verifier.md` | Independent verifier subagent — traces the ticket's acceptance criteria to evidence (MET / NOT MET / UNVERIFIED), runs ruff, typecheck, unit + e2e tests on the branch diff and checks CLAUDE.md conventions. Read/run only, never edits. |

Python formatting/lint is not hooked — use the existing `make lint` (ruff format + check), which `/ship` runs before verification.
