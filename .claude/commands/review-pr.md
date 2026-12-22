---
name: review-pr
description: Full review of a teammate's PR — the verifier (ticket fit, gates, conventions) plus /code-review (bugs), merged into one report. Usage: /review-pr <PR number>. Posts nothing to GitHub without asking.
---

Review PR #$ARGUMENTS. (For your own branch, ask for the verifier directly, then run `/code-review`.)

## 1. Check out the PR
- `gh pr view $ARGUMENTS --json headRefName,title,url` and `git branch --show-current`.
- Already on the PR's `headRefName` → continue.
- Otherwise run `git status --short`. Uncommitted changes → **stop and ask the user** (checking out
  could disturb their work). Clean → `gh pr checkout $ARGUMENTS`.

## 2. Run both reviews in parallel
- Launch the `verifier` agent with only: "Verify PR #$ARGUMENTS." — no summary or opinion of your own.
- Meanwhile run `/code-review high $ARGUMENTS`.

## 3. One combined report
```
PR #<n> — <title>
Verdict: <verifier PASS / FAIL / PARTIAL> · <N> confirmed bugs

Requirements (verifier)      — criteria table: MET / NOT MET / UNVERIFIED
Gates (verifier)             — lint, typecheck, unit, e2e, migrations
Bugs (code review)           — most severe first, file:line
Conventions & missing tests  (verifier)
Not verified                 — SKIPPED gates, UNVERIFIED criteria, and why
```
Drop duplicates (the same issue found by both) and keep the version with the stronger evidence.

## 4. Don't post anything
Comments on the PR notify the author. Ask whether to post the findings (e.g. `/code-review --comment`)
and wait for the answer. Leave the PR branch checked out and tell the user how to go back
(`git switch -`).
