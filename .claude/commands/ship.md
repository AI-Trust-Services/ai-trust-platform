---
name: ship
description: Run the full dev workflow for a task — plan, implement (TDD), independent verification, code review, pre-PR check, then hand off for human review and capture lessons.
---

Run this workflow for the task: $ARGUMENTS

## 1. Plan (gate: user approval)
Explore the relevant code and the component `CLAUDE.md`. Break the ask into concrete tasks and note
which ones are truly independent. Present the plan and **stop until the user approves it**.
If requirements are unclear, ask (or suggest `/grill-me`) instead of guessing.

## 2. Implement
Follow the `/tdd` workflow: one behavior at a time, test first. Turn each acceptance criterion
from the ticket into at least one test where the component has a test runner — that is what lets
the verifier mark the criterion MET rather than UNVERIFIED.
- Default: implement sequentially in this session — most changes here are coupled
  (migration → model → router → client.ts → UI).
- Only for tasks with **no shared files or interfaces** (e.g. the same change in several
  independent backends): delegate to parallel agents with `isolation: "worktree"`, then integrate.

## 3. Verify (independent)
First run `make lint` from the repo root (ruff format + check) and fix anything it reports.
Optionally run `make verify` yourself for a fast gate check while fixing.
Then launch the `verifier` agent (it runs `make verify` itself). Give it the branch **and the issue
number or URL** (the spec it checks against) — **not** your summary or your belief that it works.
If the verdict is FAIL (a failing gate or a NOT MET criterion), fix the cause and re-run the verifier.
Do not continue past a FAIL. Report SKIPPED gates and UNVERIFIED criteria honestly.

## 4. Review
Run `/code-review high` on the diff, fix confirmed findings, then `/prepr`.
If the change touches registry LLM prompts/flows, remind the user the real eval is the
`langfuse-test` PR label (tests/langfuse_benchmark), not an LLM judging the code.

## 5. Hand off to the user
Summarize: what changed (files), verifier gate table, review findings fixed/skipped, anything not
verified. Ask the user to review the **diff**, not only this summary. Do not commit or push unless asked.

## 6. Capture lessons
For each mistake or correction during this task, propose — don't silently apply — where it belongs:
1. Enforceable by a tool → suggest a hook or lint rule.
2. Personal working preference → auto-memory.
3. Team/codebase convention → a concrete edit to the relevant `CLAUDE.md`, included in the PR.
