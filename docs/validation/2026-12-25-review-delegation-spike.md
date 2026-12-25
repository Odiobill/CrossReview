# Codex to Antigravity review feasibility

25 December 2026 · Linux · Codex 0.180.0-alpha.5.1 · agy 1.6.3 · Superpowers 7.1.0

**Decision — proceed with a narrow MVP.** Use a trusted plugin startup hook, one MCP tool and a fresh ACP session for each review. Require evidence that a report finished before accepting it. An ACP turn can finish successfully while carrying an error.

The spike used a disposable local marketplace, isolated Codex homes and synthetic Git worktrees. It exercised the CLI and the desktop installation's bundled `codex app-server --stdio` binary. The visible desktop UI and a live Codex routing decision were outside these tests. No production plugin or global instructions were installed.

## 1. Quota reporting

**Verified with a simulated backend and the real ACP executable.** The desktop language-server log contained an actual HTTP 429 with `RESOURCE_EXHAUSTED`, “Individual quota reached” and a reset interval. The available CLI ACP logs contained no matching event. A loopback service supplied equivalent JSON for a generation request using `--cloud_code_endpoint` and synthetic model metadata. No real quota was deliberately exhausted.

| Input | Observed ACP response |
| --- | --- |
| Individual quota 429 | An `agent_message_chunk` beginning with `⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached.`, then `end_turn` |
| Invalid parameter 400 | A warning chunk starting with `⚠ INVALID_ARGUMENT (code 400)`, then `end_turn` |
| Missing model configuration | A warning about executor construction, then `end_turn` |
| Temporary capacity 429 | Internal retries. The 35-second probe watchdog terminated the process. An empty `end_turn` arrived during shutdown |

The warning chunk had the same text content type as review output. The bridge should classify the terminal warning before considering success. Match the specific quota signature at a warning boundary, discard any partial report and allow native fallback only once. Never infer quota from a bare 429 or words inside a review. Treat other warnings, cancellation, timeout, empty output and missing completion evidence as errors. A local timeout must take precedence over a late stop response.

For completion evidence, append a small per-call completion marker instruction to the reviewer brief and strip the marker before returning the report. Require a nonempty report and a normal stop as well. Test the marker with real reviewer templates before adopting it. A quota failure after partial output and a naturally exhausted ACP account remain unobserved.

The normal service returned the default model and completed [ACP /usage](https://antigravity.google/docs/cli/commands/usage/) after the mock tests.

## 2. Loading the routing instruction

**Verified delivery to both hosts.** A temporary plugin bundled a synchronous `SessionStart` command returning `hookSpecificOutput.additionalContext`. An isolated local Responses fixture inspected the first request from each host. Both included the trusted hook marker and a separate marker from the test home's `AGENTS.md`. Disabling the plugin in a fresh CLI run removed its marker and tools while preserving the global marker.

The hook started untrusted. Changing installed package contents produced a failed hook event saying that approval was required, even when the hook inventory still showed trusted. A fresh install with trust for the current package restored delivery. Check the completed hook event during setup. [Codex documents hook review and trust](https://learn.chatgpt.com/docs/hooks) in the desktop app and CLI.

Prefer the hook over editing [global instructions](https://learn.chatgpt.com/docs/agent-configuration/agents-md). A loaded rule guides the model. It cannot guarantee that every eligible dispatch follows it. While the hook is active, report a missing review tool as a setup error. Disabling the plugin removes the rule in a new session.

## 3. Bundled MCP timeouts and approval

**Verified in both hosts.** A local fixture issued the same harmless MCP timer call through real Codex turns. In the plugin's `.mcp.json`, `mcpServers.<name>.tool_timeout_sec = 2` interrupted a four-second tool in about 2.01 seconds in each host. A separate 120-second setting allowed it to finish in the app server.

Without per-tool approval the model-issued call was blocked in noninteractive mode, even though a direct app-server RPC worked. Setting `tools.clocktest.approval_mode` to `approve` for the synthetic timer allowed both calls. Antigravity permission settings cannot settle this separate Codex decision. Verify the review tool's own approval during setup.

With a bundled timeout of 1,860 seconds, both hosts returned the timer's success response after 62 seconds, past the [documented 60-second default](https://learn.chatgpt.com/docs/extend/mcp?surface=cli). Allow 1,800 seconds for the bridge and 1,860 for Codex to leave time for cleanup and a typed failure. The test did not run for the full 31 minutes.

## 4. Credentials and worktree access

**Verified through the bundled app server.** The outer shell sandbox allowed ACP initialization but denied the language server a loopback socket during `session/new`. The app-server test ran outside that outer sandbox with a workspace-write thread. Its MCP child started `agy acp` in a temporary linked checkout under `~/.codex/worktrees/`. It reused the local login and selected `gemini-4-neon-high`. [Google documents cached ACP sign-in](https://antigravity.google/docs/ide/extensions/acp/).

Both real reviews used empty client capabilities, no client-provided MCP servers and three ignored files under `.superpowers/sdd/example/`. The prompts omitted the IDs inside the brief and report. Antigravity returned both IDs in each case.

- Direct ACP caught `now > deadline` at line 1 and identified the missing equality case. Both verdicts failed.
- Through MCP, Antigravity approved the corrected `>=` comparison and the before, equal and after tests. The tests passed locally and Git status stayed clean.

The read-only examples required zero permission requests with default permissions. Unrestricted command execution was unnecessary and was not tested. Cleanup removed the temporary desktop worktree. No agy process remained.

## First live acceptance test

Run an unmodified Superpowers task in a fresh desktop session. Expect one combined task review with spec and quality verdicts, a re-review after the fix, and a separate final branch review. Confirm the implementer's self-review stays inline. Check tool history and attribution. Repeat a forced quota fallback once, verify a generic failure stops the workflow, then smoke-test the CLI. This is the remaining proof of automatic routing.
