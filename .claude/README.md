# Claude Code setup

| Path | What |
|---|---|
| `commands/*.md` | Slash commands (`/ship`, `/tdd`, `/prepr`, `/grill-me`, …) |
| `commands/ship.md` | End-to-end workflow: plan → TDD → `verifier` → `/code-review` → `/prepr` → human review → lessons |
| `agents/verifier.md` | Independent verifier subagent — reads the ticket (or a PR's linked issue), traces acceptance criteria to evidence (MET / NOT MET / UNVERIFIED), runs lint, typecheck, unit + e2e tests of the touched services, and checks CLAUDE.md conventions. Read/run only, never edits or switches branches. |

Formatting is not hooked; `/ship` runs the existing `make lint` before verification.

## Usage

```
/grill-me <fuzzy idea>                       # optional: agree on the design first
/ship <task or issue URL>                    # full workflow
```

Reviewing a teammate's PR: `gh pr checkout <n>`, then ask Claude to *"run the verifier on PR #<n>"* —
it finds the linked issue itself (`Fixes #…`). Pair it with `/code-review` (bugs in the diff);
the verifier covers ticket fit, conventions and running the gates.
