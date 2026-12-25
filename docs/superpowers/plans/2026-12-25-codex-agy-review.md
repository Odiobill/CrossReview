# Codex → Antigravity Review Delegation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically send independent reviews to Antigravity, preserve the workflow's verdicts and disclose the actual reviewer.

**Architecture:** A trusted startup hook supplies a routing instruction to Codex. One local MCP tool wraps each brief in a fresh ACP session, validates the completed report and returns a typed result. Codex owns the single native quota fallback.

**Tech Stack:** Node.js 24, npm, TypeScript, Node test runner, `@agentclientprotocol/sdk`, `@modelcontextprotocol/sdk`, Zod and esbuild.

**Spec:** [Revised design](../specs/2026-12-25-codex-agy-review-design.md) · [Spike evidence](../../validation/2026-12-25-review-delegation-spike.md)

## Global Constraints

- Build under `mvp/` from scratch. Leave the existing plugin, marketplace, tests and installed configuration untouched.
- Target local Linux desktop and CLI, Node.js 24 and a logged-in `agy` on PATH. Use TypeScript and the official ACP and MCP SDKs.
- Ship `agy-review@crossreview-mvp` with one server `agy_review` and one tool `review(prompt, cwd)`.
- Use a synchronous trusted `SessionStart` hook. Never edit global `AGENTS.md` or patch Superpowers.
- Launch `agy acp --dangerously-skip-permissions` with the default model. One fresh process and session per call. No bridge retry.
- Default bridge timeout is 1,800 seconds. Bundled `tool_timeout_sec` is 1,860. Set `tools.review.approval_mode` to `approve` only for this tool.
- Delegate separate reviews only. Keep implementation, inline checks, self-review and built-in `/review` native.
- Only confirmed individual quota exhaustion permits one native fallback. Surface every other failure. Never accept partial output.

## Review Focus

1. A report discusses 429s or contains a legitimate Superpowers warning. Keep its verdict intact. Exercise in Task 1.
2. A warning split across updates follows partial findings. Discard the findings and classify once. Exercise in Tasks 1 and 2.
3. A timeout races a late success while a second review runs. Reap only the expired call. Exercise in Task 2.
4. Plugin installation changes working directories, including paths with spaces. Review the supplied linked checkout. Exercise in Tasks 2 and 3.
5. The tool is visible but startup trust has lapsed, or native fallback triggers routing again. Detect both in Tasks 4 and 5.

## File map and execution

Run commands from `mvp/` after creating it. Each commit command assumes that working directory. All paths below are relative to that directory. Stage only the named files. Keep this plan, its spec and the spike report together in the execution checkout before starting. Use native reviews for the implementation itself until the candidate passes acceptance.

| Area | Responsibility |
| --- | --- |
| `src/result.ts` | Prompt suffix and pure outcome classification |
| `src/review.ts` | Input validation, ACP exchange, deadlines and child ownership |
| `src/server.ts`, `build.mjs` | MCP stdio boundary and a self-contained Node bundle |
| `market/` | Local marketplace, manifest, MCP settings and routing hook |
| `test/`, `live/` | Offline tests and explicitly invoked live checks |
| `README.md`, `acceptance.md` | Setup, troubleshooting and observed release evidence |

---

### Task 1: Classify completed reports and warnings

**Files:** Create `package.json`, `package-lock.json`, `tsconfig.json`, `.gitignore`, `src/result.ts`, `test/result.test.ts`.

**Interfaces:** Export the spec's `ReviewResult`, `withMarker(prompt: string, marker: string): string` and `classify(text: string, stopReason: string, marker: string): ReviewResult`. The process owner handles errors that occur before normal completion.

- [ ] **Set up a private ESM package.** Start in the repository root with `mkdir mvp && cd mvp`. Use strict NodeNext, ES2023, no emit, `allowImportingTsExtensions` and erasable syntax. Define `check` as `tsc --noEmit` and `test` as `node --test test/*.test.ts`. Ignore `node_modules/` and `market/plugin/server.mjs`. Pin the development tools and commit the lockfile.

```bash
npm install --save-dev --save-exact typescript@5.9.3 @types/node@24.19.5
```

- [ ] **Write the classifier cases.** Use `node:test` and strict assertions. Set `m` to a fixed test marker and `q` to `⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached.`. Include the following assertions in named tests.

