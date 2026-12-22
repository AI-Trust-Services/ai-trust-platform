---
name: review-pr
description: Code review of a teammate's PR — the verifier (is the ticket correctly fixed/implemented, and proven?) plus /code-review (bugs and conventions in the changed lines), merged into a recommendation with draft comments. Usage: /review-pr <PR number>. Doesn't touch your checkout; posts nothing to GitHub without asking.
---

Review PR #$ARGUMENTS. Your checkout stays as it is — the verifier reads the PR in a temporary
worktree and `/code-review` works from the PR number.

## 1. Run both reviews in parallel
- `gh pr view $ARGUMENTS --json title,author,url,isDraft` for the header.
- Launch the `verifier` agent with only: "Verify PR #$ARGUMENTS." — no summary or opinion of your own.
- Meanwhile run `/code-review high $ARGUMENTS`.

## 2. Combined report
```
PR #<n> — <title> (by <author>)
Recommendation: APPROVE | REQUEST CHANGES | COMMENT — <one-line reason>

Correctness vs ticket (verifier) — verdict, requirements table, bug-fix proof or feature wiring
CI                               — one line
Bugs (code review)               — most severe first, file:line
Could not verify                 — and why
```
Recommendation: REQUEST CHANGES if a criterion is NOT MET, the root cause isn't fixed, a test
doesn't catch the bug, CI fails, or code review found a confirmed bug. APPROVE only if the verifier
says PASS and code review found nothing blocking. Otherwise COMMENT.
When both found the same issue, list it once with the stronger evidence.

## 3. Draft review comments
Write them ready to post, each anchored to file:line where possible:
- **Blocking** — must change before merge.
- **Non-blocking** — suggestions, nits, questions.

## 4. Don't post anything
Comments notify the PR author. Ask whether to post the draft (as a review, or via
`/code-review --comment`) and wait for the answer.
