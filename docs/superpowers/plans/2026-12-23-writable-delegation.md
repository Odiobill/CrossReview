# Writable Delegation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a developer explicitly delegate edits for one task or named plan and let Codex verify actual results in the selected checkout.

**Architecture:** Add an implementation kind to the existing delegation tool, a separately revocable permission and one writer per checkout. Keep the local baseline separate from the screened prompt. Freeze inputs until prompt delivery, then observe net changes through shutdown and reconcile them with the provider's report.

**Tech Stack:** Linux, Python 3.11+ standard library, Git plumbing, SQLite, flock, MCP, ACP, unittest and Bubblewrap.

**Spec:** [Approved writable delegation design](../specs/2026-12-23-writable-delegation-design.md)

## Global Constraints

- Work in the existing isolated `codex/experiments` checkout. Use fresh native Codex implementers and reviewers. No CrossReview calls or nested delegation.
- Offline synthetic fixtures only. No real CLI, profile, vault, desktop bus, installation, network, publishing or changes to other products. Leave the local candidate unreleased.
- Preserve personal mode, `personal-v3`, stock Codex compatibility, native worktree access, `agy 1.6.1`, `gemini-4-neon-high`, paid fallback requested off, existing timeouts, one-time human action permissions and independent quota consent.
- No automatic fallback, retries, rollback, staging or publication by delegated implementations. Preserve all unrelated and read-only routes, vault exclusion and existing limits.
- Paths below are relative to the repository. Prefix each Python test or build command with this network-disabled runner from the worktree root. The private home and temporary files disappear on exit.

```sh
bwrap --unshare-net --die-with-parent --new-session --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 --ro-bind /etc /etc --dev /dev --proc /proc --tmpfs /tmp --tmpfs /var/tmp --dir /tmp/home --ro-bind "$PWD" /project --chdir /project --clearenv --setenv HOME /tmp/home --setenv PATH /usr/bin:/bin --setenv LC_ALL C.UTF-8 --setenv PYTHONPATH plugin --setenv PYTHONDONTWRITEBYTECODE 1 --
```

- Repeat red, minimal change and green for each behavior group. Record the expected behavioral failure and passing results. Run `git diff --check` and commit only the task files. Keep the distribution module allowlist in `tools/build_plugin.py` current in every task introducing a module.

## Review Focus

- A changed file with its staged edit undone on disk must still pause before consent.
- A legacy full disable followed by new enrollment must never revive an old editing grant.
- A duplicate following an edit must resolve the original receipt before rechecking dirty files.
- A partial prompt write or failed shutdown must never certify a handoff.
- A mixed final branch containing delegated edits must use an independent native reviewer.

---

### Task 1: Editing consent and management

**Files:** Modify `plugin/crossreview/{state,service,mcp}.py`, `tests/test_mcp.py`. Create `tests/test_edit_consent.py`.

**Interfaces:** Consume Store, Challenge, Grant, personal_destination and Service.manage. Add `Store.edit_status(repo: str, dest: Destination) -> Grant`, `Store.disable_implementation(repo: str) -> None` and `Service._authorize_edit(host, repo, dest, assignment, ask, cancel, manual=False) -> Grant`. Extend Grant with a defaulted optional edit generation and Challenge with the requested scopes. An editing Grant must pass both Store.current and current_in_transaction only while both approvals remain valid.

