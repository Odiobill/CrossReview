<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="plugin/assets/crossreview-dark.svg">
    <img alt="" src="plugin/assets/crossreview.svg" width="92" height="92">
  </picture>
</p>

<h1 align="center">CrossReview</h1>
<p align="center"><strong>Independent perspectives. Shared knowledge.</strong></p>

CrossReview is a Linux plugin for Codex. Keep procedures, project decisions and preferences in a Git-backed Markdown vault, then recall them from a fresh session. The files are ordinary Markdown that you can edit in Obsidian or your favorite editor.

> **Developer preview · 0.1.2**
> CrossReview runs in personal mode for one developer on a trusted machine. It has no mode switch. Try a disposable project and synthetic notes. Local diagnostics and the optional vault work without Antigravity. Live independent reviews and read-only delegation are **blocked** until the account, billing, model and isolation checks can be verified. See [Provider status](#provider-status).

## Install in Codex

You need Linux, Python 3.11 or newer, Git, Bubblewrap (`bwrap`) and a Codex client with plugin marketplace support. No Python packages or changes to Superpowers are required.

```sh
codex plugin marketplace add Odiobill/CrossReview
codex plugin add crossreview@crossreview
```

Open a new Codex session in a disposable Git project with at least one commit and ask for `$crossreview doctor`. A missing provider or blocked provider checks are expected in this preview. To install from a checkout instead, replace `Odiobill/CrossReview` with the checkout’s absolute path. Install only one copy of CrossReview per profile.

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

Live Antigravity reviews and delegation are blocked in this preview. Installing the CLI, signing in again or refreshing quota cannot enable assignments. You can still run local diagnostics, use the optional vault and request an independent local review.

| Request | What happens |
| --- | --- |
| `$crossreview status` | Shows the repository, worktrees, grant, requested model and readiness. It checks for `agy` without starting it. |
| `$crossreview doctor` | Also checks local isolation. When possible, it starts an anonymous, sandboxed CLI offline for a bounded version check with no project prompt. |
| `$crossreview status with quota` or `$crossreview doctor with quota` | Asks for separate consent each time. Approval runs `agy usage --json` with the existing sign-in. This can contact Google and update local logs or cache. It sends no project prompt. |

Ordinary status and doctor make no Google request. They may show a cached quota reading from the same workspace for up to five minutes. Read `readiness.summary` alongside `reasons`. A working sandbox or a verified version establishes only that local check.

Doctor assumes the installed executables stay in place between validation and launch. Avoid updating or replacing the CLI or Bubblewrap while doctor runs.

| Code | Meaning |
| --- | --- |
| `provider_unavailable` | CrossReview could not find the CLI. Local features still work. |
| `account_identity_unsupported`, `effective_credits_unsupported` | This preview lacks supported checks for stable account identity and effective protection from paid credit overages. |
| `model_unverified`, `provider_sign_in_isolation_unverified` | The requested `model` has no verified `session_model`. CrossReview also cannot confirm that the provider sign-in is isolated. |
| `version_unverified` | This call did not establish the CLI version. Status always skips the check. Doctor removes this reason only on success. |

Doctor reports `version_check.state` as `verified`, `unavailable` for a missing CLI or sandbox, `unsupported` for an unrecognized installation, or `failed` when the check fails. For example, a timeout leaves the version unknown. Even a verified version leaves live assignments blocked.

### Request a second opinion

Ask “Review my working changes independently.” If `review` returns `fallback` with `route=native`, Codex may arrange **one independent local review** of those changes. The route itself completes no review. A repeat marked `pending` authorizes no extra review. Ask “Review these changes only through Antigravity” for an external-only review or “Delegate a read-only investigation to Antigravity” for `delegate`. Both are unavailable in this preview and have no local fallback.

## Privacy and removal

CrossReview assumes one developer on a trusted machine. The active Codex model can see notes retrieved from the vault. The vault is excluded from external assignments. Keep credentials, private code and sensitive notes out of preview fixtures. Do not post private logs, vault contents or credentials in GitHub issues.

Use `$crossreview vault disconnect` if connected. Use `$crossreview disable` in any previously enabled source repository to revoke its grants before removing the plugin.

```sh
codex plugin remove crossreview@crossreview
codex plugin marketplace remove crossreview
```

Removing the plugin leaves local state in `~/.local/state/crossreview/` and preserves the vault. Removal alone does not revoke grants.

## Develop and test

The [plugin directory](plugin/) contains the complete installable source. The [marketplace catalog](.agents/plugins/marketplace.json) points directly to it. Run the tests from the repository root with unprivileged user namespaces available for Bubblewrap.

```sh
PYTHONPATH=plugin python3 -B -m unittest discover -s tests -q
python3 -B tools/acceptance.py offline
python3 -B tools/acceptance.py digest
```

The acceptance suite uses synthetic repositories and a simulated provider. A passing run does not establish live provider or Desktop UI readiness. For a separate local marketplace build, run `python3 -B tools/build_plugin.py --marketplace-out dist/local` with a fresh destination. The generated developer marketplace uses the name `crossreview-local`.

## License

[MIT](LICENSE)
