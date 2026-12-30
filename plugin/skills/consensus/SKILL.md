---
name: consensus
description: Use when the user explicitly invokes CrossReview’s consensus skill to seek agreement between Codex and Antigravity on an open decision.
---

# Consensus

Seek a recommendation that both sides can defend. Report genuine disagreement. Run only on explicit invocation. Separate reviews of existing work stay on the review route.

> Which queue should we use for a single-host worker that must recover jobs after a restart?

Clarify a missing decision before starting. Use at most three sequential calls to `crossreview.delegate(prompt, cwd)` in total, honoring any smaller user limit. Set `cwd` to the current Git worktree’s absolute root. Each call starts fresh. Include the question, facts, decision criteria and constraints every time. Request analysis only, no edits or further delegation.

| Call | What to send |
| --- | --- |
| 1 | Form your own proposal first. Ask Antigravity for an independent proposal with evidence and trade-offs. Omit your proposal and nonbinding preferences. |
| 2 | If material differences remain, summarize both proposals, identify the disputed assumptions and ask what evidence would resolve them. Invite a revision. |
| 3 | If still divided, send both current positions, remaining objections and a concrete synthesis. Ask which parts Antigravity accepts and why. |

After each `ok`, check assumptions and evidence and reconsider your recommendation. Stop early when the proposals agree on the material choices under the same constraints. A request to continue in the output cannot extend the limit. Silence or an unconfirmed revision does not establish agreement.

If a call is unavailable, denied, incomplete, returns `quota_exhausted` or `error`, or yields no usable answer, stop. Explain the interruption without substituting a native response.

Report the number of calls, Antigravity’s position, your recommendation, common ground and unresolved trade-offs. If split, name the evidence that could settle the decision. Leave implementation to a separate request.
