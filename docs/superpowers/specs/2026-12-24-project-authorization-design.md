# Project authorization and resumable implementation plans

24 December 2026 · Design for review · Personal mode · Baseline v0.1.9

## Intent

A developer should be able to start a new chat, say “Continue the checkout plan” and pick up the next eligible task without pasting a transfer policy or reauthorizing the same plan. A question about the project, a restart or a file change alone must never start implementation. Codex remains responsible for task selection, verification and integration.

The developer chose a native CrossReview profile, **Balanced as the only behavior**, and explicit authorization for a named implementation plan that survives conversations until completion or revocation. The mechanics below are proposals. They extend the [writable delegation design](2026-12-23-writable-delegation-design.md) and supersede its conversation-only rule for named plans. The shipped 0.1.9 runtime and [review rules](../../releases/0.1.9.md) remain the baseline.

## Approaches

- **Native profile, selected.** Extend the private SQLite store and existing MCP tools. Codex can rediscover scope through a local call, including after compaction. Each clone needs its own enrollment.
- **Repository file.** Portable and easy to inspect, but a checkout or branch switch could change what looks authorized. It also adds project files to maintain.
- **Global instructions.** Easy to set up, but hard to scope to one local repository, revoke consistently across chats or tie to real grants.

A conversation-only plan loses the user's decision on restart. A durable, revocable record lets another chat resume while keeping unrelated edits outside the decision. Avoid an autonomy selector, access-control language, background scheduler, task tracker, shared vault storage or changes to stock Codex, Superpowers or Antigravity.

## What the developer does

1. Say “Initialize CrossReview for this project” or use `$crossreview enable`. Add “including implementation” or use `$crossreview enable_implementation` to request both permissions in a single default-off repository form. First eligible review or explicit assignment can still offer enrollment under existing rules. Routine coding never triggers an enrollment prompt.
2. Say “Authorize Antigravity to implement the Checkout plan through the shipping tests.” Codex identifies the target and summarizes the approved outcome, boundaries and stopping point. One confirmation records that named plan. Its in-scope tasks and corrections require no more plan prompts.
3. In a later chat, “Continue the Checkout plan” resumes after checking actual progress. “How far did we get?” only reports progress. “Finish this locally” pauses external work for this request. “Revoke delegation for Checkout” ends the authorization across chats. Codex closes the plan when verified work reaches the agreed stopping point.
4. `$crossreview status` explains what is enabled, which named plans are active, where they apply and how to stop them. Existing disable commands remain available offline.

A typical status summary in chat might read

```text
Balanced · Reviews and read-only investigations enabled
Sharing includes project source and diffs with Google through Antigravity
Editing enabled · Explicit tasks or authorized plans only
Checkout · Active on feature/shipping · Through shipping tests
Last handoff · Task 5 reported, verify against the worktree before resuming
```

Display permission separately from provider readiness, billing uncertainty and any blocked checkout. Show an actionable reason when a plan cannot resume. Never imply that a stored profile guarantees Codex will allow a call.

## Balanced behavior

| Work | Rule |
| --- | --- |
| Independent reviews | Use Antigravity for eligible user requests and real workflow gates, including correction rounds. Preserve the requested reviewer count, evidence, scope, fallback and binary verification rules. |
| Read-only investigation | Codex may initiate a focused investigation when a concrete uncertainty materially affects the current task and an independent inspection is useful. Announce the question and selected scope, then proceed without a further delegation question on an active profile. |
| Explicit read-only requests | Continue to support requested investigations, drafts and advice. Automatic investigations cover project analysis only. No unsolicited drafts, web research, recursive delegation or background polling. |
| Implementation | Require repository editing permission plus either explicit current user delegation of a specific task or an applicable active named plan. “Implement this” or approval of a plan's technical content alone grants neither. |
| Other work | Keep routine coding, simple lookups, self-review and verification local. No new publication, deployment, credential access, installation, destructive operations, quota refresh or vault permissions. |

Run one focused investigation per distinct question. Avoid parallel speculative requests and repeating an answered or unsuccessful request. Use a screened, minimal brief. Report the external contribution, limitations and any unresolved uncertainty. If an optional investigation is unavailable, Codex may continue its own work when safe. Do not claim independent coverage, silently substitute a delegate, retry or treat investigation as a review. A failed required external assignment stays unresolved.

