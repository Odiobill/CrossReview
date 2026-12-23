# Personal Antigravity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the approved repository-wide personal consent and signed-in assignment path offline while keeping all shipped live use gated.

**Architecture:** Reuse the service's injected provider seam for offline tests. Keep personal policy separate from the ability to launch a validated runtime. Reuse the screened read-only project, Bubblewrap, ACP, SQLite ledger and stock human form.

**Tech Stack:** Python unittest, SQLite, Git, Bubblewrap, MCP and ACP.

**Spec:** [Approved design](../specs/2026-12-23-personal-antigravity-design.md)

## Global Constraints

Linux, Python 3.11+ standard library, stock Codex MCP and one personal mode. Native Codex workers only, no further delegation. Local commits on codex/experiments. Synthetic offline fixtures only, no real provider, network, installed environment changes, user profile, desktop bus, vault or publication. Keep the public release gate closed. Preserve snapshot screening, revocation, deduplication, separate quota consent and vault exclusion.
Read the design before implementation. Prefix every test command with the offline sandbox from the controller. Record red and green results, run git diff --check and commit scoped files.

## Review Focus

- Legacy account grants with coincident text must never enable personal use.
- Approval must survive linked worktree restarts and account changes, never cross clones.
- Failed or changed runtime setup must never fall back to an unrestricted launch.
- Model, billing or server contradictions must fail before prompting when known, including malformed versions.
- Simulated success must never become an environment, repository or MCP switch for production.

---

### Task 1: Versioned personal consent and lifecycle

**Files:** plugin/crossreview/{provider,state,service,mcp,receipts}.py where needed, tests/{test_personal,test_state,test_mcp,test_service,fakes}.py.

**Interfaces:** Add personal_destination() -> Destination for the configured provider and model with account_key=None. Use a distinct versioned storage namespace such as provider key antigravity/personal-v1 plus an empty account in Store._key, preserving legacy rows. Add personal_status(reasons: tuple[str, ...] = ()) -> ProviderStatus with explicit personal policy and no claimed identity, billing protection or verified session. Use the existing service provider seam. Keep legacy test providers usable and account-specific. Real provider discovery stays blocked.

- [ ] Write test_personal_grant_scope and test_personal_revocation using the existing synthetic provider with personal status. Assert `self.assertIsNone(personal_destination().account_key)`, grant reuse across restart, linked worktrees and changed simulated sign-in, one form, no cross-clone or model reuse, prior legacy grants ignored even with colliding text, no loss of disable or prior refusals. An old decline prevents automatic re-prompting, explicit enable may supersede. Test cancellation, unavailable form, duplicate requests, disable during active work, late results and vault exclusion.
- [ ] Run `python3 -B -m unittest tests.test_personal tests.test_state tests.test_service tests.test_mcp -q`. Expect missing personal policy or wrong grant behavior.
- [ ] Implement the interfaces, validation and grant lookup. Never accept enabled overages, contradictory model data or missing prerequisites. Distinguish consent eligibility from session evidence. No account data in personal keys, form, receipts or output. Keep receipt recovery and current-grant checks working. Preserve cancellation including during manual enable. Do not introduce user-selectable alternatives.
- [ ] Add MCP form assertions for default off, account switching, linked worktrees, eligible unchanged files and filter misses, possible retention and charges, CLI profile, desktop bus, network, quota, provider, requested model and disable. Replace unsupported guarantees. No approval by tool arguments or a malformed response. Verify status accurately shows personal approval and unknown session state.
- [ ] Re-run the focused command, expect PASS. Commit the tests and implementation together.

### Task 2: Guarded personal runtime and session validation

**Files:** plugin/crossreview/{provider,isolation,acp,service}.py where needed, tests/{test_personal_runtime,test_isolation,test_acp,test_provider_preflight}.py, tests/fixtures/acp_peer.py and synthetic fixtures.

**Interfaces:** Consume personal_status(reasons) and personal_destination(). Implement a personal provider with the existing Service provider interface (inspect_provider, sandbox, run_turn). Keep runtime discovery internal and unavailable by default, using an explicit blocked result until a separate signed-in trial verifies the CLI installation, profile and bus arrangement. No reachable launch through unverified production code. Expose no override in settings, environment, CLI, tool schema or repository.

