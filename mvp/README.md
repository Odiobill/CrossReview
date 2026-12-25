# Antigravity review for Codex

Use this local Linux plugin when a workflow dispatches an independent reviewer. Codex keeps implementation, inline checks, self-review and built-in `/review`. The plugin adds no review steps.

**Only install on a trusted machine and use with trusted repositories.** Codex automatically approves the `agy_review` server’s `review` tool. Each call starts a fresh `agy acp --dangerously-skip-permissions` with your local login and default model. Antigravity receives the brief and can inspect files, run commands and edit with your account’s privileges without prompting. A review-only request does not enforce read-only access. Consider what code and secrets the reviewer can access before enabling it.

## Install

Use Node.js 24, npm and Git. Sign in to Antigravity with `agy` before using the plugin. Ensure both Codex desktop and the CLI inherit a PATH containing `node`, `git` and `agy`. Check with `command -v node git agy` in the launch environment. Run from `mvp/` and keep the local marketplace directory in place.

```sh
npm ci && npm run build
codex plugin marketplace add "$PWD/market"
codex plugin add agy-review@crossreview-mvp
```

1. Inspect the installed plugin and its synchronous SessionStart command `node "$PLUGIN_ROOT/hooks/route.mjs"` against [the routing hook](market/plugin/hooks/route.mjs). Review and explicitly trust it in Codex hook settings or the CLI’s `/hooks`.
2. Start a fresh session in a disposable repository. Check that SessionStart **completed** and supplied the routing text. A trust badge or visible tool alone can survive a package change even when execution fails.
3. Ask Codex to dispatch an independent review of a small change. Check the history for a model-issued `agy_review.review` call that returned a complete report without approval prompts. A direct RPC bypasses this approval check. Verify the absolute `cwd` is the actual checkout root, including for a linked worktree with a `.git` file. Do not substitute the main checkout or the plugin directory.
4. Repeat on each host. After updating, rebuild, remove and reinstall the plugin, review and trust the new package explicitly, then repeat these fresh-session checks. An untrusted hook cannot announce its own absence.

## Interpret results

A completed review, including a negative verdict, starts the summary with this line.

> Reviewed by Antigravity.

Only confirmed individual quota exhaustion allows one native review with the same brief, bypassing routing for that dispatch. On native success the summary starts with this line.

> Antigravity quota exhausted, reviewed natively by Codex.

The next independent review tries Antigravity again. If a final answer covers both outcomes, give each review a separate summary starting with its own exact, unformatted notice on a line by itself. Report other errors, missing tools, rejected calls or failed native review without claiming completion. The hook guides the model, so verify dispatch and attribution in history.

## Troubleshooting and local checks

- If routing disappears, check the last hook event for expired trust. Review the installed contents and renew trust before starting a new session.
- For launch or authentication errors, check PATH and the local agy login from the same account that starts Codex. For failures opening a session, check whether an outer sandbox blocks loopback sockets needed by agy.
- The bridge waits up to 1,800 seconds. Codex allows 1,860 seconds for the call including cleanup. A positive integer `AGY_REVIEW_TIMEOUT_SEC` up to 1,800 can shorten the bridge deadline when supplied to the server.
- Run `npm run check && npm test` for offline tests. Run `node live/hosts.mjs` after building to exercise the CLI on PATH and the desktop app server at `/usr/lib/chatgpt/resources/codex`. It needs Git and loopback access. It uses a temporary home, fake agy and local Responses fixture to check trust, delivery, tool approval and disabling. This does not verify the visible desktop UI or a real model’s routing decisions.

## Remove

```sh
codex plugin remove agy-review@crossreview-mvp
codex plugin marketplace remove crossreview-mvp
```

To disable temporarily, switch the plugin off in Codex plugin settings and restart Codex. A one-off CLI config override may leave the plugin enabled. After disabling or removing, start a new session. Expect ordinary native routing without the tool or plugin notices.
