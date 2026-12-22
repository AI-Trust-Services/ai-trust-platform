# Claude Code setup

| Path | What |
|---|---|
| `commands/*.md` | Slash commands (`/ship`, `/tdd`, `/prepr`, `/grill-me`, …) |
| `commands/ship.md` | End-to-end workflow: plan → TDD → `verifier` → `/code-review` → `/prepr` → human review → lessons |
| `commands/review-pr.md` | `/review-pr <n>` — reviews a teammate's PR: checks it out, runs the `verifier` + `/code-review` in parallel, one combined report; posts nothing without asking |
| `agents/verifier.md` | Independent verifier subagent — reads the ticket (or a PR's linked issue), traces acceptance criteria to evidence (MET / NOT MET / UNVERIFIED), runs lint, typecheck, unit + e2e tests of the touched services, and checks CLAUDE.md conventions. Read/run only, never edits or switches branches. |

Formatting is not hooked; `/ship` runs the existing `make lint` before verification.

## Usage

```
/grill-me <fuzzy idea>                       # optional: agree on the design first
/ship <task or issue URL>                    # full workflow for your own work
/review-pr <PR number>                       # review a teammate's PR
```

Reviewing a teammate's PR: `/review-pr <n>` — the verifier covers ticket fit, gates and conventions,
`/code-review` covers bugs in the diff. (The verifier can't run `/code-review` itself: subagents have
no access to slash commands and can't start their own subagents, so the command combines them.)
