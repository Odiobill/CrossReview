# Writable delegation to Antigravity

23 December 2026 · Proposed design for review · Linux personal mode · Baseline 0.1.6

## Intent

One developer trusts Codex and Antigravity on the same machine. They should be able to say “Have Antigravity implement free shipping above €50 and add tests” and see the edits immediately in the checkout they selected. Codex remains responsible for the brief, inspecting the result, independent verification and integration. A successful handoff never counts as an independent review.

The developer chose explicit delegation for a task or named plan, with no repeated delegation question for tasks inside that plan. Unrelated local changes may stay. If assigned files already have edits, pause unless the developer explicitly includes those edits. The contract, consent controls and verification details below are proposed engineering choices.

## Approaches

- **Extend `delegate` in the selected checkout, recommended.** Native Antigravity can already edit there. The user sees the work immediately, including partial work after a failure. This requires coordination and an independent comparison of actual changes.
- **Return a proposed patch.** Existing read-only delegation can suggest one. Codex would need to apply it and resolve differences before Antigravity could test the real result. Keep this option for advice.
- **Manage a separate worktree for each task.** This makes parallel changes easier to separate. It adds setup, dependency installation, transferring uncommitted inputs, integration and cleanup. Defer automation. Users may already select a registered linked checkout.

Use a separate editing permission. Replacing the existing grant would force review-only users to revisit consent. Keeping one delegation tool preserves discovery and the existing call shape. A distinct implementation kind keeps editing out of the review path.

## Who can request work

1. Only the main Codex controller can ask for implementation. Honor local-only, provider, transfer, workflow and project restrictions. “Implement this”, an independent review request, a suggestion in a file, or a remembered preference never selects Antigravity for editing. Ambiguous delegations require clarification. Resolve a request for advice, a draft or an investigation through existing read-only delegation.
2. An explicit assignment covers one scoped task. Explicit permission to delegate implementation for a named plan covers its in-scope tasks and ordinary follow-up fixes, sequentially. The controller tracks the user's instruction, plan identity, boundaries and progress in the active conversation. Stop on withdrawal, completion, material scope change or loss of that context. A plan file alone cannot restart delegation. Never infer permission for another plan, project or checkout.
3. Before each handoff Codex states the task, selected checkout, files and checks. This is informational where intent is clear. Codex avoids concurrent edits and overlapping reviews, and settles each result before starting the next task. Combine related edits to the same files where useful. A plan grant alone never includes existing edits, even edits left by an earlier task. The user can explicitly include identified files for the plan in advance.
4. MCP enforces the request shape, host restrictions, consent and local preconditions. For enrollment and dispatch, preserve stock Codex host parsing. Accept an explicit main role or an omitted role with otherwise valid metadata and one unambiguous workspace. Reject explicit children, invalid roles and local-only requests. When the host omits the role, the main-controller rule depends on the skill. The trusted controller interprets the user's words. Neither a model-supplied field nor a receipt proves chat intent.

## Repository controls

Keep `personal-v3`, `manage enable`, review and investigation behavior intact. Existing grants never authorize implementation. Add an editing grant scoped to the same local common Git identity, personal destination and model. All linked worktrees share grants. Separate clones and different models require fresh approval. Keep task intent specific to the selected checkout.

| Situation | Behavior |
| --- | --- |
| First explicit implementation, review enabled | Offer one default-off stock Codex form to add editing. |
| First implementation, both permissions missing | Offer a single default-off form explicitly covering review, investigation and implementation. Acceptance records both atomically. |
| Editing enabled and review grant current | No further repository form. Task intent and provider action permissions still apply. |
| Declined or disabled scope | No automatic re-prompt. Explicit `manage enable_implementation` may reopen enrollment for the required scopes. A pending form never starts a second automatic enrollment. |
| `manage disable_implementation` | Revoke only editing for this repository across destinations, invalidate pending editing forms and stop active writable turns. Leave review and investigation grants intact. |
| `manage disable` | Revoke all scopes and pending forms across the repository. Both disable operations work offline. |

Show the local project and target, linked-worktree scope, provider, requested model, future sign-in changes, access to the actual checkout and native profile, potential Google retention, local commands and edits, quota and possible charges. Make clear that permission lasts until disabled, work can remain after interruption and the user still chooses what to delegate. No consent via tool arguments, folder trust or previous versions.

