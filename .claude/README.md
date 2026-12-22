# Claude Code setup

| Path | What |
|---|---|
| `agents/verifier.md` | Independent verifier — checks that a PR (or branch) **correctly fixes the bug / implements the feature** in its ticket, with evidence: CI results, fail-before/pass-after tests, root cause, same bug elsewhere, end-to-end wiring. Read-only; works in a temporary worktree, never touches your checkout. |
| `commands/review-pr.md` | `/review-pr <n>` — code review of a teammate's PR: verifier + `/code-review` in parallel → recommendation (approve / request changes / comment) + draft blocking / non-blocking comments. Posts nothing without asking. |
| `commands/*.md` | Other slash commands (`/tdd`, `/prepr`, `/grill-me`, …) |

## Usage

- **A teammate's PR:** `/review-pr <n>`. The verifier answers *"is the ticket correctly done, and is
  that proven?"*; `/code-review` answers *"are the changed lines buggy, do they follow CLAUDE.md?"*.
  (The verifier can't run `/code-review` itself — subagents have no slash commands and can't start
  subagents — so the command combines them.)
- **Your own branch, before pushing:** ask Claude to *"run the verifier on this branch against #<n>"*.
  With no CI yet, it runs lint and the touched services' tests locally; e2e needs Postgres/ClickHouse
  reachable (`make up` + `make forward-ports`), otherwise SKIPPED.
