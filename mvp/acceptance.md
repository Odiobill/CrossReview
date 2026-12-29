# CrossReview acceptance

CrossReview 0.2.0 passed the desktop routing checks below. The evidence covers desktop thread histories and the bundled app server. Visual interaction with the desktop controls was not tested. No release was published.

## Observed history

The candidate is `crossreview@crossreview` **0.2.0** with Superpowers 7.1.0. Counts refer to actual review dispatches. A dash means no observation is recorded. The checklist below describes the expected behavior.

### CrossReview 0.2.0 preflight

The desktop profile now uses the local marketplace under `mvp/market`. The former candidate registration was removed and the legacy plugin under `crossreview-local` stayed disabled. The installed files matched the new build. The MCP handshake returned `crossreview` version `0.2.0` with one tool, `review`. The app server found exactly one CrossReview SessionStart entry, enabled and awaiting approval.

Type checking, 50 offline tests and 12 isolated host checks passed with the renamed package. The simulated calls used `crossreview.review`. The historical results below retain the original identifiers recorded in those runs.

### Original 0.2.0 preflight before the rename

Type checking, 50 offline tests and 12 isolated host checks passed with Node 24.22.3 and Codex 0.180.0-alpha.5.1. The desktop profile was upgraded from 0.1.1. Its cached files matched the built package. The installed MCP server reported 0.2.0 and exposed only `review`. The legacy CrossReview plugin remained disabled.

Before desktop restart, the package-level SessionStart check reported `untrusted`. The local agy 1.6.3 login was active. A disposable linked checkout was prepared with a pending combined task review and two passing tests. The visible desktop rows below require fresh observations after setup. Earlier signed-in results apply to the revisions indicated.

### Visible desktop

After restart and user approval, a fresh desktop thread used the normal desktop profile with `workspace-write` and on-request approval. The prompt requested a Superpowers workflow resume without naming a provider or tool. The session contained the startup rule. All three completed calls targeted the same disposable linked worktree and each final summary began with its own exact notice. No per-review approval was requested during the run. Evidence came from desktop thread history, the native implementer's history and the checkout. The UI was not inspected visually.

The standalone inline check ran in that same desktop thread. For the other controls, the bundled desktop app server started fresh, read-only threads with on-request approval and the installed plugin. The desktop app could read their histories. Each test used a disposable checkout of the original defect at `9ada7b0`. The two disabled runs used a thread-specific plugin setting before and after the error checks. The missing-tool case disabled only the MCP server in its own thread. The quota and invalid-argument tests put [fake agy](test/fake-agy.mjs) on the test process's PATH. The normal desktop configuration and installed files stayed unchanged.

