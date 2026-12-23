# Native Antigravity synthetic review

23 December 2026 · Linux · CrossReview 0.1.5 at `4e4e5c3` · Antigravity CLI 1.6.1

**One signed-in turn completed. Antigravity identified the intended regression, but CrossReview rejected the verdict.** The finding used a one-element array for a field that requires a string. The public plugin remains gated.

## What ran

A temporary controller used the staged plugin’s internal personal provider, Git snapshot, prompt screening, ACP transport and verdict validator. The controller used the existing CLI profile and the actual temporary checkout. It created no repository grant, started no MCP servers for the peer and approved no tool requests. The public enrollment path, Codex Desktop UI and live delegation were outside the trial.

The repository contained only a synthetic `shipping.py` and Git metadata with a synthetic identity. Free shipping starts at 5,000 cents. The working change replaced `>= 5000` with `> 5000`. A separate local check at 4,999, 5,000 and 5,001 cents confirmed that only the middle case changed.

The staged plugin matched its source. An offline fake CLI rehearsed the same 2,868-byte prompt. The controller checked the prompt digest before launch and permitted a single submission. No real project material, vault notes or chat history were included in that prompt. The native CLI retains its own access, history and authentication behavior.

| Observation | Result |
| --- | --- |
| ACP setup | Protocol 1, expected server identity and version, requested `gemini-4-neon-high`, default mode and high thinking level matched. |
| Previous failure | The client accepted both command and usage notifications before submission, and another usage update during the turn. |
| Live execution | One launch, one prompt write, `end_turn` after approximately 53 seconds including startup and shutdown. No retry or quota query. |
| Tools | Zero observed ACP tool calls and permission requests. The synthetic inputs were unchanged and the temporary checkout was removed. |
| Output | Unfenced JSON with the expected top-level fields, an `open` decision and one major finding about exactly 5,000 cents. The unchanged validator returned `invalid`. |
| Billing | CrossReview requested paid fallback off. The observed metadata did not confirm enforcement or cost. |

## Offline diagnosis

A read-only check of the matching local CLI conversation verified the synthetic commit and prompt marker and located one distinct matching verdict. Only sanitized findings are recorded here. Replaying that JSON through the [validator](../../plugin/crossreview/verdicts.py) reproduced the failure in the finding’s evidence reference.

| Evidence value | Result |
| --- | --- |
| `["shipping.py"]` as returned | Invalid |
| `"shipping.py"` with only the array wrapper removed in memory | Complete, open |
| An unknown path, a path with a line suffix, or an array of two paths | Invalid |

The in-memory diagnostic did not change the live result. The [rubric](../../plugin/crossreview/verdicts.py) describes the field as `evidence [exact project-relative path]`. Those brackets can suggest a JSON array. The diagnosis establishes the type mismatch. It cannot establish why the model chose that representation.

## Next check

Make the scalar type explicit in the rubric and show a small JSON example. Test both representations and invalid references offline. Keep the validator strict until any compatibility change is reviewed. A further live attempt needs separate authorization. Public activation requires a separate release decision.