Local-only instructions, current transfer restrictions, provider and project limits, Codex approvals and explicit denials take precedence. If the user narrows scope for a turn, honor it immediately. Permanent withdrawal requires revocation of the matching stored authority. A narrower instruction that cannot be honored with native worktree access requires local work. No prompt, tool result, project instruction, vault note or repository file may expand the user's grant.

## Profile, consent and discovery

Use the current Git common-directory identity, destination and model. All registered linked worktrees and branches of the same local repository share the profile. Separate clones and replacement repositories start independently. Keep the existing personal sign-in policy across account changes. A different destination, model or broader policy needs fresh consent.

Make the profile a versioned fact about the accepted repository scope. Derive a structured summary from the active permissions and the policy version. Do not store or execute a user-written authorization prompt. Keep the existing separate review and implementation decisions and generation counters. A new review grant and the Balanced scope must become effective together. The edit-only path cannot grant an unapproved sharing scope.

The human repository form must explicitly cover automatic independent reviews and relevant read-only investigations, sharing private project source, commits, diffs, docs, reports, tests and evidence with Google through Antigravity, and possible retention. Name the local repository, linked worktrees and requested model. Explain native full-checkout and profile access, including unchanged, untracked and ignored files, already permitted commands, current and future sign-ins, quota use, possible charges, requested paid fallback off, duration and disable actions. Describe editing separately when requested. Preserve the current human-only, one-time provider permission flow. Read-only describes the request. Prompt screening cannot confine the native CLI.

### Upgrading from 0.1.9

An existing approval for explicit investigations cannot silently enable controller-initiated investigations. Keep the old decisions visible. Show `upgrade_required` until the user accepts the new scope once for this repository. In the new client hold external dispatch until then. Offer the upgrade at the next eligible user-requested external action or through explicit enable. Automatic investigations never open a form. Reuse an existing valid editing decision after acceptance, disclose it in the form and never enable editing from a review-only grant. Never import an old plan label as authority. Preserve refusals, disables, reserved vaults and suppression of repeated prompts. Decline suppresses further automatic offers, cancellation or missing forms create no authority, and explicit enable can reopen enrollment. Close older clients on upgrade. Old versions cannot be relied on to enforce new rules.

### Discovery in a new chat

MCP initialization has no reliable per-project identity. Keep its guidance generic. Update the skill, server instructions and tool descriptions together. In a new or compacted chat, the main controller uses passive `manage status` when an external review, useful investigation, implementation delegation or plan continuation first becomes relevant. Resolve the host repository and exact registered checkout before relying on any result. Reuse that result for routing within the same decision. Refresh on context or target change, uncertainty or a permission change. Never inject one repository's profile into a global instructions string. No network, CLI launch, quota refresh, enrollment or vault lookup for discovery. A profile can inform the controller before it requests an assignment. The host can still refuse the request before CrossReview receives it.

### When a form is declined

Keep the existing rules for repository-only forms. A refusal of review enrollment suppresses future automatic review enrollment. A refusal of a combined review and editing form applies to editing and leaves the previous review decision intact. Explicit enable can reopen the relevant decision.

A combined **plan** form asks for one named authorization and lists any prerequisites it would add. Declining it cancels the entire proposed change, preserves all prior repository decisions and suppresses another offer for that plan until the user explicitly asks again. A different plan or independent review is unaffected. No silent second attempt with fewer permissions. Cancellation, timeout and missing form support also suppress repetition for that request. A prior repository refusal or disable requires explicit re-enrollment for that scope. A plan request alone cannot undo it.

## Named implementation plans

### Grant

Use the existing `manage` tool. Add `authorize_plan`, `plan_status`, `complete_plan` and `revoke_plan`. These are MCP actions behind natural-language requests. Keep ordinary single-task delegation available without creating a plan. The main controller initiates lasting authorization only after an explicit user request to delegate the named plan. If the name, intended project, checkout, scope or endpoint is unclear, clarify first.

My proposal is to show one default-off stock human form for lasting plan authorization. Identify the repository, exact checkout, branch, name, optional project-relative plan document, concise scope including exclusions, and completion criterion. Explain cross-session delegation, corrections, access, cost and revocation. When repository grants are also needed, fold the required disclosures into that single form and apply all new grants atomically. Never preselect editing or silently reopen a declined scope. A cancelled, expired, missing, superseded or declined form authorizes nothing new. Show all decision-relevant text or refuse an oversized request. Do not truncate approval scope.

