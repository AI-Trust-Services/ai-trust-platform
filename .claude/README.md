# Claude Code setup

| Path | What |
|---|---|
| `commands/*.md` | Slash commands (`/ship`, `/tdd`, `/prepr`, `/grill-me`, …) |
| `commands/ship.md` | `/ship <issue>` — ticket-driven workflow: preflight → triage (bugs reproduced on main first) → plan (approval) → `/tdd` → challenge the approach → `make lint` → `verifier` → `/prepr` → hand-off + lessons |
| `agents/triager.md` | Reads the ticket; for a bug, proves it is real with a failing test on `origin/main` before any fix (verdict REPRODUCED / NOT REPRODUCED / CAN'T TEST / UNCLEAR); for a feature, extracts acceptance criteria. Read-only toward your checkout. |
| `agents/verifier.md` | Independent verifier — checks the change against the ticket's acceptance criteria with evidence (CI results, fail-before/pass-after tests, root cause, end-to-end wiring). Read-only. |

Run `/ship` from a clean `main` (no tracked changes) with Postgres reachable on `localhost:5432` — `make up`
does not expose it, so run `kubectl port-forward svc/postgres 5432:5432 -n ai-trust` (plus
`svc/clickhouse 8123:8123` for alerts / audit / monitoring) in another terminal.
Python formatting/lint is not hooked — `/ship` runs the existing `make lint`.
