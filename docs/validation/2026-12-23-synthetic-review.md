# Phase C · First screened synthetic review attempt

23 December 2026 · Linux · CrossReview 0.1.4 at `6e63fca` · Antigravity CLI 1.6.1

**The signed-in session opened, but CrossReview stopped before sending a model prompt.** No review verdict was produced. This attempt exhausted the one-shot authorization. Enrollment and live assignments remain blocked.

## Scope and method

A temporary controller outside the distribution used the staged plugin's Git snapshot, screening, personal sandbox, ACP turn and verdict validation code. It exercised the internal provider candidate directly, with no repository grant, installed changes or activation of the public plugin. The controller counted protocol events and restricted prompt submission to the exact package rehearsed offline.

The temporary Git repository contained one synthetic Python function in `shipping.py`. The requirement was free shipping at 5,000 cents or more. The change replaced `>=` with `>`. The expected review would identify the regression at exactly 5,000 cents. The screened prompt was 2,528 bytes. Its package digest matched the offline rehearsal. No real project files, Git identity, vault data or chat history were supplied to the provider. Treat the synthetic file as potentially shared from launch even though no prompt was sent.

## Observations

| Check | Result |
| --- | --- |
| Offline rehearsal | A fake native peer returned a valid open verdict with the intended boundary finding. This was fixture output only. |
| Anonymous version check | The isolated, network-disabled initialization passed. |
| Signed-in candidate | One launch with the [disposable profile arrangement](2026-12-23-empty-acp-session.md), read-only synthetic project, desktop sign-in socket and network. |
| Session setup | ACP v1, expected server identity and version, requested model `gemini-4-neon-high`, default mode and high thinking level matched. |
| Before submission | The controller observed `available_commands_update` and `usage_update`. The client reported `acp_malformed` before marking submission. |
| Stop conditions | Zero prompt attempts, tool events, permission requests, explicit quota checks or retries. Temporary staging and the synthetic repository were removed. |

Only sanitized observations were retained. Raw frames, usage values, account and session identifiers are absent. The attempt gives no evidence about the effective billing policy, actual model serving, review quality or tool behavior during a model turn.

## Offline diagnosis

The [pre-prompt check](https://github.com/Odiobill/CrossReview/blob/6e63fca9b774d35a2e6e4e5f53da9a788b1a2d66/plugin/crossreview/acp.py#L368-L394) accepts only command announcements. The [ACP v1 schema](https://agentclientprotocol.com/protocol/v1/schema) defines `usage_update` as a session notification with token counts and optional cumulative cost. It is distinct from a request for account quota. The notification type alone is sufficient to explain the rejection. The precise live fields were not retained.

Five isolated pipe tests used synthetic messages and the staged transport. No provider process was involved.

| Synthetic sequence | Submission marked | Prompt writes | Transport result |
| --- | --- | --- | --- |
| Command announcement only | Yes | 1 | Complete |
| Usage notification only before submission | No | 0 | `acp_malformed` |
| Command announcement and usage before submission | No | 0 | `acp_malformed` |
| Usage after marking and before the first write | Yes | 0 | `acp_malformed` |
| Usage after prompt write | Yes | 1 | Complete |

## Next validation

Handle well-formed session usage notifications at both pre-prompt checks offline. Keep session, authorization, model, mode, billing and malformed-frame checks in place. Test mixed and contradictory notifications before seeking fresh approval for another single screened synthetic attempt. The working-directory policy is a separate design decision. This attempt did not test a shared checkout.