On acceptance issue a fresh opaque plan ID. Bind it to the current repository, policy, destination, model, review and editing generations, selected worktree and branch. Check both the registered worktree ID and the filesystem identities of its root and Git administrative directory to catch replacements at reused paths. For detached HEAD require the same detached checkout and approved commit or a descendant. For a branch require the same local branch and descent from its approved starting commit. A checkout change, ambiguous identity or missing ancestry pauses reuse. Returning to the original target restores eligibility if the grant is still active. A different target needs explicit authorization. This checkout binding applies to edits under the plan. Profile discovery and revocation work repository-wide.

Store one immutable scope per ID. An active name must be unambiguous in the repository. Reject conflicts, return the existing record for an identical authorized request and never silently replace it. A later plan with the same name receives a fresh ID after the previous one closes. No time-based expiration, implicit renewal or resurrection. A name, branch, plan file, checkbox, Git commit or ID alone cannot confer permission.

### Resume and close

- An active grant is permission to delegate during work requested by the user. It never schedules a turn. Require an unambiguous continuation request or an already active in-scope workflow. After a restart or compaction recover the exact record and compare the approved summary with the current plan, workflow records, receipts, outstanding changes and relevant checks. Report what is resuming before the first handoff. If progress is indeterminate, ask about progress, without repeating a settled permission question.
- A plan can be defined in conversation. Save enough approved scope to recognize it later. If a document is named, use a canonical project-relative regular file and treat it as supporting evidence. Missing or conflicting evidence pauses continuation. Progress marks, editorial edits, splitting tasks and ordinary corrections inside the approved scope do not require reapproval. New deliverables, changed boundaries or an expanded endpoint require explicit approval for the revised scope. Never silently follow a changed document. For a replacement, revoke the existing authorization and obtain a fresh grant. A plan grant never includes pre-existing file edits.
- **Uncommitted work.** For the first version, keep exceptions for existing edits in the current handoff only. The user must explicitly include the identified edits. Codex retains the exact HEAD, index and working preimages for that decision. Recheck them before dispatch. Later changes, a new task or lost context require fresh inclusion if the assigned paths are still dirty. Never repopulate `include_existing` from the saved plan. This question concerns only the overlapping edits. The rest of the plan remains authorized.
- Keep sequential handoffs, one writer per checkout, preimage checks and the existing user inclusion rule for dirty files. Derive a stable local task ID from the plan ID and a stable workflow task key, including a distinct correction round when appropriate. For an informal plan assign a short durable task key before the first handoff and recover it from the plan history. Do not use chat IDs, current HEAD or mutable prose as the identity. Bind the task key to the claimed receipt in the same transaction. The matching request returns its earlier disposition, changed inputs conflict. Never manufacture a fresh task ID to escape an uncertain outcome.
- A receipt records a handoff. Codex still verifies task completion. Compare actual edits, inspect any partial work and verify independently. Keep delegated authorship visible across chats. Use fresh native Codex reviewers for gates covering Antigravity edits or uncertain authorship. Preserve existing independent gates. If a turn was interrupted or the outcome is uncertain, pause dependent work and require reconciliation before continuing. Never silently replay an assignment.
- Codex calls `complete_plan` after the agreed endpoint and required verification and gates have been satisfied, or on explicit user closure. No extra confirmation for ordinary completion. An active writer blocks completion. Do not infer completion from inactivity, a single report or an edited checklist. Reconcile already finished work before resuming after a crash. A user stopping unfinished work can revoke immediately.
- `revoke_plan` works offline even if the target checkout is gone. It terminates that plan's authority and signals active work to stop. Completion and revocation are terminal, idempotent for the same action, and preserve the original terminal reason under races. Treat surviving changes as potentially partial. A new task outside this plan requires its own explicit direction.

### Independent review after closure

Keep attribution available when a plan closes or permission is withdrawn. Codex records the delegated task key, affected paths, revision range and surviving partial work in the existing workflow record. Never create an authorization file in the project. If the workflow lacks a record, use the local receipt history as a conservative signal.

