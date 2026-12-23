# Writable delegation in stock Codex with synthetic projects

23 December 2026 · Linux · CrossReview 0.1.7 at `a4eedca` · Codex CLI 0.179.0

A fresh Desktop chat discovered the editing tools and refused an assignment that overlapped existing work. The interactive CLI completed a writable assignment against a simulated Antigravity process. No signed-in Antigravity turn or quota refresh was used.

For the subsequent signed-in Desktop result, see the [shipping trial](2026-12-23-writable-desktop-live.md). The [current release checklist](personal-release.md) supersedes the pending items below.

## Installation

Built the local marketplace with `tools/build_plugin.py`. Rehearsed the stock installer with a disposable profile, backed up 0.1.6, then upgraded the existing local marketplace and CrossReview cache using `codex plugin add` with networking disabled. The Codex configuration checksum was unchanged. All 31 files matched across the build, local marketplace and installed cache. No changes were made to Superpowers or Antigravity.

The package digest was `98d0c73cb927db9b4423c7aa6f9467b1ddd60930756e3ce09aef2b5b73d9e558`. To reproduce, sort files by relative path. For each file concatenate the UTF-8 relative POSIX path, one NUL byte and the raw SHA-256 digest of its contents. Hash that concatenated byte stream with SHA-256.

## Desktop

A new chat in an existing synthetic Git project loaded the 0.1.7 skill, `delegate` with `kind=implement`, and `manage enable_implementation` without restarting Desktop. Passive status resolved the correct checkout, both repository permissions were disabled and quota remained unchecked.

One preflight assigned an already modified `checkout.py` without including its edits. CrossReview returned `unavailable`, route `none`, limitation `existing_edits` and the exact conflicting path. There was no decision, receipt, enrollment, launch or prompt. HEAD, index, working-tree status, permissions and file checksum matched the baseline. This tests refusal before consent. Desktop enrollment, action approval and a successful edit remain unverified. Older open chats can retain the previous tool schema.

## CLI and app-server

The test used a temporary home, an independent Git checkout and a copy of the installed plugin. An isolated network namespace provided loopback only. The system Antigravity executables were masked. A synthetic executable ran the [packaged ACP fixture](../../tests/fixtures/packaged_peer.py). A local scripted Responses endpoint supplied deterministic tool calls for the interactive turn. No external model or provider was used in the CLI checks. All test consent decisions were confined to disposable profiles.

| Check | Observation |
| --- | --- |
| Interactive terminal | Stock Codex offered individual MCP tool approvals. Both the combined repository permission and the later one-time test command permission defaulted to false. The fixture selected true for these two prompts. |
| Workspace resolution | A normal interactive turn supplied workspace metadata automatically. A direct app-server `mcpServer/tool/call` without that metadata failed closed with `ambiguous_workspace`. Explicit synthetic workspace metadata worked for direct protocol testing. |
| Existing work | Assigning the dirty file returned `existing_edits`. Assigning the shipping files left the unrelated edit intact. |
| Implementation | The peer changed `shipping.py`, added `test_shipping.py` and requested permission to run the test after editing. CrossReview returned `complete` and `reported` with both changes and no unexpected paths. The terminal run recorded one launch, one submission and one action approval. |
| Independent checks | Ran the added test independently and checked the strict threshold at 0, 49, 50, 51 and 100. Only values above 50 qualified. |
| Refusal and duplicate | The direct protocol test declined initial consent without launching, explicitly enabled implementation, then repeated the completed task ID. The repeat returned the original receipt without another submission. |
| Interruption | A second synthetic task wrote `shipping.txt` and exited before replying. CrossReview reported an incomplete result, preserved the file and exposed an uncertain receipt with possible changes after server restart. |
| Revocation | Editing-only disable retained review consent. Full disable revoked both. |
| Noninteractive CLI | `codex exec` discovered the implementation schema but rejected MCP calls requiring interactive approval. Use an interactive client for this flow. |

## Remaining release evidence at the time of this check

A scripted fixture verifies the protocol and the controller's observations. It cannot establish how a live model will choose tools, follow the assignment or account for usage. Keep the candidate unreleased pending separately authorized signed-in tests with synthetic repositories. Verify consent, actual edits, independent checks and recovery in the target clients. Keep the real vault and unrelated projects outside the trial.