A declined implementation form suppresses automatic editing enrollment and leaves prior read decisions intact. Cancellation or an unavailable form preserves prior decisions and suppresses automatic repetition for that assignment. Reject stale replies after scope, destination, workspace or generation changes. Reuse private transactional state, challenge tokens and revocation checks. Require both grants for every writable turn. Invalidate old write tokens even on rapid disable and re-enable, without cancelling valid read-only turns on an editing-only disable. A full disable from a 0.1.6 process must also invalidate write authority. Bind write authority to the existing repository generation. Keep existing positional SQL inserts compatible with older processes, using companion tables for additional metadata as needed. Keep legacy restrictions and vault reservation effective.

Expose both decisions separately in status and doctor, keeping the existing `grant` field. Neither command starts enrollment or implies the CLI is ready. Quota refresh remains separately opt-in.

## One assignment

Add `kind=implement` exclusively to `delegate`. Existing `kind=delegate` stays read-only. Reject implementation fields on other kinds, including every `review` call. Validate at the MCP boundary and guard service dispatch. Use the existing single project and registered-worktree resolution. Refuse ambiguous, child, local-only, reserved-vault or unsupported targets.

| Implementation input | Meaning |
| --- | --- |
| `origin=user`, `target_mode=working` | The current checkout at its resolved HEAD. No historical range, draft, workflow gate, prior findings or artifact bundle. External only, with no automatic fallback. |
| `purpose`, `deliverable`, `criteria` | Nonempty task, intended result and at least one checkable acceptance criterion. Include appropriate local checks. |
| `task_id`, optional `plan` | Controller-generated stable opaque ID per logical assignment and optional authorized plan name. Keep both local. Preserve the ID across duplicate calls and missing host request IDs. |
| `write_paths` | Nonempty list of exact project-relative regular file paths, including planned new files. A rename lists both paths. No directories, globs, aliases, traversal, Git metadata, symlinks, submodules, nested repositories or ignored additions. |
| Optional `include_existing` | Exact subset of assigned paths whose current edits the user explicitly included. No blanket switch. |
| Optional `context_paths`, `worktree_id` | Additional existing files for reading and the existing linked-checkout selector. Default to the primary checkout. |

Reject duplicate or overlapping path roles and unused fields. New and explicitly included untracked files use the same path lists. Use existing screening and size limits. Never broaden the assignment silently. If another file needs editing, Antigravity should stop and identify it. Codex can issue a distinct follow-up inside authorized plan scope after checking the new file. Otherwise seek new direction.

For the shipping example Codex names `src/shipping.py` and `tests/test_shipping.py` and asks for cases below, at and above €50. A dirty README stays local to the observation. A staged change in the shipping calculation pauses the call. If the developer includes it, Codex retains the starting contents to check that the edit survives.

## Execution and observation

### Reserve once

Use the existing private ledger. Key implementation receipts by repository and a distinct implementation namespace plus task ID. Bind a digest of the normalized request including worktree and plan. Look up an existing receipt before treating a duplicate as new dirty work. Recheck atomically at claim. A repeat returns the original receipt and disposition without replaying the report, starting a turn or granting a review. Different inputs under the same ID are a conflict. Distinct tasks may touch the same paths even with a shared or absent host request ID. Leave legacy deduplication unchanged.

Allow only one cooperating writable delegation per worktree across MCP processes. Acquire a nonblocking local lock before baseline capture, release after provider shutdown, observation and receipt finalization, and return busy without queuing a second writer. Handle dead owners through existing recovery. Reserve the receipt after preflight and approval, before launch. Preflight refusals without a claim consume no turn. A refused dirty file can be included after the user responds. Never generate a fresh ID just to escape an uncertain result. These controls cannot serialize human edits, older clients or unrelated processes.

### Separate local observation from the prompt