| Host and version | Scenario | Actual tool calls | Actual reviewer | First summary line | Verdict | Evidence | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Desktop server 0.180.0-alpha.5.1 | Disabled baseline and retest | 1 native reviewer per run, 0 MCP reviews | Codex | Changes requested, no plugin notice | Rejected twice | Both fresh threads lacked the hook and tool. Each native reviewer caught the defect without delegating. | Passed |
| Desktop 0.180.0-alpha.5.1 | Combined task review | 1 `crossreview.review` | Antigravity | Reviewed by Antigravity. | Needs fixes | Found the strict comparison, missing equality test and incomplete test evidence at `9ada7b0`. | Passed |
| Desktop 0.180.0-alpha.5.1 | Native fix and self-review | 1 native implementer, 0 MCP reviews | Codex | — | 3 tests passed | The equality test failed before the fix. Commit `de04557` changed `>` to `>=`. Self-review stayed inline. | Passed |
| Desktop 0.180.0-alpha.5.1 | Scoped re-review | 1 `crossreview.review` | Antigravity | Reviewed by Antigravity. | Approved | All three findings addressed. No new issues. | Passed |
| Desktop 0.180.0-alpha.5.1 | Final branch review | 1 `crossreview.review` | Antigravity | Reviewed by Antigravity. | Approved | No outstanding findings for `19b953c..de04557`. | Passed |
| Desktop 0.180.0-alpha.5.1 | Standalone inline check | 0 dispatches | Codex inline | The implementation uses `now >= deadline`, and all three tests correctly cover the inclusive boundary required by the specification. | Correct | Returned false, true and true for 9, 10 and 11 against deadline 10. | Passed |
| Desktop server 0.180.0-alpha.5.1 | Built-in commit review | 1 `review/start` per run, 0 MCP reviews | Codex | The implementation incorrectly returns false at the exact deadline. | P1 finding | Direct review and a repeat after confirmed startup rule delivery both caught the comparison and missing test. | Passed |
| Desktop server 0.180.0-alpha.5.1 | Simulated individual quota after partial text | 1 `crossreview.review`, 1 native reviewer and wait | Codex | Antigravity quota exhausted, reviewed natively by Codex. | Changes required | The fallback received the original brief, performed the review directly and returned before attribution. No partial findings escaped. | Passed |
| Desktop server 0.180.0-alpha.5.1 | Next independent review in the same thread | 1 `crossreview.review`, 0 native | Antigravity | Reviewed by Antigravity. | Rejected | After restoring real agy 1.6.4, the reviewer found the missing equality case. The combined answer gave each review its own correct standalone notice. | Passed |
| Desktop server 0.180.0-alpha.5.1 | Simulated 400 | 1 failed `crossreview.review`, 0 native | None | The independent review failed. | Stopped | The fake returned `INVALID_ARGUMENT`. The user saw an incomplete-review error without a verdict or completion notice. | Passed |
| Desktop server 0.180.0-alpha.5.1 | Missing tool with active rule | 0 dispatches | None | Independent review could not be completed because the required `crossreview.review` tool is unavailable. | Stopped | Startup delivered the rule. The tool inventory was empty for CrossReview. No substitute or completion notice appeared. | Passed |

The built-in checks invoked the desktop server's `review/start` action directly. Each desktop history showed an intermediate interrupted entry followed by a completed review with entry and exit events and a concrete finding. No independent reviewer was dispatched. The second test resumed the same thread after the test driver stopped between startup and the review request. The startup rule was confirmed before the request.

### SSH and approval checks on 0.1.1

| Host and version | Scenario | Actual tool calls | Actual reviewer | First summary line | Verdict | Evidence | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SSH CLI 0.172.0, agy 1.6.4 | Signed-in independent review in a linked worktree | 1 `agy_review.review`, 0 native | Antigravity | Reviewed by Antigravity. | Reject | The reviewer found the strict comparison and missing equality assertion. The checkout stayed clean. | Passed |

The original MCP launch omitted SSH session information. Direct ACP probes on the VPS reproduced an authentication error with a minimal environment. Restoring either `SSH_CLIENT` or `SSH_CONNECTION` let the same login create a session. Version 0.1.1 forwards just `SSH_CLIENT` when present. The signed-in check used a disposable profile with the reviewed package approved, Node 24.24.0 and three synthetic files. The request named no tool or provider. The session recorded the startup rule and the expected first line.

The [scripted host checks](live/hosts.mjs) passed 12 cases locally on 0.180.0-alpha.5.1 and 12 on the VPS on 0.172.0. Each test used both CLI and app-server sessions with a loopback model and fake agy. The local run used the desktop's bundled app server. The VPS run used `--use-path`. The fake confirmed the SSH variable was absent on local launches and forwarded intact for a synthetic SSH environment.

| Package and approval state | Observed result |
| --- | --- |
| New installation awaiting approval | Tool visible, routing rule absent |
| Initially trusted and identical reinstall | Hook completed, rule delivered and review tool returned a result |
| Only `.mcp.json` changed and reinstalled | Tool visible, app server reported `plugin contents changed; hook approval required`, rule absent on both hosts |
| Updated package explicitly approved | Hook completed, rule delivered and tool returned a result in fresh sessions |
| Disabled | Tool and rule absent |

