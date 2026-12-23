# Signed-in writable delegation through stock Codex Desktop

23 December 2026 · Linux · CrossReview 0.1.7 built from `a4eedca` · Antigravity CLI 1.6.1

**One signed-in implementation completed with one prompt and no retries.** Stock Codex Desktop called the installed CrossReview plugin in a fresh synthetic Git repository. The returned state was `complete`, route `external`, decision `reported`. Independent offline checks confirmed the result.

## Scope and preflight

The checkout had one commit on `main`, no remotes, a clean index and one tracked file. The function in `shipping.py` incorrectly allowed free shipping at exactly €50. A network-disabled baseline check found exactly one mismatch among the 10,001 integer subtotals from 0 to 10,000 cents.

The assigned paths were `shipping.py` and the absent `test_shipping.py`. The assignment required a strict threshold above 5,000 cents, a preserved function signature and standard-library tests at 4,999, 5,000 and 5,001 cents. The selected prompt contained only the brief, the file contents and absence marker, and the implementation rubric. The prompt was 2,204 bytes long. Its SHA-256 digest matched the locally screened package, `13a8d2d6cab19030fd46467fc89b5070203e1d5baaf1763725d4a652241be9e4`. This digest covers the prompt only. Native Antigravity had access to the full fixture through its usual permissions.

## Desktop observations

- Passive status recognized the selected checkout. Both permissions were initially missing. The repository consent form was accepted.
- Desktop issued one `delegate` call with `kind=implement`. The requested model was `gemini-4-neon-high`. The call took about 48 seconds including approval handling. The receipt showed a sent prompt and no reported limitations.
- The provider reported a passing `python3 -B -m unittest -v test_shipping` run. CrossReview observed exactly one modification and one addition. No unexpected paths were reported.
- An offline disable followed by passive status confirmed both repository permissions were disabled and the receipt remained complete. No quota check, additional assignment or external review was requested.

## Independent verification

The only change in the original file was `subtotal_cents >= 5000` becoming `subtotal_cents > 5000`. The new file contained three boundary tests. HEAD, branch, index and source mode stayed unchanged. The edit and new test file were left unstaged.

Both files were mounted read-only in a network-disabled namespace. All three added tests passed. A separate comparison against the strict threshold found zero mismatches from 0 through 10,000 cents inclusive. A further check at 100,000,000 cents passed.

| Subtotal in cents | Before | After | Expected |
| ---: | --- | --- | --- |
| 4,999 | False | False | False |
| 5,000 | True | False | False |
| 5,001 | True | True | True |

The result establishes one successful signed-in Desktop implementation. It does not measure cost, verify billing protection or demonstrate live interruption recovery. The [stock client synthetic checks](2026-12-23-writable-stock-codex.md) covered recovery with a simulated provider. The signed-in interactive CLI trial was later skipped by decision. See the [current release checklist](personal-release.md).