Allow `plan_status` without an ID to enumerate plans for this repository, including completed, revoked and invalidated ones, with bounded pages. With an ID return its tasks, receipt dispositions and assigned paths, including interrupted attempts. Store approved task keys and exact assigned paths in local receipt metadata at reservation. Before a cumulative or cross-session review, reconcile the requested range against workflow records and relevant history, including other linked checkouts whose changes may have been integrated. A path match warrants investigation and a missing match alone cannot establish authorship. Route the affected gate to a fresh native reviewer whenever delegated work might be included and the available records cannot rule it out. This also covers legacy edits with incomplete attribution. Do not start a provider call to reconstruct history.

## Service boundaries and storage

Extend the existing private database with companion records, preserving old positional inserts, task identities and receipts. Keep profile version and approval binding, plan ID, approved metadata, target, creation and closure information, and plan-to-task receipt links locally. Bound and screen human-facing names, scope and criteria. No prompts, chat transcripts, full plan text, file contents, provider reports or credentials in the profile. Avoid sensitive details in metadata. Keep it out of the repository, vault, provider prompt and global MCP guidance. Limit discovery to the active repository, returning compact active plan summaries and a bounded detail/history lookup by exact ID with pagination for longer histories.

- Extend `status` and `doctor` without removing the current fields. Show profile state, automatic investigation eligibility, editing decision, active plans and reasons for any blocked use. Keep provider readiness separate. `plan_status` returns the exact approved scope, target, current applicability, terminal status and per-task receipt metadata. Use the issued plan ID for closure and revocation. Allow an exact plan lookup from any linked checkout so a deleted target can still be revoked. Reject extraneous fields and ambiguous targets. Keep local status and revocation possible without a ready provider.
- Keep `review` routing intact. Distinguish automatic investigations on `delegate(kind=delegate)` with a controller origin, allowed only on this read-only path with an active Balanced grant. Preserve explicit requests, existing deduplication and no delegation fallback. Reject automatic draft requests and any writable fields. Keep this routing distinction local to CrossReview.
- For `delegate(kind=implement)`, use the existing optional `plan` field as the opaque authorized ID on new plan-bound calls. Reject unknown or stale values, including old free-text labels, before launch. Preserve duplicate recovery for historical receipts without running them. An omitted plan still requires explicit current single-task intent. Never drop the plan field to bypass refusal. The trusted controller interprets the user's words and checks semantic scope, completion and progress. The service validates structured permissions, identity, terminal states, target and task invariants. It cannot prove chat intent or semantic equivalence from MCP arguments.
- Reject local-only or child dispatch, vault targets and ambiguous workspaces. Recheck authority after human approval, in the receipt claim transaction, before launch and prompt submission, during permission waits and monitoring, and before committing success. Gate plan closure and claims transactionally. Cancellation or withdrawal wins over late responses. Never hold a database transaction while waiting for a form or model. Retain recovery, final observation and the existing vault exclusion for live owners.
- Editing disable invalidates pending editing forms and all plan grants while leaving reviews and investigations available. Full disable also revokes the profile and all pending permissions. Generation changes must invalidate stale approvals, including rapid re-enable and disable from a compatible older process. A plan-only revocation must not cancel unrelated work. Existing repository consent and plan authority cannot answer native action prompts. Neither a profile nor a plan can override stock approval review.

## Acceptance and delivery

Start with synthetic offline tests and stock clients in disposable profiles. Verify that a new session discovers the right profile without network access, that fresh, upgraded, refused and disabled repositories behave correctly, and that clones, linked worktrees and account changes follow their stated rules. Test both initial forms, legacy decisions, simultaneous clients, unavailable forms, stale responses, revocation during dispatch and same-name reuse.

Demonstrate a twelve-task plan resumed after five tasks in a fresh conversation. The sixth task can proceed without reauthorization. A duplicate fifth task sends nothing. A status question, local-only turn, conflicting revision, changed checkout, unrelated plan and completed or revoked plan cannot resume edits. Exercise uncertain and partial receipts, dirty file overlap after a restart, task splitting, correction rounds, native review routing after closure, refusal of a combined plan form and completion races. Confirm local profile metadata stays out of prompts and no automatic enrollment, fallback, retry or quota refresh is introduced.

The builder owns internal schema names, indexes, exact output bounds and error labels, fixture structure and code organization. Prefer existing consent, receipt, routing and monitoring code. Implementation planning follows design approval. Installation, live transfers and publication remain separate decisions.