```ts
assert.ok(withMarker(brief, m).startsWith(brief + "\n\n"))
assert.deepEqual(classify("Needs fixes\n" + m + "\n", "end_turn", m),
  {status: "ok", reviewer: "antigravity", review: "Needs fixes"})
assert.deepEqual(classify("partial\n" + q, "end_turn", m),
  {status: "quota_exhausted", reviewer: "antigravity", detail: q})
assert.equal(classify(q, "cancelled", m).status, "error")
assert.equal(classify("⚠️ Cannot verify from diff\n" + q + "\n" + m, "end_turn", m).status, "ok")
```

- [ ] **Add negative controls.** Assert `error` without a review field for empty text, marker alone, wrong or duplicate marker, trailing text after a marker, generic 429, the spike's 400 and executor warnings, blockquoted quota, an unclosed fenced example containing quota and truncated output. Assert CRLF input with reset information still matches quota.
- [ ] **Run** `node --test test/result.test.ts`. Expect a missing module failure.
- [ ] **Implement** the two functions in `src/result.ts` following the spec's precedence table. Preserve internal whitespace. Append a transport-only instruction to print the supplied marker exactly once after a complete report, including negative verdicts. Never accept a marker found only inside prose.
- [ ] **Verify** `npm run check && npm test` passes with every outcome covered.
- [ ] **Commit** with `git add .gitignore package.json package-lock.json tsconfig.json src/result.ts test/result.test.ts && git commit -m "Classify completed Antigravity reviews and quota warnings"`.

### Task 2: Run one isolated ACP review and prove the marker

**Files:** Create `src/review.ts`, `test/fake-agy.mjs`, `test/review.test.ts`, `live/review.ts`. Modify `package.json` and `package-lock.json`.

**Interfaces:** Consume Task 1's exports. Export `type ReviewInput = { prompt: string, cwd: string }` and `review(input: ReviewInput, signal?: AbortSignal): Promise<ReviewResult>`. Use a test-only PATH containing a fake executable named `agy`. Keep test controls out of the shipped API.

- [ ] **Install** `npm install --save-exact @agentclientprotocol/sdk@2.16.1 zod@4.6.7`. Keep the ACP SDK's optional MCP server integration unused.
- [ ] **Write an executable fake** that reads ACP JSON lines and records arguments, process group, session, working directory and method order inside each temporary fixture. Script responses per fixture directory. Echo the received marker on success. Support a split warning after partial output, invalid response, auth rejection, crash, ignored TERM, delayed reply and a descendant process. Give each test an isolated environment and restore PATH after the run.
- [ ] **Write test cases** for these outcomes with fresh temporary directories, including a linked Git worktree with spaces. Assert the exact flags, empty client capabilities, `mcpServers: []`, matching process and session cwd, unchanged brief prefix, distinct session IDs and fresh markers. Ignore thoughts, tool output and other sessions.

```ts
assert.equal((await review(splitQuota)).status, "quota_exhausted")
assert.equal((await review(afterReset)).status, "ok")
assert.deepEqual((await Promise.all([review(hang), review(fast)])).map(r => r.status), ["error", "ok"])
assert.throws(() => process.kill(-expiredGroup, 0), {code: "ESRCH"})
```

- [ ] **Cover failure precedence.** Assert no launch for blank prompt, relative or absent directory, invalid timeout and pre-aborted signal. With a one-second timeout, cover hung initialization and an `end_turn` emitted on TERM. Abort during prompt. Assert `error`, one launch at most, bounded completion and no surviving child group after each outcome. Include missing executable, transport EOF and invalid arguments.
- [ ] **Run** `node --test test/review.test.ts`. Expect a missing `review.ts` failure.
- [ ] **Implement** `review` in `src/review.ts`. Resolve the timeout from `AGY_REVIEW_TIMEOUT_SEC` in the range 1–1800. Use a detached Linux process group and SDK stdio connection. Generate `AGY_REVIEW_DONE_<uuid>` with `randomUUID()` and append it via `withMarker`. Use the supplied absolute repository directory for both spawn and `session/new`. Drain stderr safely. Latch cancellation, timeout or transport failure before cleanup. Terminate, wait, escalate after two seconds and reap the owned child in all paths. Pass only matching agent text to Task 1.
- [ ] **Verify offline** with `npm run check && npm test`. Expect all tests to pass without Google traffic.
- [ ] **Create a live compatibility check** in `live/review.ts`. Accept the installed Superpowers skill directory as argument. Fill its actual task-reviewer template using synthetic ignored brief, report and diff files and real base/head commits in a disposable linked checkout. Use the deadline example from the spike. Assert complete reports, both verdicts, a finding on equality for `>`, approval for `>=` with three boundary tests, no leaked marker and no file changes. Clean up the fixture in all cases.
- [ ] **Run** `node live/review.ts "$HOME/.codex/plugins/cache/openai-curated-remote/superpowers/7.1.0/skills/subagent-driven-development"` on the intended trusted machine. Expect two successful calls and opposing verdicts. If the marker conflicts with the real format, revise the suffix and its tests before packaging. Record a blocked live run honestly.
- [ ] **Commit** with `git add src/review.ts test/fake-agy.mjs test/review.test.ts live/review.ts package.json package-lock.json && git commit -m "Run one bounded ACP review per request"`.

