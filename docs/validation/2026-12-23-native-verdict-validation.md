# Accepted signed-in synthetic review

23 December 2026 · Linux · CrossReview 0.1.5 at `7f2993c` · Antigravity CLI 1.6.1

**CrossReview accepted one major finding on `shipping.py`.** The review completed with decision `open`. Antigravity identified the intended error at exactly 5,000 cents and cited the file using a JSON string. The staged validator accepted the original reply without repair.

## Reproduction

The same synthetic repository and working change as in the [previous trial](2026-12-23-native-synthetic-review.md) replaced `subtotal_cents >= 5000` with `subtotal_cents > 5000`. The requirement includes orders at 5,000 cents. A separate local check confirmed the boundary.

| Order in cents | Required free shipping | Changed function |
| ---: | --- | --- |
| 4,999 | No | No |
| 5,000 | Yes | No |
| 5,001 | Yes | Yes |

The staged plugin matched the branch source. An offline fake CLI returned `["shipping.py"]` for the evidence field. The validator normalized it to `"shipping.py"`. The signed-in run returned `"shipping.py"` directly, so it exercised the updated rubric and the scalar validation path. This single observation cannot establish how consistently the model will follow the format.

## Execution evidence

A temporary controller launched the internal personal provider in the synthetic Git checkout using the existing CLI profile and desktop sign-in. It used the staged plugin’s snapshot, prompt screening, native launch, ACP turn and verdict validation. The controller matched the prompt against the offline rehearsal before launch and limited submission to one prompt.

| Check | Observation |
| --- | --- |
| Prompt | 3,041 bytes, SHA-256 `2bb854fbc46d351a4b1c29b674167b1e3d6ce14a55e7e8cb2624e25e74cc4e5a`. Only synthetic material and the review instructions were supplied. |
| Session | ACP v1, expected server identity and version, requested `gemini-4-neon-high`, default mode and high thinking level matched. |
| Turn | One launch, one prompt write, no retries. A usage notification arrived before submission and another during the turn. The CLI returned `end_turn`. Elapsed time including startup and shutdown was 16.3 seconds. |
| Verdict | `complete` with decision `open`, one major finding, exact path in both output views and no reported limitations. |
| Tools and cleanup | No ACP tool calls, permission requests, grants or explicit quota checks. Synthetic inputs stayed unchanged. The temporary checkout was removed. |
| Billing | CrossReview requested paid fallback off. The observed metadata did not establish the effective billing policy or cost. |

Only sanitized observations are recorded here. The native CLI retains its own history and authentication behavior.

## Scope

This trial validates one ordinary review through the internal candidate. It did not test a live delegation, an interactive permission exchange, repository enrollment, the public MCP route or the Codex Desktop UI. No plugin was installed or activated. Public enrollment and live assignments remain blocked pending a separate release decision. Another signed-in trial requires fresh authorization.
