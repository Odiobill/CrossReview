<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="plugin/assets/crossreview-dark.svg">
    <img alt="" src="plugin/assets/crossreview.svg" width="92" height="92">
  </picture>
</p>

<h1 align="center">CrossReview</h1>
<p align="center"><strong>Independent perspectives. Shared knowledge.</strong></p>

CrossReview is a Linux plugin for Codex. Keep procedures, project decisions and preferences in a Git-backed Markdown vault, then recall them from a fresh session. The files are ordinary Markdown that you can edit in Obsidian or your favorite editor.

> **Developer preview · 0.1.4**
> CrossReview runs in personal mode for one developer on a trusted machine. It has no mode switch. Try a disposable project and synthetic notes. Local diagnostics and the optional vault work without Antigravity. Enrollment, live Antigravity reviews and read-only delegation are **blocked**. A synthetic review still needs separate authorization. See [Provider status](#provider-status).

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

This preview has no switch for live assignments. Even an enabled grant leaves assignments blocked. Installing the CLI, signing in again or refreshing quota cannot enable them. You can still run local diagnostics, use the optional vault and request an independent local review.

| Request | What happens |
| --- | --- |
| `$crossreview enable` | Reports the blockers without opening an enrollment form. |
| `$crossreview disable` | Revokes grants across the repository and all linked worktrees, even while signed out. |
| `$crossreview status` | Shows the repository, worktrees, grant, requested model and readiness. It checks for `agy` without starting it. |
| `$crossreview doctor` | Also checks local isolation. When possible, it starts an anonymous, sandboxed CLI offline for a bounded version check with no project prompt. |
| `$crossreview status with quota` or `$crossreview doctor with quota` | Asks for separate consent each time. Approval runs `agy usage --json` with the existing sign-in. This can contact Google and update local logs or cache. It sends no project prompt. |

Ordinary status and doctor make no Google request. They may show a cached quota reading from the same workspace for up to five minutes. Read `readiness.summary` alongside `reasons`. A working sandbox or a verified version establishes only that local check.

Doctor assumes the installed executables stay in place between validation and launch. Avoid updating or replacing the CLI or Bubblewrap while doctor runs.

| Code | Meaning |
| --- | --- |
| `provider_unavailable` | CrossReview could not find the CLI. Local features still work. |
| `personal_runtime_unvalidated` | The empty signed-in session succeeded. A model turn still needs testing. |
| `provider_sign_in_isolation_unverified` | Desktop sign-in isolation during an assignment remains unverified. |
| `version_unverified` | This call did not establish the CLI version. Status always skips the check. Doctor removes this reason only on success. |

Doctor reports `version_check.state` as `verified`, `unavailable` for a missing CLI or sandbox, `unsupported` for an unrecognized installation, or `failed` when the check fails. For example, a timeout leaves the version unknown. Even a verified version leaves live assignments blocked.

### Personal approval and its limits

The assignment path has been tested offline with synthetic data. A release enabling it must ask for **fresh approval** through a Codex form, off by default. Approval would cover eligible independent reviews and explicitly requested read-only delegation to Google through Antigravity for this repository and its linked worktrees until disabled. Separate clones and model changes need separate consent. Old account-specific grants cannot authorize personal use.

Each assignment would use a fresh temporary CLI profile with read-only settings. The installed CLI profile stays outside the sandbox. If cleanup encounters a changed directory or unexpected mount, it stops and may leave private files under `/tmp/crossreview-*`. Check the directory and its mounts before removing any remnants. Antigravity would use the existing desktop sign-in, including after an account switch. CrossReview requests paid fallback off. Assignments consume quota and charges are possible. The requested model is `gemini-4-neon-high`. Status, doctor and quota readings leave the account, effective billing policy and session model unverified.

Treat every file visible to the CLI at launch as potentially shared with Google, even if the session fails before a prompt. The screened read-only view can include unchanged files. Filters can miss secrets and Google may retain data. Disabling cannot recall prior disclosures. Desktop bus and network access can expose more than one credential or Google endpoint. The CLI may refresh credentials and write history or cache. Removing the temporary profile cannot erase provider logs. The live checkout, vault and full home directory stay outside the view.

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

### Before enabling live assignments

The synthetic tests exercise ACP server version `1.6.1`, the default mode and the requested model. Run the suite inside a network-disabled namespace with only loopback to include the personal runtime tests. The tests skip those launches when the outer namespace or Bubblewrap is unavailable.

The [empty signed-in session trial](docs/validation/2026-12-23-empty-acp-session.md) succeeded on one Linux machine using a disposable CLI profile. It sent no model prompt. The gated runtime now uses that layout. The trial established session setup only.

The gated runtime supports up to **2,950 screened project files in total**, including unchanged context. Larger sets fail before the signed-in launch with `personal_project_too_large`. CrossReview never truncates the set. Linux must support sealed memfds and provide enough file descriptors for one per file plus launch overhead.

The tested layout requires a safe `/tmp` outside repositories, with the sticky bit if shared. Trusted, root-owned system files include a regular `/etc/resolv.conf` and an `/etc/ssl/cert.pem` symlink to a regular CA bundle under `/etc/ca-certificates`. Unsupported mounts, including a bind mount over the resolver, block launch.

1. With separate authorization, try one screened synthetic review. Check the actual server version, sign-in, session model, mode, thinking level when exposed, tool permissions and any evidence of paid fallback.
2. Review the evidence and make a separate release decision before considering real code. Require a fresh consent scope for the first live release.

## License

[MIT](LICENSE)
