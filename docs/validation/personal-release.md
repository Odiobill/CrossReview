# Personal release checklist

This checklist covers one developer using stock Codex and native Antigravity on a trusted Linux machine. It updates the client validation criteria in the [writable delegation design](../superpowers/specs/2026-12-23-writable-delegation-design.md#limits-and-acceptance). The signed-in CLI trial was deliberately skipped. This checklist authorizes no transfers, installation or publication.

## Evidence for this release line

| Capability | Evidence | Scope |
| --- | --- | --- |
| 0.1.10 release and upgrades | [Release verification](0.1.10-release.md) | Both marketplace upgrades, permission migration, duplicate handling and offline revocation on the final package. |
| 0.1.10 cross-chat implementation | [Desktop repeat](0.1.10-desktop-repeat.md) | Signed in on the earlier build at `bf60e6d`. Two handoffs, independent verification, plan completion and disable. Presentation of a separate write form remains unknown. |
| 0.1.9 reviews and upgrades | [Offline verification](0.1.9-offline.md) | Both marketplace upgrades verified at `9aca89e`. The earlier `60dd073` candidate passed simulated app-server checks and [signed-in Desktop trials](0.1.9-desktop-live.md) for correction and mixed reviews. |
| 0.1.8 package and upgrades | [Offline verification](0.1.8-offline.md) | Stock installer and installed launcher at `f6870a5` with synthetic fixtures. |
| Review and read-only investigation | [Review](2026-12-23-native-verdict-validation.md) and [investigation](2026-12-23-native-delegation.md) | Signed-in internal controller at `7f2993c` (0.1.5). |
| Stock Desktop implementation | [Shipping trial](2026-12-23-writable-desktop-live.md) | Signed in at `a4eedca` (0.1.7). Repository approval, one prompt, scoped edit, independent verification and revocation. |
| Stock interactive CLI implementation | [Synthetic client tests](2026-12-23-writable-stock-codex.md) | Simulated provider at `a4eedca`. Includes a one-time tool approval. |
| Interrupted edit | [Stock app-server recovery](2026-12-23-writable-stock-codex.md#cli-and-app-server) | Simulated process loss after a write. The partial file survived and status exposed an uncertain receipt. |
| Signed-in CLI, live interruption and live action approval | No live evidence | Excluded from the claims for this release. |

The 0.1.7 shipping package predates the receipt cancellation fix and updated skill. Keep the original revision on these results. Never relabel a historical trial as a run on a later build. Paid fallback is requested off. Billing and account identity remain unverified.

## Before publishing

1. From a clean checkout run the [offline verification commands](../../README.md#develop-and-test). Require the complete unit suite, simulated acceptance scenarios and independent review of the final changes. Investigate skips. Check review and read-only delegation, consent, vault behavior, cancellation, one-time fallback and preservation of partial edits.
2. Build the final marketplace in a fresh directory, verify the packaged files and version, and record the package digest. Rehearse upgrade and removal in a disposable profile. Check prior refusals, vault reservation and separate editing consent. Include the [0.1.1 restart instructions](../../README.md#upgrading-from-011) in the release notes.
3. Compare the final build with the evidence above. Record the revisions and scope of any reused observations and the results of fresh offline checks. Reassess coverage if the native launch, prompts, permissions or editing flow changes. Require separate authorization for any new live trial. Do not describe the final package as live-tested without matching evidence.

## Checking stock observations for one exact build

Use this additional audit when claiming stock coverage for a particular package. The command only reads an operator-supplied JSON array and builds a temporary copy. It never runs a client or performs a trial.

```sh
python3 -B tools/acceptance.py digest
python3 -B tools/acceptance.py check --evidence /path/to/observations.json
```

Each row records `client`, client `version`, `mode`, `scenario`, `build` from the digest command, `source` set to `stock`, `cleanup` set to true and the observed fields in the [scenario definitions](../../tests/fixtures/scenarios.json). Use one version per client. Record actual observations only. The older installation report uses a different checksum format.

- Both clients require the standalone and Superpowers cases, including routing, consent and vault checks.
- Desktop requires `live.implement` with authorization and one submission. The model and paid fallback fields describe the request. Other live Desktop scenarios are supplemental and checked when supplied. This replaces the former requirement to repeat the entire live matrix on both clients.
- CLI requires `simulated.implement` and `simulated.interruption` through the stock client or its app-server. The CLI itself is stock. Only the provider is simulated. The checker prints `SKIP cli.live` separately.
- For either edit, `reported` means the provider returned a coherent handoff. Record `verified` only after independently checking the actual files and running the relevant checks. Recovery requires preservation of the partial edit, an uncertain receipt and no fallback.

Missing, duplicate, inconsistent or unexpected observations block the audit. A passing audit establishes consistency of the supplied records. It cannot authenticate their origin. The historical Markdown reports alone do not constitute a complete same-build audit.
