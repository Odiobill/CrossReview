# Codex → Antigravity review delegation

25 December 2026 · Revised MVP design after the [feasibility spike](../../validation/2026-12-25-review-delegation-spike.md) · [Implementation plan](../plans/2026-12-25-codex-agy-review.md)

## Decision

Codex owns the workflow, implementation, fixes and final decision. When a workflow would send a review to a separate agent, Codex sends the same assignment to Antigravity through one local MCP tool. Antigravity returns findings. Codex applies the workflow's existing review criteria. A negative verdict is a successful review.

This is for one developer using both subscriptions on the same machine. Implementation consumes OpenAI quota. Independent reviews use Google's quota and bring a second model family into the workflow. Desktop is the primary target, with the local CLI as a second supported host. The MVP succeeds when a real Superpowers task goes through review, correction and re-review without manual dispatch or misleading attribution.

## What the spike established

| Question | Evidence | Consequence |
| --- | --- | --- |
| Can ACP distinguish quota from success? | A real desktop log supplied the error signature. A loopback backend reproduced it through agy 1.6.3 as a text warning followed by `end_turn`. Invalid arguments also produced `end_turn`. | Inspect terminal output before success. Require evidence of completion. A naturally exhausted ACP account and mid-review exhaustion still need confirmation. |
| Can the plugin supply instructions? | Both CLI and bundled app server sent a trusted startup hook's marker to a local model fixture. Changing package contents invalidated trust. Disabling the plugin removed the marker in a fresh CLI session. | Bundle a trusted hook. Check actual completion after installation or upgrade. Delivery alone cannot guarantee model compliance. |
| Can a bundled tool run long enough? | Both hosts timed out a four-second call at two seconds and completed a 62-second call with a 1,860-second limit. A model-issued call also needed tool approval. | Give the bridge its own earlier deadline. Configure approval specifically for the review tool. |
| Can agy use a desktop worktree? | An MCP child of the bundled app server reused login, read three ignored files in a linked worktree and approved the fixed deadline example. Direct ACP caught the original bug. An outer shell sandbox blocked loopback. | Use the actual worktree and agy's own tools. Verify the visible desktop app and intended permission mode during acceptance. |

The spike used Linux, Codex 0.180.0-alpha.5.1, agy 1.6.3 and Superpowers 7.1.0. It used default agy permissions for read-only examples. The unrestricted launch below is a design choice from the original draft and still needs a live check.

## Global constraints

- Build under `mvp/` from scratch. Leave the existing plugin, marketplace, tests and installed configuration untouched.
- Target local Linux desktop and CLI, Node.js 24 and a logged-in `agy` on PATH. Use TypeScript and the official ACP and MCP SDKs.
- Ship `agy-review@crossreview-mvp` with one server `agy_review` and one tool `review(prompt, cwd)`.
- Use a synchronous trusted `SessionStart` hook. Never edit global `AGENTS.md` or patch Superpowers.
- Launch `agy acp --dangerously-skip-permissions` with the default model. One fresh process and session per call. No bridge retry.
- Default bridge timeout is 1,800 seconds. Bundled `tool_timeout_sec` is 1,860. Set `tools.review.approval_mode` to `approve` only for this tool.
- Delegate separate reviews only. Keep implementation, inline checks, self-review and built-in `/review` native.
- Only confirmed individual quota exhaustion permits one native fallback. Surface every other failure. Never accept partial output.

Excluded from this release are cloud execution, reverse delegation, provider chains, model or effort controls, a new UI, custom sandboxing and permission management. Do not carry forward previous orchestration or add adapters for hypothetical providers.

## Routing and attribution

The plugin's command hook emits `hookSpecificOutput.hookEventName = "SessionStart"` and the routing rule as `additionalContext`. Use the installed plugin root to locate the hook. The rule applies to any workflow asking for an independent reviewer of code, plans, specs or designs. Follow the workflow's decision about whether to dispatch. Never create an extra review just because the tool exists.

For Superpowers 7.1.0 this includes separately dispatched builder checks, pre-flight reviews, **one combined task reviewer** covering specification and quality, re-reviews and the final branch reviewer. Keep its brief, implementer report, diff paths, base and head commits, global constraints and requested output format. Scoped re-reviews use the fix diff and return the workflow’s per-finding verdicts. A mandatory native subagent model field is dispatch metadata. Leave agy's model selection alone. An inline workflow remains inline even when the tool is present.

| Outcome | Codex action |
| --- | --- |
| `ok` | Begin the review summary with “Reviewed by Antigravity.” on its own line. Apply the report to the original workflow, including fix loops and items the reviewer could not verify. |
| `quota_exhausted` | Dispatch the original native reviewer once with the original brief, explicitly bypassing this rule for that dispatch. After it returns, say “Antigravity quota exhausted, reviewed natively by Codex.” If native review fails, report that failure without claiming completion. The next independent review tries Antigravity again. |
| `error`, malformed result, rejected call or missing tool while the rule is active | Stop the review step and report the failure. No native replacement or approval. |
| Disabled or removed plugin in a new session | No hook and no tool. Normal native behaviour without a plugin notice. |

