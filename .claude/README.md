# Claude Code setup

| Path | What |
|---|---|
| `agents/verifier.md` | Independent verifier subagent — reads the ticket (or a PR's linked issue), traces acceptance criteria to evidence (MET / NOT MET / UNVERIFIED), runs lint, typecheck, unit + e2e tests of the touched services, and checks CLAUDE.md conventions. Read/run only, never edits or switches branches. |
| `commands/review-pr.md` | `/review-pr <n>` — reviews a teammate's PR: checks it out, runs the `verifier` + `/code-review` in parallel, one combined report; posts nothing without asking |
| `commands/*.md` | Other slash commands (`/tdd`, `/prepr`, `/grill-me`, …) |

## Usage

- **Your own branch, before pushing:** ask Claude to *"run the verifier on this branch against #<n>"*.
  Run `make lint` first so it doesn't spend a round on formatting.
- **A teammate's PR:** `/review-pr <n>` — the verifier covers ticket fit, gates and conventions,
  `/code-review` covers bugs in the diff. (The verifier can't run `/code-review` itself: subagents have
  no access to slash commands and can't start their own subagents, so the command combines them.)

e2e suites need Postgres/ClickHouse reachable (`make up` + `make forward-ports`); otherwise the
verifier reports them as SKIPPED, not PASS.