### Task 3: Expose the single MCP tool as a standalone bundle

**Files:** Create `src/server.ts`, `build.mjs`, `market/plugin/.mcp.json`, `test/server.test.ts`. Modify `package.json` and `package-lock.json`.

**Interfaces:** Consume Task 2's `review(input, signal)`. Produce `market/plugin/server.mjs`. The tool returns the spec's object as `structuredContent` and exactly one matching text block. Use `isError: true` for `error` only. Invalid MCP requests can fail protocol validation before the handler.

- [ ] **Install** `npm install --save-exact @modelcontextprotocol/sdk@1.32.3 && npm install --save-dev --save-exact esbuild@0.28.2`. Define `build` as `node build.mjs` and `pretest` as `npm run build`.
- [ ] **Write stdio integration tests** using the MCP SDK client, Task 2's fake and a copy of the bundle in a directory outside the package with no dependencies. Launch from a different directory. Use the three result shapes from the spec as expected values and check that diagnostics exclude injected secret and prompt sentinels. Assert the input schema requires only `prompt` and `cwd`, invalid requests never start agy, and cancellation and server stdin closure reap the active child.

```ts
assert.deepEqual((await client.listTools()).tools.map(t => t.name), ["review"])
assert.deepEqual(result.structuredContent, expected)
assert.deepEqual(result.content, [{type: "text", text: JSON.stringify(expected)}])
assert.equal(Boolean(result.isError), expected.status === "error")
```

- [ ] **Run** `node --test test/server.test.ts`. Expect the bundle to be absent.
- [ ] **Implement** `src/server.ts` with the official stdio server, strict input validation, SDK request cancellation and shutdown cancellation for every active call. Preserve quota as a handled outcome. Send no logs to stdout.
- [ ] **Build** a bundled Node 24 ESM entry with esbuild in `build.mjs`. Declare command `node`, args `["./server.mjs"]`, plugin-relative `cwd: "."`, the timeout and tool-specific approval under `mcpServers.agy_review` in `.mcp.json`. Check the packaged path through an actual install in Task 4.
- [ ] **Verify** `npm run check && npm test` returns all green for success, quota, error, validation and shutdown against the standalone bundle.
- [ ] **Commit** with `git add src/server.ts build.mjs market/plugin/.mcp.json test/server.test.ts package.json package-lock.json && git commit -m "Bundle a single typed review tool for Codex"`.

### Task 4: Install a trusted routing hook and verify both host paths

**Files:** Create `market/.agents/plugins/marketplace.json`, `market/plugin/.codex-plugin/plugin.json`, `market/plugin/hooks/hooks.json`, `market/plugin/hooks/route.mjs`, `test/package.test.ts`, `live/hosts.mjs` and `README.md`.

**Interfaces:** Consume the built package from Task 3. Emit the routing rule on stdout as one JSON object. The installation source is the absolute `market/` directory. Document the two exact attribution sentences from the spec.

- [ ] **Write package tests** that run the hook from an unrelated directory with `PLUGIN_ROOT` set. Parse its stdout and assert the checks below. Also assert the manifest resolves every referenced file, only `review` is preapproved, and the rule covers combined review, re-review, inline work, self-review, `/review`, missing tool and one native fallback without recursion.

```ts
assert.equal(output.hookSpecificOutput.hookEventName, "SessionStart")
assert.ok(rule.includes("Reviewed by Antigravity."))
assert.ok(rule.includes("Antigravity quota exhausted, reviewed natively by Codex."))
assert.equal(server.tool_timeout_sec, 1860)
assert.deepEqual(server.tools, {review: {approval_mode: "approve"}})
```