- [ ] Add test_personal_runtime_view and test_personal_runtime_refusal with synthetic paths, socket, executable and user home. Verify `self.assertFalse(settings()['useG1Credits'])`, a read-only screened project, isolated home, only the intended CLI profile and sign-in socket plus required system runtime files, no whole user runtime directory, checkout or vault. Reject unsafe paths, missing setup, repository overlap, aliases, changed executable, missing isolation and revoked approval. Test actual sandbox boundaries in an outer network-disabled namespace. Do not bind a real sign-in surface or guess an unverified profile location. Supply candidate paths as internal synthetic dependencies only, and document the missing real mapping.
- [ ] Add test_personal_session_contract. Assert no submission on missing, malformed or conflicting server/version, reported paid fallback on, model, mode or effort mismatch. Reject contradictory updates after submission. Keep exact model gemini-4-neon-high, default mode and high effort where exposed. Reuse doctor identity validation and require version 1.6.1 for the synthetic candidate. Do not claim real billing evidence from a missing field.
- [ ] Run `python3 -B -m unittest tests.test_personal_runtime tests.test_isolation tests.test_acp tests.test_provider_preflight tests.test_doctor tests.test_service -q`. Expect failure for absent runtime/validation.
- [ ] Reuse existing trusted executable, confinement, settings, termination and ACP paths. Only the scoped personal launch can use trusted profile, desktop sign-in and network. Keep all other confinement offline. Check local runtime eligibility without sign-in, verify the approved version anonymously before exposure and recheck in the actual session. Preserve callback ordering, disclosure from launch, one prompt, scoped reads, read-only view, cancellation and no retries. Never consume a saved grant as runtime proof.
- [ ] Re-run focused tests, expect PASS. Commit the tests and runtime together.

### Task 3: Integrate preview diagnostics and verify the full path

**Files:** plugin/crossreview/{provider,service,mcp}.py and isolation.py if necessary, plugin/.codex-plugin/plugin.json, plugin/skills/crossreview/SKILL.md, README.md, tests/{test_plugin,test_personal,test_doctor,test_mcp,test_service,test_provider}.py and tests/fixtures as applicable.

**Interfaces:** Wire the Task 2 provider as the default service dependency behind its closed release check. Use the same class and actual ACP protocol with synthetic runtime dependencies for success tests. Retain the existing MCP names and response fields.

- [ ] Add test_personal_end_to_end for synthetic grant through review and explicit delegation to one real synthetic ACP exchange each and validated evidence. Assert `self.assertEqual(outcome.state, 'complete')`, one prompt per assignment, no retry on duplicate, post-launch disclosure accuracy and no grant for vault or local-only use. Test the default packaged path without injection. No enrollment, signed-in launch or usable switch even with a stored grant or verified anonymous version.
- [ ] Run `python3 -B -m unittest tests.test_personal tests.test_doctor tests.test_mcp tests.test_plugin tests.test_service tests.test_provider -q`. Expect missing integration or old guidance.
- [ ] Wire production and update status, doctor, enable, fallback and shipped guidance. Present the signed-in runtime validation blocker clearly, separate trusted current sign-in and requested paid fallback off from any verified claims. Preserve passive status, anonymous doctor, separate quota, native fallback once and no local substitute for delegation/external-only. Update README and manifest to 0.1.3. Document unresolved trial inputs, staged release steps and trusted-machine limits.
- [ ] Repeat focused tests and `python3 -B tools/acceptance.py offline`. Expect PASS. Commit scoped integration, tests and docs.

## Closing checks

- [ ] Run `python3 -B -m unittest discover -s tests -q` and `python3 -B tools/acceptance.py offline` in the offline test sandbox. Expect all tests and twelve scenarios to pass.
- [ ] Stage the plugin with `python3 -B tools/build_plugin.py --marketplace-out dist/phaseb-<head>`. Verify stock Codex app-server in disposable network-disabled profiles with synthetic repositories and CLI, no model turns. Check grant refusal, diagnostics, delegation, ordinary and duplicate routes.
- [ ] Verify git diff --check, independent final review and a clean local branch. Leave the branch and installed environment in place.