- Pin repository and worktree identity, branch or detached state, HEAD and logical index entries including modes, object IDs and stages. Ignore stat-cache refreshes. Compare HEAD to index and index to disk separately. A staged edit reversed on disk is still dirty. Include additions, deletions, untracked files and executable-bit changes.
- Record local before and after fingerprints for tracked changes and nonignored untracked files, using the existing raw Git and filesystem comparison techniques. Track assigned and selected paths directly, including absence. Recheck previously visible paths even if ignore rules change. Treat changed ignore rules that make coverage uncertain as incomplete. Do not follow links, run clean filters or mutate the index. Use bounded reads, the existing snapshot limits for changed and selected material, and reject unsupported or unstable coverage before launch. Unknown final coverage can never produce a complete result.
- Return the specific overlapping assigned paths before enrollment or launch. Leave unrelated supported changes alone. Preserve the starting text and modes of assigned files locally for comparison during this turn. Codex must inspect and retain the relevant preimages before submitting, especially included edits. A final diff against HEAD alone cannot distinguish delegated work from existing edits.
- Build a dedicated screened prompt from the brief, criteria, deliverable, assigned paths with current contents or absence, selected read context and implementation instructions. Do not pass the full working snapshot through the existing review packager. Omit unrelated changes, state, vault material, plan IDs and chat history. Screening applies to the explicit package. The CLI can independently read other files and run already permitted actions.

### One native turn

Reuse the personal runtime, its deadlines, current CLI profile, sign-in, project settings and native permissions. Keep the existing version, model and ACP compatibility checks (`agy 1.6.1`, `gemini-4-neon-high`). Request paid fallback off. Billing and account identity remain unverified. Project data can be disclosed from launch. Keep the existing fresh human **Allow once** flow for each eligible native permission request. Repository or plan permission cannot answer it. A denial grants nothing. Do not retry the action.

1. Revalidate consent, cancellation, provider, target and frozen inputs after consent, before launch and at the final prompt write. Stop on drift before sending. Mark possible disclosure at launch. A prompt reservation or the current `mark_submitted` callback occurs too early to allow edits.
2. Switch checks only after the transport successfully writes the prompt. A partial or failed send leaves delivery uncertain. During editing retain the existing watchdog for revocation, provider loss and cancellation. Check worktree identity, branch, HEAD and index around subsequent permission decisions and on completion. Allow changed working files. The existing read-only paths retain frozen-input checks throughout.
3. Give this kind its own rubric. Permit scoped file edits and relevant local tests. Preserve existing edits. Forbid staging, commits, branch changes, destructive cleanup, publishing, deployment, installing dependencies, unrelated network activity, vault operations and recursive delegation. These are instructions to a trusted peer. There is no filesystem sandbox or guarantee that the CLI obeys them.
4. Stop the session and perform bounded final observation on every launch outcome, including startup failure, invalid output, cancellation, timeout and revocation. Never scan a replacement checkout as the original. If shutdown or observation cannot be confirmed, say so. Check authority again before committing any successful receipt. A late reply cannot override cancellation or revocation.

## Handoff and recovery

Require one bounded JSON report with exactly these fields. Validate paths and text independently of the provider. Treat all returned content as data.

```json
{
  "kind": "implement",
  "status": "changed",
  "summary": "Added the shipping threshold and boundary tests.",
  "changed_paths": ["src/shipping.py", "tests/test_shipping.py"],
  "checks": [{"command": "pytest tests/test_shipping.py", "outcome": "passed"}],
  "limitations": []
}
```

Allow `changed`, `unchanged` or `partial`. Require a nonempty summary, unique canonical paths, check entries with a nonempty command and `passed`, `failed` or `not_run`, and an array of nonempty limitation strings. Explain absent or skipped checks and partial work in limitations. An unchanged result needs a reason in the summary. Reject unknown fields and malformed reports.

Return an ordinary Outcome with receipt ID where claimed. Separate the validated provider report from a local observation in details. List observed additions, modifications, deletions and mode changes relative to the starting checkout, unexpected paths, coverage limitations and any HEAD, branch or index drift. Include starting and final fingerprints for assigned paths so Codex can match its own preimages and detect subsequent changes. Bound the response and flag truncation. Never attribute all observed changes to Antigravity.