- [ ] Add failing tests using PersonalTests-style temporary homes and scripted Decisions. In `test_combined_and_upgrade` assert `self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'enabled'))` and `self.assertEqual(len(ask.forms), 1)` after first combined approval. Verify upgrade, declines, unavailable/cancelled forms, duplicate challenges, manual recovery, stale replies, explicit main and missing roles, restricted hosts, clones, models, vault exclusion and linked worktrees.
- [ ] In `test_revoke_and_reenable` assert `self.assertTrue(store.current(read))` after edit-only disable and `self.assertFalse(store.current(old_edit))` after re-enrollment. Simulate 0.1.6 full disable by incrementing repository generation and deleting decisions and cancellations. Re-enable read and verify editing stays off. Check passive diagnostics and offline disable.
- [ ] Run `python3 -B -m unittest tests.test_edit_consent tests.test_personal tests.test_mcp tests.test_state -q`. Expect missing actions or grant state.
- [ ] Implement the interfaces in private transactional state. Scope editing to the personal destination and repository generation, with independent edit revocation. Keep old SQL insert shapes. Guard combined enrollment against concurrent read decisions, stale tokens and legacy restrictions. Suppress automatic prompts per design.
- [ ] Expose `enable_implementation`, `disable_implementation` and `implementation_grant` in manage and MCP. Test default-off editing and combined forms, including every disclosure in Repository controls, with no tool-level consent bypass. Keep quota flags exclusive to status and doctor.
- [ ] Repeat focused tests expecting OK. Commit with `git commit -m "Add separately revocable repository consent for implementation"` after staging the listed changes.

### Task 2: Implementation contract and observable worktree

**Files:** Modify `plugin/crossreview/{contracts,service,snapshot,screen}.py`, `tools/build_plugin.py`, `tests/cases.py`. Create `plugin/crossreview/changes.py`, `tests/test_changes.py`, `tests/test_implement_contract.py`.

**Interfaces:** Add defaulted Assignment fields `task_id: str | None`, `plan: str | None`, `write_paths: tuple[str, ...]`, `include_existing: tuple[str, ...]`. Add `validate_implementation(job: Assignment) -> None`, `changes.capture(repo: Repo, job: Assignment) -> Baseline`, `changes.stable(before: Baseline) -> bool` for identity, branch, HEAD and logical index, `changes.observe(before: Baseline) -> dict` and `screen.prepare_edit(before: Baseline, job: Assignment) -> Package`. Baseline has repo, job, fingerprint and selected preimages. Raise Blocked with a paths tuple on overlap. Provide `tests.cases.implementation(**overrides) -> Assignment` defaulting to file.txt.

- [ ] In `test_implementation_only` assert `self.assertEqual(implementation().write_paths, ('file.txt',))`. Test every required, incompatible and unused field from One assignment, including explicitly false external_only (omission means external only for implement), noncanonical names, overlap, glob, traversal, missing criteria, old kinds, child, workflow and local-only. In `test_not_dispatched_as_read` assert `self.assertEqual(provider.prompt_count, 0)` until Task 4 connects the edit path.
- [ ] Run `python3 -B -m unittest tests.test_implement_contract tests.test_contracts -q` expecting unsupported kind. Add strict parsing, shared service validation and an explicit unavailable result for editing until dispatch exists. Never route a write through read-only execution.
- [ ] Add `test_staged_reversal` using make_repo, stage changed file.txt and restore starting bytes without touching the index. Assert `self.assertEqual(error.exception.paths, ('file.txt',))`. Exercise included staged, unstaged, deleted and untracked paths, new directories, ignored additions, unsupported links, nested repositories, bounds and raw comparison without filters. In `test_local_only_baseline` assert `self.assertNotIn(b'UNRELATED_TOKEN', package.prompt)` for unrelated tracked and untracked changes. Also exclude task ID and plan.
- [ ] In `test_observe_net_changes` assert `self.assertEqual(result['unexpected_paths'], ['extra.txt'])`. Cover clean and dirty starts, addition, rename as delete plus add, executable changes, previously visible files becoming ignored, index refresh vs drift, branch changes at equal HEAD, replacement checkout and incomplete scans. Run `python3 -B -m unittest tests.test_changes tests.test_snapshot tests.test_screen -q` expecting missing capture.
- [ ] Implement bounded raw observation using snapshot helpers, HEAD, index and nonignored untracked inventory. Compare file states against their starting content including returns to HEAD. Never follow links or write Git state. Report `changed_paths`, `unexpected_paths`, per-path changes, assigned fingerprints, `limitations` and `complete`. Refuse overlap before consent. Reuse existing screening for selected files and absence markers only. Add a scoped implementation rubric in screen.prepare_edit with the exact report contract and restrictions from One native turn.
- [ ] Repeat both focused commands expecting OK. Stage listed files and commit with `git commit -m "Validate writable assignments and observe checkout changes separately from the prompt"`.

