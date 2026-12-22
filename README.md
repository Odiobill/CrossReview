<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="plugin/assets/crossreview-dark.svg">
    <img alt="" src="plugin/assets/crossreview.svg" width="92" height="92">
  </picture>
</p>

<h1 align="center">CrossReview</h1>
<p align="center"><strong>Independent perspectives. Shared knowledge.</strong></p>

CrossReview is a Linux plugin for Codex. Keep procedures, project decisions and preferences in a Git-backed Markdown vault, then recall them from a fresh session. The files are ordinary Markdown that you can edit in Obsidian or your favorite editor.

> **Developer preview · 0.1.1**
> Try this with a disposable project and synthetic notes. Local diagnostics and the optional vault work without Antigravity. Live independent reviews and read-only delegation are **blocked** until the account, billing, model and isolation checks can be verified. See [Provider status](#provider-status).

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

The plugin exposes four tools. `manage` handles local diagnostics and consent. `vault` handles knowledge. `review` and `delegate` are implemented and tested with synthetic fixtures, but production discovery currently cannot verify a stable Antigravity account identity, effective paid-credit protection, the selected runtime and model, or a sufficiently isolated sign-in. Installing the CLI alone will not enable assignments.

- `$crossreview status` and `$crossreview doctor` make no Google request. They may reuse a recent quota observation.
- Explicitly requesting **with quota** asks for separate consent. Approval runs the official `agy usage --json` command with the existing sign-in. It can contact Google and update local logs or cache. It sends no project prompt. Quota does not establish assignment readiness.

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