- [ ] **Run** `node --test test/package.test.ts`. Expect missing package files.
- [ ] **Implement** the local marketplace with source `./plugin`, version `0.1.0`, `ON_USE` authentication policy, manifest references to `./.mcp.json` and `./hooks/hooks.json`, and synchronous command `node "$PLUGIN_ROOT/hooks/route.mjs"`. Keep the rule workflow-neutral and follow the spec's routing table verbatim for notices. Never ask Codex to spawn an extra reviewer.
- [ ] **Add the host check** in `live/hosts.mjs`. Use an isolated temporary `CODEX_HOME`, local marketplace, fake agy and loopback Responses fixture. Exercise `codex exec` and the bundled `codex app-server --stdio` through model-issued calls. Verify first-request hook text, successful hook completion, plugin-relative launch and returned review text. Check the untrusted and changed-package cases, then disable and start fresh. Never modify real hook trust. Clean up temporary state.
- [ ] **Document** `npm ci && npm run build`, local marketplace add/install and removal, hook review, explicit trust after updates, the unrestricted execution implications, login and PATH, loopback failures, expired trust and worktree selection in `README.md`. A successful direct RPC alone cannot prove approval.
- [ ] **Verify** `npm ci && npm run check && npm test && node live/hosts.mjs`. Expect both trusted hosts to deliver the rule and complete the model-issued call, an untrusted or changed hook to fail readiness, and disabled sessions to contain neither rule nor tool.
- [ ] **Commit** with `git add market/.agents/plugins/marketplace.json market/plugin/.codex-plugin/plugin.json market/plugin/hooks test/package.test.ts live/hosts.mjs README.md && git commit -m "Route independent reviews through a trusted Codex startup hook"`.

### Task 5: Prove automatic dispatch in the real workflow

**Files:** Create `acceptance.md`. Reuse Task 2's synthetic example and fake ACP executable, Task 4's installed package and the unmodified Superpowers workflow.

**Interfaces:** The inputs are a fresh desktop profile, a CLI test home, the built local marketplace and a disposable linked checkout. The output is a sanitized record of actual tool history, attribution and verdicts. Use observed history as the source of truth.

- [ ] **Create a results table** in `acceptance.md` with columns for host and version, scenario, actual tool calls, actual reviewer, first summary line, verdict, evidence and status. Mark cases unrun until observed. Label simulated quota separately from real ACP traffic.
- [ ] **Establish the baseline.** With the candidate disabled, run an independent review in a new desktop test session. Confirm native dispatch, no plugin notice and no candidate tool in the session.
- [ ] **Prepare the fixture.** In a disposable checkout, provide a one-task plan, a committed implementation using `now > deadline`, tests for before and after, and a matching brief and implementer report. The spec requires equality. Start the task review from the completed implementation so a correct first-pass implementer cannot remove the test defect before review. Keep pre-flight calls separate from task review counts.
- [ ] **Run desktop first.** Enable and trust the candidate in the test profile. In a fresh session ask Codex to resume the unmodified Superpowers workflow at the pending review without naming a tool or reviewer. Expect one combined task call, identification of the equality bug, a native fix and regression test, a fresh scoped re-review returning `ADDRESSED` and one final branch review. Inspect actual calls, attribution for every report and absence of per-review prompts.
- [ ] **Check the exclusions.** Inspect the implementer's self-review during the fix. Run an inline-only check and built-in `/review` separately. Expect zero candidate calls in all three cases.
- [ ] **Force quota** using the test-only fake agy on the isolated host PATH. Return the exact quota warning after partial text. Require one native reviewer, the fallback notice only after completion, zero leaked findings and a fresh Antigravity attempt on the next independent review. Restore real agy for the next successful call.
- [ ] **Force a 400 and a missing tool** with the rule active in separate fixtures. Require visible errors and zero native replacements. Disable the candidate and verify ordinary native dispatch in a new session.
- [ ] **Smoke-test the local CLI** with a fresh trusted session, a real model-issued review, attribution and no interactive prompt. Confirm native behaviour after disabling in a fresh session.
- [ ] **Verify** `npm run check && npm test` passes. Compare the results table with actual history and remove only the temporary test installations and worktrees. Any unobserved, failed or blocked required case prevents a release claim. Keep raw prompts, credentials and personal logs out of the report.
- [ ] **Commit** with `git add acceptance.md && git commit -m "Record desktop and CLI review delegation acceptance"`.
