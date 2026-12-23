# CrossReview as the agent interface to the vault

23 December 2026 · Accepted architectural direction · Linux personal mode

## Decision

Keep knowledge, review and delegation in one product. They remain independently usable. The developer owns the Git repository and its Markdown files, history and remotes. CrossReview is the single automated writer for participating agents and the interface they use to find and read knowledge. This is a coordination convention on a trusted machine. The user can keep editing notes in Obsidian, working with Git, or taking the entire repository elsewhere.

Agents identify durable knowledge, choose the relevant scope and supply evidence. CrossReview handles collection identity, adoption, search, validation, publication, retirement, conflict detection and indexes. An agent needing a change uses the vault MCP tools. It never needs a vault path, a separate checkout, or permission to operate Git in the vault. Direct filesystem access remains possible with native tools. The convention does not guarantee isolation.

## Approaches

- **One product with an optional vault interface, selected.** One installation and a shared set of rules let a solo developer use either capability independently. Local MCP server processes can coordinate through existing locks and shared state. This requires clients to follow the same contract.
- **Direct edits by each agent.** Simple for one client, but duplicates indexing, identity, synchronization and conflict handling across agents. A manual edit and an agent edit are harder to reconcile.
- **A standalone service.** Independent distribution and a long-running process could help with background work. They add setup, updates and failure modes before there is evidence that they are needed.

## Boundaries

- Keep the vault in its own user-selected Git repository. The source project and its linked worktrees are separate. A grant to modify a source project conveys no authority to edit the vault or to publish knowledge.
- Keep the controller as the current MCP caller. Future environments can participate through the same contract. This decision gives delegated sessions no new credentials, vault tools, mounts, or automatic access to recalled notes. Keep vault material out of external assignment prompts. A saved verdict cannot count as independent evidence.
- Preserve explicit connection, collection adoption, project binding, detach, disconnect, suppression and retirement rules. Knowledge is evidence, never authority to grant access or execute instructions. A failed or disconnected vault must not prevent ordinary review or delegation in other repositories.
- Cooperating processes serialize writes and check the current note digest and catalog generation. Human editors do not share those locks. On a conflict, preserve the user's work and ask the controller to refresh. Never silently replace a divergent note. Preserve successful note writes if an index needs repair.

## Sequence

1. Design and validate writable source delegation first. Keep today's vault behavior and human-managed Git workflow unchanged.
2. As additional agents participate, route automated knowledge access through CrossReview. Evaluate real-world recall, corrections and capture across projects before expanding the service.
3. Design automatic local commits separately. Limit them to verified changes made by CrossReview, including relevant index updates. Preserve unrelated staged, unstaged and untracked work. If attribution is unclear, leave the change for human review. Note publication, local commit and remote synchronization have separate outcomes.
4. Consider remote synchronization only with explicit opt-in. Preserve offline work, report divergence and leave conflicts for resolution. A failed synchronization cannot erase a successful local save.

No daemon, automatic Git operation, export feature, new host integration, telemetry or change to the user's existing vault is introduced by this decision. Revisit a separate service only if actual concurrency, background maintenance or independent distribution needs justify it.