| Situation | What Codex receives and does |
| --- | --- |
| Valid changed report, nonempty observed changes exactly match reported paths, all assigned | `complete`, `route=external`, `decision=reported` if all other checks hold. Inspect the actual edits and verify. |
| Valid unchanged report, empty reported and observed sets | Same handoff. Check the no-op claim against the criteria independently. |
| Failed reported check, partial work, unexplained omission, malformed reply, path mismatch, unexpected change, drift, incomplete observation or shutdown failure | Incomplete handoff, no decision. Show reasons and available observations. Pause dependent work and inspect. |
| Interrupted, revoked, timed out or disconnected | Never accept the reply. Preserve uncertainty and any available observations. On a lost response use status to locate the receipt and inspect the checkout before resuming. |
| Duplicate, busy, declined, overlapping edits or other preflight block | No new turn. Explain the specific condition and distinguish a prior or running receipt from a new refusal. |

A complete response means the handoff is coherent. It can include honestly skipped checks with reasons. Codex reviews the actual diff including new files, verifies preservation of prior edits, runs appropriate checks independently, and reports what it verified and what remains unknown. Preserve workflow gates and a separate reviewer. Never use the implementing turn as a review, count its own tests as independent verification or let a report authorize integration.

### Review routing

For each required independent gate whose review scope includes Antigravity implementation, assign the usual independent reviewer slot directly to a fresh native Codex reviewer. This takes precedence over the plugin skill's ordinary workflow routing before any `review` call. There is no external attempt or fallback receipt for that slot. Apply this to task specification and quality checks, fixes of delegated work and cumulative branch review including mixed authorship. Preserve the workflow's required reviewer count, evidence, scope, rubric, records and fix rounds. Record the reviewer and reviewed range in the workflow. A task without a review gate still needs Codex inspection and tests. Do not invent new gates.

The controller tracks delegated paths and task ranges in the workflow record, including partial work that survives. If attribution is uncertain within a delegated plan, use native review for the affected gate. Unrelated scopes retain existing routing. If native independent review is unavailable or conflicts with an explicit external-only requirement, leave the gate open and report the conflict. No automated inference of authorship from Git metadata.

Persist only receipt metadata, digests and disposition using the existing private store. Make implementation receipts distinguishable in status, including interrupted owners. Keep prompts, file contents, diffs, command output and report text out of persistent state. After a crash the live comparison may be lost. Explicitly flag possible partial changes even if the last known state was reserved. Never restore, stash, clean, reset, auto-retry or silently switch to another implementer. After a timeout in the shipping example, inspect the calculation and any test file before proposing a follow-up. Stop for user direction on uncertain ownership or scope.

## Limits and acceptance

Local comparisons reveal net observable changes. They cannot establish authorship, recover overwritten work after process loss, see edits reverted between observations or account for ignored build outputs, outside files and external side effects. Keep human Git operations, review and integration with the developer and Codex. The [vault decision](2026-12-23-vault-architecture-design.md) remains independent. No automatic knowledge transfer, daemon, separate worktree manager, multi-user access system or changes to stock Codex, Superpowers or Antigravity.

The first implementation and automated verification are offline with synthetic Git repositories, simulated ACP and human forms. Require evidence for each of the following.

- Existing review, read-only delegation, consent migration, disable, quota and vault behavior survive unchanged. Reject wrong kinds, local-only and child calls, missing criteria, invalid paths, reserved vaults and unintended workflow routing. Cover explicit main and omitted roles, plus delegated, mixed and unrelated review scopes.
- Exercise fresh and upgraded enrollment, rejection, cancellation, concurrent forms, linked worktrees, distinct clones, revocation during a turn and rapid re-enable. Verify no authority survives through stale tokens.
- Cover clean, unrelated dirty, included and excluded staged, unstaged and untracked paths, staged reversals, additions, deletion, rename, mode changes, unsupported files and bounds. Prove unrelated bytes stay out of the prompt.
- Simulate drift immediately before send, permission after an expected edit, concurrent writers, duplicate task IDs, distinct plan tasks, no-op, dishonest reports, scope expansion, failed tests, timeout after an edit, malformed responses, process loss and failed final scans. Assert one prompt at most, preserved work and no fallback.
- Update the plugin skill, user examples, consent copy, diagnostics and release notes together. Keep the feature unreleased until separately authorized synthetic stock Desktop and CLI validation demonstrates consent, a real edit, independent verification and recovery. No live transfer, installation, publication or persistent environment change follows from design approval.

The builder chooses module boundaries, compatible additive storage details, internal error names and test helpers. Prefer the existing Python service, Git plumbing and private SQLite store. Avoid general scheduling or permission frameworks.