### Task 3: Single-writer receipts and recovery

**Files:** Modify `plugin/crossreview/{receipts,service}.py`. Create `tests/test_edit_receipts.py`.

**Interfaces:** Consume Tasks 1 and 2. Add `Ledger.writer(repo: Repo)` as a nonblocking context manager, `Ledger.lookup_edit(repo: Repo, job: Assignment) -> Claim | None` and `Ledger.claim_edit(grant: Grant, repo: Repo, job: Assignment, package: Package, fingerprint: str) -> Claim`. Use existing advance, finish, release and recent. Distinguish implementation receipts in manage recent output.

- [ ] In `test_stable_task_identity` assert `self.assertEqual(duplicate.id, first.id)` and `self.assertFalse(duplicate.owner)` after an edit, with missing or shared host IDs. Check changed inputs under the same ID conflict, reordered path sets match, and fresh tasks sharing paths proceed. Assert old native recovery never claims an edit. Verify persisted metadata excludes report, prompt and file bytes.
- [ ] In `test_process_contention_and_recovery` use two independent processes against a private Store. Assert `self.assertEqual(error.exception.code, 'writer_busy')` while a writer holds the same checkout and permit another registered checkout. Test dead owner, interrupted reservation, edit revocation, disable/re-enable, late completion and vault exclusion. Run `python3 -B -m unittest tests.test_edit_receipts tests.test_receipts tests.test_vault -q`. Expect missing ledger operations.
- [ ] Implement per-worktree flock in private state and atomic receipt claim with a namespaced repository/task digest and normalized request digest. Persist edit metadata alongside the existing receipt without breaking old positional inserts. Keep lookup independent of post-edit contents. Recover using both generations, preserve dead-owner uncertainty and expose receipt kind, state and possible changes. No fallback or automatic replay.
- [ ] Repeat focused command expecting OK. Stage listed files and commit with `git commit -m "Serialize writable assignments and recover implementation receipts"`.

### Task 4: Native turn and verified handoff

**Files:** Modify `plugin/crossreview/{service,acp,verdicts}.py`, `tests/{fakes,test_acp,test_implement_contract}.py`, `tests/fixtures/acp_peer.py` as needed. Create `plugin/crossreview/implementation.py`, `tests/test_implementation.py`, update `tools/build_plugin.py`.

**Interfaces:** Consume Tasks 1–3. Add `implementation.execute(service, host, job, ask, cancel, ask_permission) -> Outcome`, `acp.run_turn(..., on_sent: Callable[[], None] | None = None)` as an optional keyword and `verdicts.implementation_report(reply: Reply) -> dict` raising Blocked on invalid reports. Preserve the existing review and investigation paths.

