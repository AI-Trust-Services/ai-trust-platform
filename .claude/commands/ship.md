---
name: ship
description: Ticket-driven dev workflow — triage (reproduce bugs on main first), plan, TDD, challenge the approach, lint, independent verification, pre-PR review, hand-off. Usage: /ship <issue number>.
---

Run this workflow for GitHub issue: $ARGUMENTS

If `$ARGUMENTS` is not an issue number or URL, stop and ask for one — don't guess, and don't start
without a ticket (the triager and verifier both work from it).

Stops (🛑) are real stops: do not continue past one until the user answers.

## 0. Preflight
- `git status --short -uno` must be empty (tracked changes). Otherwise 🛑 and tell the user to commit or stash.
- `nc -z localhost 5432` must succeed. A plain `make up` does **not** expose Postgres on localhost
  (only `make test-e2e` forwards it, and closes it afterwards), so otherwise 🛑 and tell the user to run
  `kubectl port-forward svc/postgres 5432:5432 -n ai-trust` in another terminal (or start a local Postgres).
  (ClickHouse, `:8123`, is checked after triage if the component is alerts, audit or monitoring — same
  hint with `svc/clickhouse 8123:8123`.)
- `git fetch -q origin main`. If the fetch fails, continue with the local `origin/main` and say which SHA.

## 1. Triage
Launch the `triager` agent with only: "Triage issue #<n>." — no theory, no fix idea.

| Verdict | Action |
|---|---|
| REPRODUCED | Continue to the plan with the test attached. |
| FEATURE | Continue to the plan with the acceptance criteria. |
| NOT REPRODUCED | 🛑 Report the evidence (fixed or outdated). Do not write a fix. |
| CAN'T TEST | 🛑 Report what was found and the manual steps. Continue only if the user explicitly says so. |
| UNCLEAR | 🛑 List the open questions and suggest `/grill-me`. After the ticket is clarified, re-run triage. |

## 2. Plan (🛑 gate: user approval)
Read the component's `CLAUDE.md` and the code the change touches. Present:
- the criteria / expected behavior (ticket quotes);
- **bugs:** the reproduction test path, the ticket sentence it encodes, and its failing output — the
  user must confirm it fails for the right reason;
- the chosen approach **and one alternative considered**, with why it was rejected;
- which tasks are independent (default: implement sequentially — most changes here are coupled).

For a non-trivial change (new service, migration, cross-service) run the `Plan` agent first to compare
approaches. For a feature whose criteria look thin, offer `/grill-me` before asking for approval.
Stop until the user approves.

## 3. Implement
- `git switch --no-track -c <issue>-<short-slug> origin/main` (`--no-track` so the new branch does not
  inherit `origin/main` as its upstream — a later `git push` must not target `main`).
- **Bugs:** copy the triager's test to its repo-relative path. It is the red test and its **assertions
  are locked** — never weaken or rewrite them to get green. If it genuinely must change, 🛑 and ask.
- Follow the `/tdd` workflow: one behavior at a time, test first, minimal code to pass.
- Only for tasks with no shared files or interfaces: parallel agents with `isolation: "worktree"`.
- Do not commit or push. The change therefore lives in the working tree (HEAD still equals
  `origin/main`), so every review below must diff the **working tree** against `origin/main`
  (`git diff origin/main` plus untracked files from `git ls-files --others --exclude-standard`) —
  never a commit-only range like `origin/main...HEAD`, which is empty here.

## 4. Challenge the approach (🛑 only on SWITCH)
Launch the `Plan` agent with only the issue number and: "Review `git diff origin/main` plus the contents
of the untracked files listed by `git ls-files --others --exclude-standard` against issue #<n>. The
change is uncommitted, so do not use a `...HEAD` range. You did not write it. (1) State in one sentence what it does. (2) Search the repo for
existing helpers/patterns it should have reused. (3) Propose at most one materially better approach —
simpler, smaller blast radius, closer to existing code, or fixing the root cause where this patches the
symptom. (4) Compare both on diff size, risk, CLAUDE.md conventions and testability, citing file:line,
and say what would have to be true for the alternative to win. 'KEEP — no materially better approach'
is a valid answer; do not invent one. Verdict: KEEP | MINOR | SWITCH." Give it none of your reasoning.

- KEEP → continue.
- MINOR → apply the small simplifications, re-run the touched tests.
- SWITCH → 🛑 show the comparison; if the user switches, return to step 3 (the locked test stays).

## 5. Lint
Run `make lint` from the repo root and fix what it reports.

## 6. Verify (independent)
Launch the `verifier` agent with only: "Verify branch <name> against issue #<n>." — not your summary
or your belief that it works. On FAIL, fix the cause and re-run it. At most 3 rounds, then 🛑 with the
remaining failures. Report SKIPPED / UNVERIFIED items honestly; UI-only criteria become a manual-check list.

## 7. Pre-PR review
Run `/prepr` and fix its findings. `/prepr` starts from `git diff main...HEAD`, which is empty for
uncommitted work — tell it the change is uncommitted and that its diff is `git diff origin/main` plus the
untracked files (`git ls-files --others --exclude-standard`). If the change touches registry LLM prompts or flows, remind the user
the real eval is the `langfuse-test` PR label (tests/langfuse_benchmark), not an LLM judging the code.

## 8. Hand off (🛑)
Summarize: triage verdict, files changed, challenge verdict, verifier gate table, review findings
fixed/skipped, anything not verified. Ask the user to review the **diff**, not only this summary.
Do not commit or push unless asked; offer `/create-pr`.

## 9. Capture lessons
For each mistake or correction during this task, propose — don't silently apply — where it belongs:
1. Enforceable by a tool → suggest a hook or lint rule.
2. Personal working preference → auto-memory.
3. Team/codebase convention → a concrete edit to the relevant `CLAUDE.md`, included in the PR.
