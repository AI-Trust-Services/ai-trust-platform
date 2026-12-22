# Claude Code setup

| Path | What |
|---|---|
| `commands/*.md` | Slash commands (`/ship`, `/tdd`, `/prepr`, `/grill-me`, …) |
| `commands/ship.md` | End-to-end workflow: plan → TDD → `verifier` → `/code-review` → `/prepr` → human review → lessons |
| `agents/verifier.md` | Independent verifier subagent — reads the ticket (or a PR's linked issue), traces acceptance criteria to evidence (MET / NOT MET / UNVERIFIED), runs `make verify`, and checks CLAUDE.md conventions. Read/run only, never edits or switches branches. |

Deterministic gates live in `make verify` (`scripts/verify_branch.py`), not in the agent — usable by humans, the verifier and `/ship` alike. Formatting is not hooked; `/ship` runs `make lint` before verification.

## Usage

```
/grill-me <fuzzy idea>                       # optional: agree on the design first
/ship <task or issue URL>                    # full workflow
make verify [ARGS="--plan|--no-e2e|--base origin/<b>"]   # gates only, scoped to the branch diff
```

Reviewing a teammate's PR: `gh pr checkout <n>`, then ask Claude to *"run the verifier on PR #<n>"* —
it finds the linked issue itself (`Fixes #…`). Pair it with `/code-review` (bugs in the diff);
the verifier covers ticket fit, conventions and running the gates.