- [ ] In `test_phase_transition` simulate pre-write drift, partial write and success. Assert `self.assertEqual(events.count('sent'), 1)` only on full send. Include a permitted action after an expected edit and index drift during the permission form. Run `python3 -B -m unittest tests.test_acp -q` expecting missing callback. Check frozen inputs at the actual transport write after pending updates. Invoke on_sent only after successful prompt send. Keep compatibility checks, deadlines and one-time action consent.
- [ ] Add `test_shipping_handoff` using a personal fake that edits a real synthetic file after delivery. Assert `self.assertEqual((out.state, out.route, out.decision), ('complete', 'external', 'reported'))` and `self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])`. Cover unchanged, no checks with explanation, failures, duplicate keys, partial, truncation, dishonest paths, unexpected extra edit, malformed or oversized report and true no-op. Replace the temporary refusal test with proof that read grants alone never dispatch.
- [ ] In `test_timeout_after_edit` assert `self.assertIsNone(out.decision)`, `self.assertNotEqual(out.route, 'native')`, `self.assertEqual(path.read_text(), 'partial')` and `self.assertEqual(provider.prompt_count, 1)` after duplicate lookup. Test overlap and denial before launch, stale input, competing calls, cancellation, revocation during execution, provider loss, startup failure, shutdown failure, lost scan and late replies. Run `python3 -B -m unittest tests.test_implementation tests.test_implement_contract tests.test_service tests.test_verdicts -q` expecting blocked delivery.
- [ ] Connect dispatch exclusively for validated personal implementation jobs. Resolve target, check vault and duplicate, acquire writer, capture and screen, enroll, revalidate, claim and launch. Use existing watchdog and check frozen inputs through send, then stable checkout invariants only. Always shut down before final observation. Finalize only under current authorization and release the lock last. Distinguish unsent, possible disclosure and possible partial changes.
- [ ] Validate the exact Handoff and recovery JSON contract, using bounded strict decoding. Compare observed and reported sets, status and checks. Return separate `report` and `observation` in details, explain incomplete coverage and preserve partial edits. Keep failures undecided, including shutdown, observation, revoked or failed receipt transitions. Never auto-replay.
- [ ] Repeat both commands expecting OK. Stage listed files and commit with `git commit -m "Run one writable Antigravity turn and reconcile the observed edits"`.

### Task 5: Packaged experience and controller routing

**Files:** Modify `plugin/{skills/crossreview/SKILL.md,crossreview/mcp.py,.codex-plugin/plugin.json}`, `README.md`, `tests/{test_packaged_native,test_plugin,test_mcp}.py`, `tests/fixtures/packaged_peer.py`. Include other existing version references only where required for consistency.

**Interfaces:** Exercise the production stdio tools through build and vault_client with the existing synthetic ELF shim. Keep tool names and stock protocol unchanged. Candidate version 0.1.7 is local and unreleased.

- [ ] Add `test_packaged_writable_shipping` with a default-off form, repository upgrade, synthetic edit, permission after edit and repeated call. Assert `self.assertEqual(result['decision'], 'reported')`, inspect actual file bytes independently and assert `self.assertEqual(events.count('submission'), 1)`. Exercise denial, edit-only disable retaining review, loss after write and status recovery. Ensure legacy routes and quota still work.
- [ ] Add `test_delegated_review_routing` asserting `self.assertIn('fresh native Codex reviewer', skill)` and matching guidance for mixed branch, task, fix, uncertain authorship and external-only conflicts. Assert unaffected workflows still use review. Check explicit task or named plan, preimages, independent verification and all management examples. Run `python3 -B -m unittest tests.test_packaged_native tests.test_plugin tests.test_mcp -q` expecting missing behavior or guidance.
- [ ] Update peer, discovery, skill and user documentation together. Give concrete examples, stop conditions, dirty-file resolution, manual recovery and release limitations. Preserve scope when splitting plans and record attribution in the workflow. No automatic knowledge sharing. Update local candidate metadata and README release notes, keeping live validation pending.
- [ ] Repeat focused tests expecting OK. Stage listed files and commit with `git commit -m "Document and verify writable delegation through the packaged plugin"`.

## Closing checks

- [ ] In the isolated runner run `python3 -B -m unittest discover -s tests -q`, `python3 -B tools/acceptance.py offline` and `python3 -B tools/build_plugin.py --marketplace-out /tmp/candidate`. Expect OK, all synthetic scenarios passing and a successful temporary build.
- [ ] Review the entire branch delta from bb6aba8 with a fresh native Codex reviewer. Resolve material findings and rerun affected checks. Verify `git diff --check bb6aba8..HEAD` and clean status. Leave this linked worktree and branch in place. Report the separate installation and live validation requirements.
