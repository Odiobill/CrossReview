# Phase C · Empty Antigravity session

23 December 2026 · Linux · CrossReview 0.1.3 at `120da22` · Antigravity CLI 1.6.1

**One signed-in ACP session opened successfully with a disposable CLI profile.** The installed CLI's history and settings stayed outside the sandbox. This validates session setup on one machine. Enrollment and live assignments remain blocked.

## Evidence

| Check | Observation |
| --- | --- |
| Anonymous control | With no network, existing profile or desktop bus, the official CLI reported version 1.6.1 and refused session creation with authentication required. |
| Offline rehearsal | Eleven synthetic protocol cases and one Bubblewrap test passed. The mock executable checked an empty read-only project, a disposable writable profile, read-only settings, a dummy sign-in socket and the system files supplied for the trial. |
| Authorized attempt | One native CLI launch with desktop sign-in access. The controller sent only `initialize` and `session/new` for `/project`, with no client file or terminal capabilities and no MCP servers. |
| Reported configuration | ACP v1, Antigravity ACP Server 1.6.1, exact model `gemini-4-neon-high`, default mode and high thinking level. |
| Stop condition | The controller closed the process after validating the session response. Zero prompts, tool calls, quota checks, project files or retries. Temporary profile removal was confirmed. |

## Tested arrangement

The existing CLI profile contains history and a symlink and does not meet the private-directory requirement. The trial left that profile untouched. It retained the [Phase B isolation checks](../../plugin/crossreview/isolation.py) and [ACP response checks](../../plugin/crossreview/acp.py) and used a temporary controller outside the distribution. No assignment or enrollment path was enabled.

- The controller resolved the trusted native executable and used Bubblewrap with a clean environment, disposable home and empty, read-only project. It passed pinned descriptors for the CLI, a fresh mode-0700 profile and the desktop session bus socket.
- The trial mounted that fresh profile at `$HOME/.gemini/antigravity-cli` inside the sandbox. The synthetic Phase B layout uses `$HOME/profile`. Both the inline CLI settings and the read-only settings file requested strict permissions and paid fallback off. Default customizations, automatic updates and telemetry were disabled by launch options.
- The process had network access, the desktop sign-in socket, read-only resolver configuration, a system CA bundle at both tested certificate paths and a localhost-only hosts file. It had no mount of the real home, checkout, vault or host runtime directory. The trial did not measure which network or credential resources were necessary.

Only sanitized observations are retained. The official CLI or its services may maintain their own authentication state or logs. Desktop bus and network access remain broader than a single credential or endpoint.

## Release implications

Use a fresh profile for the next candidate. Preserve the private-directory, alias and mount checks. Incorporate the tested mapping into the gated runtime and verify it offline before a separately authorized screened synthetic review. Never fall back to mounting a real profile on failure.

The trial did not establish the account identity, effective paid-credit policy, actual serving model, model-turn behavior, permission handling during a turn, delegation or revocation. An accepted session cannot prove that a later request will be free of charges. The single signed-in authorization is exhausted. Any further Google access requires new approval.