A hook that never runs cannot warn about its own absence. Setup must confirm a successful hook event and a model-issued tool call. Recheck after package changes and begin a fresh session after enabling or disabling. If an active session retains stale instructions, a missing tool is visible as an error.

## Tool and process contract

Both inputs are required strings. Preserve the nonblank reviewer prompt exactly. Require an absolute path to an existing worktree or repository directory, including linked checkouts with a `.git` file. Use that directory for both process launch and ACP `session/new`, even when the server starts elsewhere. Do not replace it with the main checkout. Reject invalid inputs before spawning.

Return one discriminated result as MCP structured content with an equivalent JSON text representation for clients that render only text.

```ts
type ReviewResult =
  | { status: "ok", reviewer: "antigravity", review: string }
  | { status: "quota_exhausted", reviewer: "antigravity", detail: string }
  | { status: "error", detail: string }
```

The quota result identifies the attempted provider. Only Codex can attest to the subsequent native review. Keep diagnostics short and specific to the failing stage. Exclude credentials, environment dumps, full prompts, raw logs and partial reviews. Reserve stdout for MCP.

1. Start the deadline before launch. Spawn directly without a shell. Initialize ACP with empty client capabilities and create a session with `mcpServers: []`. Antigravity uses its own filesystem and tools. Do not send model overrides or change login state.
2. Send the original brief followed by a transport instruction asking for a unique final line `AGY_REVIEW_DONE_<uuid>` after the complete report. Generate a fresh UUID per call. This extra line is the only change to the requested response format. Strip it before returning the report. Validate compatibility with the actual template early.
3. Collect text only from this session's `agent_message_chunk` updates in order. Preserve message boundaries where available. Ignore thoughts, tool output and unrelated sessions. Join split chunks before classification.
4. On completion, failure, cancellation or server shutdown, release streams and timers, terminate the owned process group and reap the child. Escalate from TERM to KILL after two seconds if needed. No cross-call cleanup. A cleanup failure cannot yield approval.

Allow a positive integer `AGY_REVIEW_TIMEOUT_SEC` override up to 1,800 seconds for shorter local runs. Invalid values fail visibly. The one-minute margin gives the bridge time to stop the child and return a useful error ahead of the host timeout. If the host cancels first, finish cleanup even if the caller is gone.

### Result precedence

| Priority | Evidence | Result |
| --- | --- | --- |
| 1 | Local timeout or cancellation, failed launch, authentication failure, RPC failure, crash, lost transport or abnormal stop | `error`. A late `end_turn` cannot reverse a prior failure. |
| 2 | Normal stop with a terminal standalone agy warning beginning `⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached.` | `quota_exhausted`. Allow trailing reset information. Discard earlier partial text. |
| 3 | Normal stop, nonempty report and exactly one matching completion marker alone on the last line | `ok`. Preserve the report's formatting and verdicts. |
| 4 | Everything else, including a generic warning, bare 429, temporary capacity problem, blank report or absent/wrong marker | `error`. Show the relevant failure or incomplete-review diagnostic. |

Match the quota signature only on the final nonblank warning line outside quoted or fenced review examples. A properly completed report quoting the signature is ordinary content. Preserve Superpowers' “⚠️ Cannot verify from diff” findings. An unmarked partial report followed by a terminal quota warning must never reach the workflow as a review. The marker signals that the agent finished writing. Codex still evaluates the report against the workflow’s requirements. Expand recognized signatures only with captured evidence.

## Packaging and acceptance

Bundle the TypeScript server with its dependencies in a local marketplace package. Keep the hook small and independent of server startup. A user trusts the installed hook during setup. The plugin explicitly approves only its review tool. The agy flag separately permits commands and edits without prompting under the local account. This is a trusted-machine design. A review brief requests review only, but cannot enforce read-only access.

| Check | Required evidence |
| --- | --- |
| Offline tests | Scripted ACP child covers success, negative verdict, quota, partial output, non-quota warnings, hang, crash, cancellation, concurrent calls and cleanup. Exercise the built server over MCP stdio. |
| Live ACP | In a disposable worktree with the real Superpowers template, reproduce the strict `>` deadline bug and `>=` fix. Verify marker removal, both verdicts, real file access, intended launch permissions and unchanged files. |
| Desktop first | In a fresh session with unmodified Superpowers, inspect actual dispatch history for combined review, re-review and final review. Self-review and `/review` stay native. Verify attribution, one forced quota fallback, a hard error and a disabled fresh session. |
| CLI smoke | Repeat a model-issued review with the installed package and no per-review interaction. Verify a disabled fresh session uses native routing. |

Use disposable test fixtures for injected outcomes. Never spend the account down to prove fallback. Record observed and simulated outcomes separately, including any unrun checks. The release decision depends on live routing and completion evidence. The feasibility spike alone does not establish either.
