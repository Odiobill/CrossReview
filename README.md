<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/crossreview-dark.svg">
    <img alt="" src="docs/assets/crossreview.svg" width="92" height="92">
  </picture>
</p>

<h1 align="center">CrossReview</h1>
<p align="center"><strong>Codex implements. Antigravity reviews. Codex fixes.</strong></p>

CrossReview is a Linux plugin for Codex Desktop and CLI. When a workflow asks for a separate reviewer of code, a plan, a spec or a design, Codex sends the review brief to Antigravity in the same Git checkout. Codex keeps implementation, fixes, inline checks, self-review and built-in `/review`.

[Website](https://odiobill.github.io/CrossReview/) · **[Version 0.2.2](docs/releases/0.2.2.md)** · [Headless services](#headless-services) · [Upgrade](#upgrade) · [Desktop acceptance](docs/validation/0.2.0.md)

> [!WARNING]
> **Use only with trusted repositories and a trusted account.** Codex automatically approves `crossreview.review`. Each call starts `agy acp --dangerously-skip-permissions` with your login and default model. Antigravity receives the brief and can read files, run commands and edit with your privileges without asking. A request to review only cannot enforce read-only access. The old per-repository permission gates are gone.

## Install

You need Git, Node.js 24, Codex with plugin and hook support, and a signed-in Antigravity CLI (`agy`). Make sure the environment that launches Codex can find all three executables. The GitHub marketplace includes the built server.

```sh
command -v node git agy
agy login --status
codex plugin marketplace add Odiobill/CrossReview
codex plugin add crossreview@crossreview
```

For a local installation, replace the marketplace command with `codex plugin marketplace add /absolute/path/to/CrossReview`. Keep that checkout in place. Use one marketplace source per profile.

### Trust the hook and try a review

1. Restart Desktop or open a fresh CLI session. In hook settings or `/hooks`, select **SessionStart → crossreview@crossreview**. Inspect the [routing hook](plugin/hooks/route.mjs) and the [tool configuration](plugin/.mcp.json). Trust `node "$PLUGIN_ROOT/hooks/route.mjs"` if you accept the permissions above.
2. Start a new thread in a disposable Git checkout with a small pending diff. Verify that SessionStart completed and supplied the routing instructions.
3. Try this prompt.

   > Ask a separate reviewer to check the uncommitted changes for boundary errors and missing tests. Report the findings without making edits.

Look for a `crossreview.review` call in the thread history. Its `cwd` should be the absolute root of that checkout, including when you use a linked worktree. The hook guides the model. A visible tool or a trust badge alone cannot confirm routing.

### Headless services

If SSH reviews work but a service cannot access the desktop keyring, run the service as the same Linux user with the same home directory as the signed-in SSH session. Check the existing file login first.

```sh
AGY_CLI_FORCE_FILE_TOKEN_STORAGE=true agy login --status
```

If the check succeeds, add this line to the environment file of the service that starts Codex.

```ini
CROSSREVIEW_AGY_FILE_AUTH=1
```

Wait for active turns to finish before restarting the service. Start a fresh thread and [verify routing](#trust-the-hook-and-try-a-review). Check that `codex mcp get crossreview --json` lists `CROSSREVIEW_AGY_FILE_AUTH` in `env_vars`.

Only the exact value `1` makes CrossReview set `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=true` for the `agy` process it launches. Leave it unset for normal desktop and SSH use. The setting selects agy's file storage, so keep its login files private. CrossReview never reads or copies the credentials. This switch was tested with agy 1.6.4. Recheck it when upgrading agy.

## What happens during a review

CrossReview follows the review steps your workflow already requests. For example, with Superpowers, a combined task review can find a defect, Codex can fix it, and a second review can check the fix. Each call starts a fresh Antigravity session.

| Outcome | What Codex does |
| --- | --- |
| Complete report, including changes requested | Applies the findings and starts that review’s summary with “Reviewed by Antigravity.” |
| Confirmed individual quota exhaustion | Retries once with a native reviewer and the same brief. On success the summary starts with “Antigravity quota exhausted, reviewed natively by Codex.” The next independent review tries Antigravity again. |
| Other failure, missing tool, partial report or failed fallback | Stops the review step and reports the failure. No approval is implied. |

## Upgrade

**From 0.1.x**, finish outstanding work and close old sessions first. Version 0.2.0 replaces the Python plugin, `$crossreview` commands, project memory, diagnostics and delegated implementation. It leaves existing vaults and state on disk and does not import their settings. Disable any separate `crossreview@crossreview-local` installation. Read the new permissions above before proceeding. The [0.1.10 guide](https://github.com/Odiobill/CrossReview/blob/v0.1.10/README.md) remains available.

For a GitHub marketplace tracking the default branch, run the following commands. For a local marketplace, update the registered checkout and skip the first command.

```sh
codex plugin marketplace upgrade crossreview
codex plugin add crossreview@crossreview
codex plugin list --marketplace crossreview --json
```

If you registered the development folder `mvp/market`, run `codex plugin marketplace remove crossreview` and register the repository root before installing. To replace a build with the same version, run `codex plugin remove crossreview@crossreview` before adding the plugin again.

Confirm version `0.2.2`, restart Desktop or open a new CLI session, then [check the hook and review](#trust-the-hook-and-try-a-review). A package change can require fresh approval even when the hook command stays the same.

## Troubleshooting

- **No review call** — Check the SessionStart event. If Codex reports `plugin contents changed; hook approval required`, inspect the package, renew approval and start a fresh thread.
- **Launch or sign-in failure** — Check `agy login --status` under the account running Codex. An outer sandbox can block the loopback sockets agy needs.
- **SSH** — Start Codex in the signed-in account’s SSH session. CrossReview forwards an existing `SSH_CLIENT` value, including client address and port information. Check `env_vars` with `codex mcp get crossreview --json`. No SSH agent forwarding is required.
- **Timeout** — The server allows 1,800 seconds per call. Codex allows 1,860 seconds including cleanup. To shorten the server deadline, supply `CROSSREVIEW_TIMEOUT_SEC` to the server as an integer from 1 to 1,800.

## Remove

```sh
codex plugin remove crossreview@crossreview
codex plugin marketplace remove crossreview
```

To disable temporarily, switch the plugin off in Codex settings. Restart Desktop or start a fresh CLI session to resume native review routing.

## Development

From the repository root, use Node.js 24 and npm.

```sh
npm ci
npm run check
npm test
node live/hosts.mjs
```

`npm test` rebuilds [the bundled server](plugin/server.mjs) and [license notices](plugin/LICENSES.txt) before running the offline suite. Commit both generated files with source changes so marketplace users can install directly. The host checks use a temporary home, fake agy and a loopback model. They exercise the CLI and the desktop app server at `/usr/lib/chatgpt/resources/codex`. On a CLI-only host, use `node live/hosts.mjs --use-path`.

[Design](docs/design.md) · [Feasibility results](docs/validation/2026-12-25-review-delegation-spike.md) · [Acceptance record](docs/validation/0.2.0.md) · [MIT license](LICENSE)
