> **CrossReview 0.2.0 candidate** · Follow the [candidate installation guide](mvp/README.md) and register `mvp/market`. The instructions below cover the legacy 0.1.x plugin. Both marketplaces use the name `crossreview`. Keep only one version enabled.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="plugin/assets/crossreview-dark.svg">
    <img alt="" src="plugin/assets/crossreview.svg" width="92" height="92">
  </picture>
</p>

<h1 align="center">CrossReview</h1>
<p align="center"><strong>Independent perspectives. Shared knowledge.</strong></p>

CrossReview is a Linux plugin for Codex. Ask Antigravity for an independent review, a read-only investigation or an implementation in your current checkout. Keep project procedures, decisions and preferences in an optional Git-backed Markdown vault you can edit in Obsidian.

> **[CrossReview v0.1.10](https://github.com/Odiobill/CrossReview/releases/tag/v0.1.10)** · [Release notes and upgrades](docs/releases/0.1.10.md)
>
> Designed for one developer on a trusted Linux machine. External access defaults off for each local repository. Editing needs separate permission. Antigravity uses your current sign-in and native worktree access. [Review the limits](#personal-approval-and-its-limits) before enabling it.

**New in 0.1.10.** Balanced lets Codex initiate focused read-only investigations after repository consent. Resumable plans let you authorize named implementation work and continue it in a later chat. [Approvals from 0.1.9 need a new decision](#moving-to-balanced).

## Install in Codex

You need Linux, Python 3.11 or newer, Git and a Codex client with plugin marketplace support. Doctor’s optional anonymous version check requires Bubblewrap (`bwrap`). No Python packages or changes to Superpowers are required.

For a fresh installation from GitHub, run both commands in a terminal.

```sh
codex plugin marketplace add Odiobill/CrossReview
codex plugin add crossreview@crossreview
```

To install from an existing checkout, replace the first command with `codex plugin marketplace add /absolute/path/to/CrossReview`. If CrossReview is already installed, [upgrade through the same marketplace](docs/releases/0.1.10.md#upgrade). Check the installed version with `codex plugin list --json`.

Open a new Codex session in a disposable Git project with at least one commit and ask for `$crossreview doctor`. For external assignments, install the native Linux Antigravity CLI (agy 1.6.1), use its normal desktop sign-in, and make its trusted executable available on PATH. CrossReview recognizes the packaged `/usr/bin/agy` shim with `/usr/lib/antigravity-cli/agy`, or a native executable at a supported path such as `~/.local/bin/agy` or `/usr/local/bin/agy`. Install only one copy of CrossReview per profile.

### Moving to Balanced

Close all older clients before upgrading. An existing 0.1.9 approval remains visible as `upgrade_required`. External assignments wait for one new decision covering controller-initiated read-only investigations. Ask “Initialize CrossReview for this project” or use `$crossreview enable`. Add “including implementation” to request editing too. An eligible user-requested external action can also offer the upgrade. Workflow gates alone and automatic investigations cannot. Accepting retains valid editing permission. Old plan labels carry no authority. Earlier clients cannot enforce these rules.

Declining a combined upgrade that requests new editing access suppresses further editing offers. The profile stays `upgrade_required`, so an eligible review can still offer Balanced separately. Declining Balanced alone stops automatic upgrade offers. Use `$crossreview enable` to reconsider Balanced or `$crossreview enable_implementation` to request editing.

### Upgrading from 0.1.1

Finish any active assignments and close **all** old Codex sessions, including CLI sessions. After updating, fully restart Codex Desktop and start new CLI sessions before assigning work. Even a status check in an old 0.1.1 session can mark a newer assignment as revoked. Any edits already made can remain on disk.

Check `$crossreview status` in the intended repository. Confirm both permissions before the next handoff. Older approvals never grant editing automatically. Use an interactive client for approval prompts. `codex exec` can reject calls that need them.

## Try project memory

Create a **separate**, empty Git repository for the demo vault. Pick a fresh path outside the source project.

```sh
git init ~/crossreview-demo-vault
```

In Codex, send each request separately. Review any tool approval before accepting it.

```text
$crossreview vault connect ~/crossreview-demo-vault
$crossreview vault remember For this project, run the synthetic smoke test before promoting the staging build.
```

Start a fresh session in the same project and ask the following question.

```text
$crossreview vault recall What comes before promoting the staging build?
```

Check the note and its Markdown index under `projects/` in the demo vault. CrossReview edits files in the working tree. You control commits, backups, remotes and synchronization.

| Request | What to expect |
| --- | --- |
| `$crossreview vault status` | Inspect the connection, project binding and collection decisions. |
| `$crossreview vault adopt` | Approve searching and maintaining compatible notes in an existing collection. |
| `$crossreview vault bind` | Associate an adopted project collection with the current source checkout. |
| `$crossreview vault forget` | Retire the selected note from active recall. Its text and Git history remain. New evidence can support relearning. |
| `$crossreview vault disconnect` | Stop vault access while preserving files. The vault repository stays excluded from external sharing. |

### What can change

A connected vault can hold personal, shared and project collections. A first save can create a collection. Approving an existing collection covers compatible notes already there and those added later. Codex may selectively recall or update useful information during ordinary work. Say “don’t use the vault” to skip it for a task.

Notes use a limited OKF 0.3 Markdown profile. Complex YAML can leave a note unclassified. Avoid simultaneous edits. External editors do not share CrossReview’s lock. A failed first save can leave a hidden `.crossreview-*` directory so that a replacement is never deleted during cleanup. Persistent identity and publication require Linux filesystem support for birth time via `statx` and no-replace renames via `renameat2`.

## Provider status

In stock Codex, ask for `$crossreview status` in your project. When eligible, ask for `$crossreview enable` or request an independent review. Read the human form, select the default-off enable option and submit it to grant consent. If Codex cannot show the form, it cannot create a new grant. Existing grants remain effective until revoked.

| Request | What happens |
| --- | --- |
| `$crossreview enable` | Requests consent for reviews and read-only delegation in this repository and its linked worktrees. |
| `$crossreview enable_implementation` | Requests editing consent. If review access is missing, one default-off form covers both permissions. |
| `$crossreview disable_implementation` | Revokes editing across the repository offline, invalidates plans, cancels pending editing forms and stops active writable turns. Reviews and read-only investigations stay enabled if previously approved. |
| `$crossreview disable` | Revokes grants across the repository and all linked worktrees, even while signed out. |
| `$crossreview status` | Shows the repository, worktrees, profile, both grants, active plans, paused reasons, last handoffs, disable options, recent receipts, requested model and readiness. It checks for `agy` without starting it. |
| `$crossreview doctor` | Reports `diagnostic_isolation` for the optional version check. When possible, it starts an anonymous, sandboxed CLI offline for a bounded version check with no project prompt. |
| `$crossreview status with quota` or `$crossreview doctor with quota` | Asks for separate consent each time. Approval runs `agy usage --json` with the existing sign-in. This can contact Google and update local logs or cache. It sends no project prompt. |

Ordinary status and doctor make no Google request. They may show a cached quota reading from the same workspace for up to five minutes. Read `readiness.summary` alongside `reasons`. A working sandbox or a verified version establishes only that local check.

Doctor assumes the installed executables stay in place between validation and launch. Avoid updating or replacing the CLI or Bubblewrap while doctor runs.

| Code | Meaning |
| --- | --- |
| `provider_unavailable` | CrossReview could not find the CLI. Local features still work. |
| `untrusted_installation` | Check the agy path, owner and write permissions. Use the supported native installation. |
| `unsupported_version` | Doctor found a different CLI version. Use agy 1.6.1. Each assignment checks the live ACP session before sending a prompt. |

Doctor reports `version_check.state` as `verified`, `unavailable` for a missing CLI or sandbox, `unsupported` for an unrecognized installation, or `failed` when the check fails. For example, a timeout leaves the version unknown. Consent and per-session checks still apply.

### Personal approval and its limits

Balanced is the only profile. A default-off human form covers independent reviews and relevant read-only investigations in this repository and its linked worktrees. Editing requires a separate decision. Status and doctor show `grant` and `implementation_grant` separately from readiness. Declining an editing upgrade preserves existing review access. Explicitly request enrollment to reconsider after declining or disabling. Separate clones and changes to destination or model require fresh consent.

In a new or compacted chat the main controller checks passive status when external work first becomes relevant. It resolves the exact checkout, reuses that result for the current decision and refreshes on changes or uncertainty. With active Balanced permission, Codex may announce the question and scope of one focused independent investigation when a concrete uncertainty materially affects the current task. It reports the contribution and remaining limits. No speculative requests, unsolicited drafts, polling or automatic retries. If optional help fails, Codex can continue safely on its own. Required assignments stay unresolved. A local-only request takes precedence immediately.

Codex can also stop a call before it reaches CrossReview. If a workflow moves from document reviews to private source changes, be clear about whether the authorization includes sharing source and diffs with Google through Antigravity. A Codex denial at this stage produces no CrossReview receipt. Reviewing code requires no editing grant.

Antigravity opens the selected worktree using the existing CLI profile, desktop sign-in, project instructions, hooks and permissions. It can read unchanged, untracked and ignored files, run commands, modify files and contact other services. Read-only describes the requested work. Treat data accessible to the CLI as potentially shared with Google from launch. Filters can miss secrets, Google may retain data and disabling cannot recall it. CrossReview excludes the vault repository from assignments. Native access still follows the CLI’s filesystem permissions.

Already permitted actions can run without a prompt. When Antigravity requests permission, CrossReview requires exactly one **Allow once** option and a fresh approval. Repository and plan consent cannot supply it. The form expires after 90 seconds or at the earlier assignment deadline.

CrossReview sends up to 16,384 formatted characters for an edit or a file diff and 4,096 for other actions. In a long edit, `identicalFields` shows where the diff repeats the exact file text already displayed in the input. If the details are insufficient or too large, CrossReview cancels the action without sending a shortened form.

If an action was blocked, check `metadata.permission_reasons`. A turn can still finish using other actions. The codes describe what CrossReview observed during the turn. They do not establish which action caused an interruption.

| What you see | What to check |
| --- | --- |
| `permission_details_too_large` or `permission_details_invalid` | No form was sent for that action. Inspect any partial work before considering a smaller handoff. |
| `permission_option_missing`, `permission_option_ambiguous` or `permission_options_invalid` | The provider did not offer a usable one-time choice. CrossReview never substitutes lasting approval. |
| `permission_noninteractive`, `permission_form_unavailable`, `permission_form_error` or `permission_invalid_response` | Check whether the client supports interactive forms and returned a valid answer. |
| `permission_declined`, `permission_cancelled` or `permission_timeout` | No approval was granted. A client can decline automatically, even if you saw no form. Check the client’s approval settings. |

After an incomplete implementation, [inspect the checkout and receipt](#check-each-handoff) before deciding how to continue. Never assume that cancelling a request undid earlier edits.

The CLI uses the current sign-in, including after an account switch. CrossReview requests model `gemini-4-neon-high` and paid fallback off (`useG1Credits: false`). This setting expresses the request only. Assignments consume quota and charges are possible. Status, doctor and quota readings do not verify the account, session model or billing policy.

### Request a second opinion

Ask “Review my working changes independently.” If `review` returns `fallback` with `route=native`, Codex may arrange **one independent local review** of those changes. The route itself completes no review. A repeat marked `pending` authorizes no extra review. Ask “Review these changes only through Antigravity” for an external-only review or “Delegate a read-only investigation to Antigravity” for `delegate`. These requests require an external result. Two user requests can match on worktree, assignment kind, target mode and selected paths (including named artifacts). If either lacks a stable client request ID, the later request can remain `pending` even after a change of purpose or revision. Report that state and avoid automatic retries.

For ordinary, task, fix and branch reviews that mix code with images or other binary changes, the prompt contains text changes and an inventory of changed binaries. Each path includes the size, SHA-256 digest and mode before and after the change, with missing versions marked `null`. Antigravity retains native checkout access. A positive text review returns `verify_binaries`. Codex must check relevant evidence at the reviewed revisions and record results before clearing the gate. A negative review stays `open`.

CrossReview identifies binaries by a NUL in the first 8,000 bytes. The serialized inventory is limited to 1 MiB. Binary-only changes, explicitly supplied binary files, unsupported text encodings and embedded Git binary patches can still prevent an external review. Use ordinary text diffs in review reports. Follow the returned route and never automatically resend a prompt.

Workflow calls require `run`, `gate` and `round` (start at zero). For rechecks, the reviewer receives a JSON template for the selected findings. If the response cannot be validated, `invalid_response` now includes a reason such as `invalid_json` or `contract_mismatch`. The plugin does not turn free-form prose into approval.

### Delegate edits to Antigravity

Ask “Have Antigravity implement free shipping above €50 in `src/shipping.py` and add tests in `tests/test_shipping.py` for totals below, at and above €50.” This selects one task. “Implement this” stays local. A request for a suggested patch is read-only.

### Authorize and resume a plan

Ask “Authorize Antigravity to implement the Checkout plan in this checkout through the shipping tests, excluding billing.” Codex confirms the named scope and stopping point in one default-off human form, including any missing permissions. A refusal preserves earlier decisions. Codex never retries the form automatically. Each provider permission request still needs its own **Allow once** decision.

| Later request | What happens |
| --- | --- |
| “How far did we get?” | A status inquiry reports progress without starting work. |
| “Continue the Checkout plan” | Codex checks approved terms and any named document against workflow records, receipts, outstanding changes and checks. It announces what will resume before the first handoff. Unclear progress or conflicting evidence pauses work. |
| “Finish locally” | No external work for this request. The stored authorization remains in place. |
| “Revoke delegation for Checkout” | Stops this plan offline across chats, including from another linked checkout if the target is gone. Inspect any surviving changes. |

The grant lasts until completion, revocation or invalidation. It never schedules work. A restart, plan file or technical approval alone cannot start implementation. The exact original checkout, branch or detached state and ancestry must match. In-scope splits and correction rounds need no further plan form. Changed deliverables, boundaries, targets or endpoints require explicit new authorization. Revoke the original before replacing it. Codex closes after verifying the endpoint and required gates or on explicit closure. An active writer blocks completion.

The main controller uses `manage` actions. Only explicit named delegation warrants `authorize_plan`, with a fresh `request_id` for each new request retained for duplicates. `plan_status` lists history, including closed plans. The issued `plan_id` selects detail and task history. Follow `next_cursor` for older entries. `complete_plan` and `revoke_plan` use the exact ID and preserve history. Reusing a name requires a new ID. Each plan handoff uses the ID as `plan` and a stable task key as `task_id`, distinct for splits and corrections. Recover the key from history and never change it to bypass a duplicate or unresolved attempt. Keep this metadata local and out of briefs and the vault.

### Check each handoff

Codex announces the task, checkout, files and checks. Edits appear directly in the selected checkout. Avoid other writers, reviews or Git operations during a handoff. CrossReview permits one cooperating writer per checkout. A supported unrelated README edit can stay. Staged, unstaged or untracked changes in assigned files pause work, even if an earlier plan task made them or a staged change was undone on disk. Inspect the listed paths. To proceed, explicitly say “Include my current edits to `src/shipping.py` in this task” or resolve those changes yourself first. Inclusion applies only to these edits in this handoff. Changed HEAD, index or working preimages, another task or lost context require fresh inclusion for remaining overlap.

Codex keeps the starting contents and modes locally and sends a screened brief with the assigned files and selected context. It keeps unrelated edits and vault notes out of the brief. There is no automatic knowledge transfer. Native CLI access still extends beyond the brief. The assignment permits scoped edits and local tests. It forbids staging, commits, publishing and dependency installation. If another file is needed, Antigravity should stop and identify it.

A `reported` result can include skipped checks. Codex compares the files, including new ones, with their starting state, checks that earlier changes survived and runs independent checks. It also verifies any claim that no change was needed. Codex records delegated authorship, task key, paths, revision range and surviving partial work in existing workflow records. Before cumulative or cross-session review it reconciles these with history across linked checkouts and closed plans. A missing path match alone cannot rule out delegated edits. Required reviews of possible delegated changes, including uncertain legacy edits, fixes and mixed final branches, go directly to a fresh native Codex reviewer. Preserve reviewer count, evidence, rounds and scope. If that conflicts with an external-only requirement or no independent native reviewer is available, the gate stays open.

**Recovery.** If the session stops after writing a file, changes may remain. Pause dependent work. Ask for `$crossreview status`, locate the recent `implement` receipt for that checkout and inspect the files. For the shipping example, compare both the calculation and test file with their starting contents. Check staged and unstaged diffs separately and read any untracked files. A duplicate returns the original receipt without replaying the report. Persistent receipts omit file contents, prompts, diffs, command output and report text. A lost session can lose the comparison. Resolve unexpected edits or uncertain ownership before deciding how to continue. CrossReview never rolls changes back, retries automatically or switches implementers.

**Checkout limits.** Writable turns scan and hash files across the checkout several times. Large checkouts can be slow. The scan limits changed and selected material to 10,000 paths and 64 MiB, including relevant earlier versions. Selected text is limited to 2 MiB per file and the screened prompt to 32 MiB. A symlink, hard-linked file, submodule, nested repository, sparse index entry or repository setting for `core.excludesFile` can block editing even outside the assignment. Writable turns also require Git’s `core.ignoreCase` to be false or unset so the scan can distinguish filenames that differ only by case. Ignored additions are unsupported. Changed ignore rules can prevent a complete comparison. The observations show net visible changes. They cannot establish authorship, detect temporary edits undone between scans or account for ignored outputs, outside files or external side effects.

## Privacy and removal

CrossReview assumes one developer on a trusted machine. The active Codex model can see notes retrieved from the vault. The vault is excluded from external assignments. Keep credentials, private code and sensitive notes out of test fixtures. Do not post private logs, vault contents or credentials in GitHub issues.

Use `$crossreview vault disconnect` if connected. Use `$crossreview disable` in any previously enabled source repository to revoke its grants before removing the plugin.

```sh
codex plugin remove crossreview@crossreview
codex plugin marketplace remove crossreview
```

For a staged developer installation, use `crossreview@crossreview-local` and `crossreview-local` in the two removal commands. Removing the plugin leaves local state in `~/.local/state/crossreview/` and preserves the vault. Removal alone does not revoke grants.

## Develop and test

The [plugin directory](plugin/) contains the complete installable source. The [marketplace catalog](.agents/plugins/marketplace.json) points directly to it. Run the tests from the repository root with a C compiler (`cc`) for the synthetic ELF test and unprivileged user namespaces available for Bubblewrap.

```sh
PYTHONPATH=plugin python3 -B -m unittest discover -s tests -q
python3 -B tools/acceptance.py offline
python3 -B tools/acceptance.py digest
```

The offline suite uses synthetic repositories and a simulated provider. Scripted packaged MCP clients exercise twelve handoffs across sessions, duplicate suppression, closure, refusal and recovery after partial work. This tests the protocol and local state. Human conversation behavior and live provider operation require separate validation. See the [personal release checklist](docs/validation/personal-release.md) for stock client evidence, limits and the separate evidence checker. For a separate local marketplace build, run `python3 -B tools/build_plugin.py --marketplace-out dist/local` with a fresh destination. The generated developer marketplace uses the name `crossreview-local`.

### Native validation

See the [0.1.10 release checks](docs/validation/0.1.10-release.md) for the package digest and validation scope. In a [signed-in Desktop trial](docs/validation/0.1.10-desktop-repeat.md) of an earlier 0.1.10 build on a synthetic repository, the second chat recovered the plan, delegated test-file creation and closed the plan after verification. Both repository grants were then disabled. [Offline checks of that build](docs/validation/0.1.10-permissions-offline.md) verified full-size approval messages through the app-server. Whether Desktop displayed a separate write form remains unknown.

[CrossReview v0.1.9](https://github.com/Odiobill/CrossReview/releases/tag/v0.1.9) passed [offline checks](docs/validation/0.1.9-offline.md). The earlier candidate passed [two signed-in Desktop reviews](docs/validation/0.1.9-desktop-live.md) on synthetic shipping changes before the final patch screening and Unicode checks. The correction review resolved the selected finding. The mixed review required Codex to verify a WebP image and a ZIP archive separately.

The [0.1.8 verification](docs/validation/0.1.8-offline.md) used offline fixtures. In 0.1.7, a [signed-in Desktop trial](docs/validation/2026-12-23-writable-desktop-live.md) completed a writable shipping task with one prompt and no retries. Independent offline tests confirmed the fix. The [stock Codex synthetic checks](docs/validation/2026-12-23-writable-stock-codex.md) covered interactive CLI editing and interruption recovery with a simulated provider. The signed-in CLI trial was deliberately skipped. Recovery after a live interruption remains unverified. These observations apply to the build identified in each report.

Run the native launch tests inside a network-disabled namespace. The offline suite uses synthetic ACP peers to check server version `1.6.1`, default mode, the requested model, usage updates and one-time permissions. CrossReview uses the selected checkout as both process and session working directory. Working-change selection compares Git index metadata and hashes raw candidate files when needed. Unrecognized index layouts or unmerged entries stop with `unsupported_index`. Submodule checks compare the recorded commit and checked-out HEAD. A changed gitlink or HEAD is unsupported, and edits inside a submodule at the same HEAD are outside the parent review. Untracked prompt inputs require explicit selection. Screening applies to selected material and cannot restrict what the CLI accesses.

The [empty signed-in session](docs/validation/2026-12-23-empty-acp-session.md) used a disposable profile. The [subsequent synthetic review attempt](docs/validation/2026-12-23-synthetic-review.md) stopped after a usage notification, before sending a prompt. It produced no verdict and exhausted its authorization. The [native synthetic review](docs/validation/2026-12-23-native-synthetic-review.md) then completed one turn and found the intended shipping regression. At the time, CrossReview rejected the finding’s one-element evidence array. The updated rubric asks for a path string, and offline validation now accepts either that string or a one-element array containing the same exact path. A [signed-in repeat](docs/validation/2026-12-23-native-verdict-validation.md) returned the exact string and CrossReview accepted one major finding.

In a [signed-in delegation](docs/validation/2026-12-23-native-delegation.md), Antigravity read two synthetic files and returned both random labels omitted from the prompt. CrossReview accepted the diagnosis and both source paths. Neither read triggered a permission request in that trial. Further live trials require fresh authorization. The operator preflight checks an anonymous ACP handshake only. The earlier review and investigation used an internal controller. They do not establish stock client coverage for those flows.

## License

[MIT](LICENSE)