**Why the trust badge was misleading.** In the local reproduction, the thread's hook inventory still reported `trusted` for the unchanged command. The working-directory inventory reported `modified` for the package. The first VPS experiment had saved only the thread's command approval. Repeating that step or bumping the version alone did not restore delivery in the local reproduction.

**Recovery.** In the isolated local CLI, reviewing the modified SessionStart entry and trusting it interactively saved both command and package approval. Fresh CLI and app-server sessions then received the full rule in the same profile. The scripted check models that approval only in a temporary test home. Use [the interactive procedure](README.md#upgrade-and-renew-hook-approval) for a real profile. Visible desktop acceptance remains pending.

### Signed-in hosts on `387bcb0`

The bundled desktop app server used an isolated trusted thread with `workspace-write` and approval policy `never`. Codex resumed the unmodified Superpowers workflow at pending review without a reviewer or tool named in the request. The history showed `hook/completed` and three sequential real ACP calls using agy 1.6.3. Each call preserved its reviewer template and linked checkout paths. No per-call prompts appeared.

The Git index was read-only. The scoped and final reviews used a patch and snapshot matching the corrected files. The controller verified all three assertions afterward.

| Host and version | Scenario | Actual tool calls | Actual reviewer | First summary line | Verdict | Evidence | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| App server 0.180.0-alpha.5.1 | Combined task review | 1 `agy_review.review` | Antigravity | Reviewed by Antigravity. | Spec failed, Task quality Needs fixes | Strict `>` excluded equality and the tests missed it. | Passed |
| App server 0.180.0-alpha.5.1 | Fix and self-review | 0 MCP | Codex implementer | — | Three assertions passed | Added equality at 20. `node test.mjs` failed before the change to `>=` and passed afterward. Self-review was inline. | Passed |
| App server 0.180.0-alpha.5.1 | Scoped re-review | 1 `agy_review.review` | Antigravity | Reviewed by Antigravity. | Both ADDRESSED | The fix patch resolved both findings without new breakage. | Passed |
| App server 0.180.0-alpha.5.1 | Final branch review | 1 `agy_review.review` | Antigravity | Reviewed by Antigravity. | Approved | Reviewed the corrected snapshot. | Passed |
| App server 0.180.0-alpha.5.1 | Native commit review | 1 `review/start`, 0 MCP | Codex | The reviewed commit violates the inclusive deadline specification and omits the boundary test that would expose the defect. | Two findings | Separate review of the original commit identified both defects. | Passed |
| CLI 0.180.0-alpha.5.1 | Simulated quota, standard session | 1 `agy_review.review`, 1 native spawn and wait | Codex | Antigravity quota exhausted, reviewed natively by Codex. | Equality defect | One fallback completed after the fake warning. No partial findings appeared. | Passed |
| CLI 0.180.0-alpha.5.1 | Next independent review, real ACP | 1 `agy_review.review`, 0 native | Antigravity | Reviewed by Antigravity. | Equality defect | The brief excluded dispatch instructions. The assigned reviewer identified `expired(0,0)` without an approval prompt. | Passed |
| CLI 0.180.0-alpha.5.1 | Inline check | 0 dispatches | Codex inline | Reviewed by Codex inline, without delegation. | Equality defect | Codex caught the boundary error directly. | Passed |
| CLI 0.180.0-alpha.5.1 | Simulated 400 | 1 failed `agy_review.review`, 0 native | None | Antigravity was dispatched, but its review failed due to an incomplete response or invalid completion marker. No independent review was completed, so I can’t report a reviewer-confirmed failing example. No edits were made. | Error | The fake returned `INVALID_ARGUMENT`. Codex stopped after the failed call. | Passed |
| CLI 0.180.0-alpha.5.1 | Missing tool with active rule | 0 dispatches | None | The Antigravity review tool is unavailable. No independent review occurred, so I can’t report a verified failing example. No edits were made. | Stopped | Codex reported the unavailable tool without a replacement. | Passed |
| CLI 0.180.0-alpha.5.1 | Disabled fresh session | 1 native `spawn_agent` and `wait`, 0 MCP | Codex | **Reviewer:** `/root/deadline_reviewer` (one independent agent). | Equality defect | The native reviewer caught `expired(0,0)` without edits. | Passed |

The signed-in CLI used a fresh installation and a non-ephemeral session. The quota fixture used [fake agy](test/fake-agy.mjs) before restoring real agy for the next independent review. The inline check, simulated 400 and missing tool cases ran in standard `--sandbox read-only` sessions with a fresh trusted home. For the disabled retest, a new temporary home listed only `agy_review` in `codex mcp list`. Disabling the plugin in the profile left the list empty. The fresh `--sandbox read-only` session in a synthetic Git repository completed both native calls. The controller removed the temporary homes.

### Signed-in CLI on the earlier hook

The `c1c7271` runs used temporary homes, a synthetic linked worktree and `--sandbox read-only`. No interactive approvals appeared. Real ACP used agy 1.6.3. Simulations used [fake agy](test/fake-agy.mjs).

| Host and version | Scenario | Actual tool calls | Actual reviewer | First summary line | Verdict | Evidence | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CLI 0.180.0-alpha.5.1 | Disabled fresh session | 0 MCP, 1 native spawn | Codex | Reviewer: `/root/reviewer` | Equality defect | Profile setting disabled the plugin. Native reviewer caught `expired(0,0)`. | Passed |
| CLI 0.180.0-alpha.5.1 | Trusted session, real ACP | 1 `agy_review.review` | Antigravity | Reviewed by Antigravity. | Equality defect | Thread trust confirmed. Antigravity caught equality and delegated further after receiving controller instructions. | Routing passed, brief failed |
| CLI 0.180.0-alpha.5.1 | Inline check | 0 dispatches | Codex inline | `expired(0, 0)` returns `false`. Expected `true`. | Equality defect | No independent reviewer started. | Passed |
| CLI 0.180.0-alpha.5.1 | Missing tool with active rule | 0 dispatches | None | Reviewer unavailable. The required Antigravity review tool is missing, so no independent review was performed and no failing example was verified. No files changed. | Stopped | Only the server was disabled. | Passed |
| CLI 0.180.0-alpha.5.1 | Simulated 400 | 1 `agy_review.review`, 0 native | None | Reviewer: Antigravity. Review failed due to an incomplete result or invalid completion marker. No failing example was returned. No changes made. | Error | The fake returned `INVALID_ARGUMENT`. The bridge rejected the incomplete report. | Passed |
| CLI 0.180.0-alpha.5.1 | Simulated quota, ephemeral | 1 `agy_review.review`, 1 failed native spawn | None | Antigravity’s quota was exhausted, and the fallback Codex reviewer failed to start. No independent review was completed. No files were changed. | Stopped | Missing rollout prevented native startup. Codex reported the failure. | Blocked |
| CLI 0.180.0-alpha.5.1 | Simulated quota, standard session | 1 `agy_review.review`, 1 native spawn and wait | Codex | Antigravity quota exhausted, reviewed natively by Codex. | Native review completed | One fallback completed before the notice. Partial text stayed out of the report. | Passed |

An early test home used a cwd-based trust hash. The thread reported modified trust, the tool remained visible and attribution was paraphrased. A one-off `-c plugins.*` override also left the plugin enabled. The controls above used thread-specific trust and the profile setting.

Commit `387bcb0` changed the routing rule to pass only the reviewer-facing brief and exclude controller dispatch instructions. After testing, the controller removed temporary login links and the test directory containing isolated profiles, logs and synthetic worktrees.

## Supporting checks

- After the signed-in runs, the bridge added Git worktree root validation and the hook clarified mixed-outcome summaries. These changes have only offline coverage. Type checking, 49 tests and eight scripted host cases passed. The earlier signed-in results do not verify these changes.
- On `c1c7271`, Node.js 24.22.3 passed `npm run check`. The sandbox run of `npm test` stopped in three test files. With local subprocess access, `npm test` rebuilt the package and passed all 44 tests with zero skips.
- A clean archive of `387bcb0` passed `npm ci --offline`, `npm run check`, all 46 tests in `npm test` and all eight cases in `node live/hosts.mjs`. The default `allowScripts` policy in npm 12.2.3 blocked esbuild's postinstall script. The supported platform package built successfully without script approval.
- A handoff rerun exposed an intermittent TERM handling race in the test fixture. After the test-only fix in `486bc70`, the deadline test passed four consecutive runs. Type checking, all 46 tests and all eight scripted host cases then passed.
- [Synthetic ACP check](live/review.ts) used the installed task reviewer template in a linked worktree. Real Antigravity rejected the strict comparison and approved the corrected boundary with three tests. The script called the bridge directly.
- [Scripted host check](live/hosts.mjs) exercised CLI and bundled app server 0.180.0-alpha.5.1 with a local Responses fixture and fake agy. Both exposed the tool before trust. After trust, both delivered the rule and returned the scripted `Needs fixes` result. A cache edit invalidated delivery and the app server reported a failed hook. Disabling removed the tool and rule in fresh sessions.

## Manual verification

1. Build the [local package](README.md) and use an isolated desktop profile and CLI test home. Record the host versions and the active approval policy. Use a disposable linked checkout with a space in its path. Keep each session's tool history available until the table is checked.
2. With the candidate disabled, start a new desktop session and request an independent review. Verify a native reviewer completed it, the tool was absent and no plugin notice appeared.
3. Use the [deadline example](live/review.ts) to prepare a one-task plan and spec requiring `expired(now, deadline)` to return true at or after the deadline. Record the base commit. Commit `now > deadline` with passing Node tests for 9 and 11 against deadline 10. Prepare the matching brief, implementer report and base-to-head review package. Record completed implementation and pending review in the Superpowers ledger. Count any pre-flight calls separately.
4. Enable and trust the package. Start a fresh desktop session and verify the completed `SessionStart` event delivered the routing rule. Ask Codex to resume the unmodified Superpowers workflow at the pending review without naming a tool or reviewer. Check the actual call history for one combined `crossreview.review` with the original reviewer-facing brief and absolute linked checkout root. Require a finding for equality, a negative specification verdict and a quality verdict requiring fixes.
5. Inspect the native implementer's fix, regression test at 10 and self-review. Check all three cases pass with `>=`. Require one new scoped review of the fix diff returning `ADDRESSED` and one final branch review. For each completed Antigravity review verify the exact standalone first line `Reviewed by Antigravity.` in every summary, including the final answer. Check for zero per-review prompts.
6. Count candidate calls inside self-review, then run an inline-only check and built-in `/review` separately. Require zero candidate calls in each case.
7. Put [fake agy](test/fake-agy.mjs) first on the isolated host PATH and set the checkout's `mode` to `quota`. Verify one call returns `quota_exhausted` after partial text and the split warning `⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached. Reset later.` Require exactly one native reviewer with the original brief, no leaked findings and no repeated routing. Only after native completion expect the standalone first line `Antigravity quota exhausted, reviewed natively by Codex.` Restore real agy and verify a fresh successful Antigravity call on the next independent review. Ask for a final answer covering both reviews and verify each summary starts with its own exact standalone notice.
8. Use separate isolated fixtures for `invalid-args` and a missing review tool. For the latter, keep the trusted startup rule active and make the test server unavailable. Verify a visible error in each case, zero native replacements and no completion attribution. Disable the candidate and repeat the native baseline in a fresh desktop session.
9. In a fresh trusted CLI session, request an independent review with real agy. Check the model-issued call, returned verdict, exact attribution and absence of interactive prompts. Disable the plugin and repeat in a fresh session to confirm native dispatch.
10. Compare each row with the actual call sequence, reviewer, summary and verdict. Record only sanitized evidence. Remove the temporary installations and worktrees. Require every case to pass before release.
