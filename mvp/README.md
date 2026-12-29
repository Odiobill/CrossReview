# CrossReview for Codex

**Candidate 0.2.0** · [Acceptance status](acceptance.md)

Use this local Linux plugin when a workflow dispatches an independent reviewer. Codex keeps implementation, inline checks, self-review and built-in `/review`. CrossReview delegates only the reviews the workflow already requests. Antigravity is the current reviewer.

**Only install on a trusted machine and use with trusted repositories.** Codex automatically approves the `crossreview` server’s `review` tool. Each call starts a fresh `agy acp --dangerously-skip-permissions` with your local login and default model. Antigravity receives the brief and can inspect files, run commands and edit with your account’s privileges without prompting. A review-only request does not enforce read-only access. Consider what code and secrets the reviewer can access before enabling it.

## Install

Use Node.js 24, npm and Git. Sign in to Antigravity with `agy` before using the plugin. Ensure both Codex desktop and the CLI inherit a PATH containing `node`, `git` and `agy`. Check with `command -v node git agy` in the launch environment. Run from `mvp/` and keep the local marketplace directory in place. The repository root contains a legacy marketplace with the same name. Register only the `mvp/market` directory and keep the legacy plugin disabled.

For SSH use, start Codex from the signed-in account's SSH session. The plugin forwards the existing `SSH_CLIENT` value to the review server and agy. It contains the client address and port information. Local sessions can leave it unset. No SSH key or agent forwarding is required.

```sh
npm ci && npm run build
codex plugin marketplace add "$PWD/market"
codex plugin add crossreview@crossreview
```

1. Inspect the installed plugin and its synchronous SessionStart command `node "$PLUGIN_ROOT/hooks/route.mjs"` against [the routing hook](market/plugin/hooks/route.mjs). Review and explicitly trust it in Codex hook settings or the CLI’s `/hooks`.
2. Start a fresh session in a disposable repository. Check that SessionStart **completed** and supplied the routing text. A trust badge or visible tool alone can survive a package change even when execution fails.
3. Ask Codex to dispatch an independent review of a small change. Check the history for a model-issued `crossreview.review` call that returned a complete report without approval prompts. A direct RPC bypasses this approval check. Verify the absolute `cwd` is the actual checkout root, including for a linked worktree with a `.git` file. Do not substitute the main checkout or the plugin directory.
4. Repeat on each host. An untrusted hook cannot announce its own absence.

## Upgrade and renew hook approval

For an existing local marketplace, run these commands from `mvp/` when ready to switch versions.

```sh
npm ci && npm run build
codex plugin remove crossreview@crossreview
codex plugin add crossreview@crossreview
```

Changing even `.mcp.json` can invalidate package approval while the hook command stays the same. In the interactive CLI, use `/hooks` or choose **Review hooks** at startup. Open **SessionStart**, select **crossreview@crossreview**, inspect the updated package and press **t** to trust that entry if it needs review. Use the same Codex profile as the target host.

Start a new session and repeat the delivery and independent review checks above. If you see `plugin contents changed; hook approval required`, stop relying on automatic routing until those checks pass. Reinstalling alone or copying the old hook setting can leave the rule missing. The [acceptance record](acceptance.md) describes the tested recovery.

## Interpret results

A completed review, including a negative verdict, starts the summary with this line.

> Reviewed by Antigravity.

Only confirmed individual quota exhaustion allows one native review with the same brief, bypassing routing for that dispatch. On native success the summary starts with this line.

> Antigravity quota exhausted, reviewed natively by Codex.

The next independent review tries Antigravity again. If a final answer covers both outcomes, give each review a separate summary starting with its own exact, unformatted notice on a line by itself. Report other errors, missing tools, rejected calls or failed native review without claiming completion. The hook guides the model, so verify dispatch and attribution in history.

## Troubleshooting and local checks

- If routing disappears, check the last hook event for expired trust. Review the installed contents and renew trust before starting a new session.
- For launch or authentication errors, run `agy login --status` from the account that starts Codex. On SSH, check `test -n "$SSH_CLIENT"` in the launch shell and look for `SSH_CLIENT` under `env_vars` in `codex mcp get crossreview --json`. For failures opening a session, check whether an outer sandbox blocks loopback sockets needed by agy.
- The bridge waits up to 1,800 seconds. Codex allows 1,860 seconds for the call including cleanup. A positive integer `CROSSREVIEW_TIMEOUT_SEC` up to 1,800 can shorten the bridge deadline when supplied to the server.
- Run `npm run check && npm test` for offline tests. Run `node live/hosts.mjs` after building to exercise the CLI on PATH and the desktop app server at `/usr/lib/chatgpt/resources/codex`. On a CLI-only host, use `node live/hosts.mjs --use-path` to run both through the CLI on PATH. The checks need Git and loopback access. They use a temporary home, fake agy and a local Responses fixture to verify SSH forwarding, trust renewal, rule delivery, tool approval and disabling. They do not verify the visible desktop UI or a real model’s routing decisions.

## Remove

```sh
codex plugin remove crossreview@crossreview
codex plugin marketplace remove crossreview
```

To disable temporarily, switch the plugin off in Codex plugin settings and restart Codex. A one-off CLI config override may leave the plugin enabled. After disabling or removing, start a new session. Expect ordinary native routing without the tool or plugin notices.
