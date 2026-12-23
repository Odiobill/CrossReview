# Signed-in delegation with native file reads

23 December 2026 · Linux · CrossReview 0.1.5 at `7f2993c` · Antigravity CLI 1.6.1

**CrossReview accepted the investigation as `complete` with decision `delivered`.** Antigravity cited both files, reproduced their two independent random labels and correctly diagnosed a shipping eligibility error. The initial prompt contained neither label, the threshold nor any file contents.

## What the investigation tested

A temporary Git repository had one commit, no remotes and two tracked files. Each file contained a different label with a fresh 16-digit hexadecimal suffix. The policy in `shipping_policy.json` set an inclusive minimum of 4,750 cents. In `checkout.py`, the function returned `subtotal_cents > 4750`.

The assignment named the files and asked Antigravity to read them using its native file viewer, report both labels, compare expected and actual eligibility at the minimum, and suggest the smallest correction. It requested a single structured reply and prohibited commands, edits, unrelated access, network tools and further delegation.

The staged plugin matched the branch source. A temporary controller used its committed snapshot, prompt screening, internal personal provider, ACP turn and delegation validator. The snapshot had no base revision or explicit context paths. The screened prompt included the synthetic commit ID, instructions and rubric, with empty files, prior contents, artifacts, commit metadata and diff. An offline rehearsal with a simulated CLI established the prompt digest before launch.

## Observations

| Check | Result |
| --- | --- |
| Prompt | 1,939 bytes, SHA-256 `a6593de510cf020d5d14c84fb2a0a2b6781af481cd574aa5c34f95edb9bbf3ed`, matching the offline rehearsal. |
| Session | ACP v1, expected server and version, `gemini-4-neon-high`, default mode and high thinking level matched. The synthetic checkout was the process and session working directory. |
| Execution | One launch, one prompt write, no retries, `end_turn` after 23.2 seconds including startup and shutdown. |
| Workspace | ACP reported two read calls and two completions. Tool metadata referenced both file names. No permission requests or grants occurred. |
| Reply | The original JSON passed validation with both exact relative paths and no reported limitations. Separate checks matched both labels, the threshold, expected eligibility, actual ineligibility and the change from `>` to `>=`. |
| Cleanup | The synthetic files remained unchanged and the temporary checkout was removed. |
| Usage | One usage update arrived before submission and two during the turn. Paid fallback was requested off. Effective billing and cost remain unverified. |

An independent offline check ran the synthetic function before and after the suggested change.

| Subtotal in cents | Policy | Original | Corrected |
| ---: | --- | --- | --- |
| 4,749 | Ineligible | Ineligible | Ineligible |
| 4,750 | Eligible | Ineligible | Eligible |
| 4,751 | Eligible | Eligible | Eligible |

## Limits

This single trial demonstrates retrieval beyond the initial prompt and a valid structured answer through the internal candidate. The native CLI retains its own permissions, history and authentication behavior. The observations cover ACP events and the synthetic inputs. They do not audit all native process activity.

Interactive permission handling, repository enrollment, the public MCP route and the Codex Desktop experience remain unverified in a live assignment. No plugin was installed or activated. Public enrollment and live assignments remain blocked pending a separate release decision. Further signed-in trials require fresh authorization.
