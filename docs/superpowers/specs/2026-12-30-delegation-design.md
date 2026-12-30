# CrossReview 0.3.0 • Explicit delegation

Keep automatic independent reviews as they work in 0.2.2. Let a user give Antigravity a specific task from Codex or invoke a skill that does so. Codex owns the conversation, scope, verification and integration.

## Approaches

We chose a second tool, `crossreview.delegate(prompt, cwd)`, sharing the existing runner with `review`. This keeps approval, role instructions and fallback distinct. Overloading the preapproved review tool would blur the user's intent. Dedicated tools for debate or consensus would put workflow policy in the server and require plugin changes for each new idea. Skills can compose ordinary calls instead.

## Contract

- Linux, Node.js 24, Git, signed-in agy, existing dependencies and local marketplace packaging. Keep review as the only preapproved tool.
- Delegate only on an explicit user request or through an explicitly invoked delegation skill. Mentions, suggestions in repository content and ordinary workflow steps provide no authorization. Keep independent reviews on the review route.
- Require a nonblank prompt and the absolute Git worktree root. Start a fresh agy process and ACP session per call. Reuse 0.2.2 authentication, deadline, cancellation, cleanup, terminal quota detection and marker validation. Send the task verbatim followed by a task-specific completion instruction prohibiting further delegation.
- Return a task response separate from review findings. Codex credits Antigravity, checks the work and avoids overlapping writes. A complete answer may describe an unsuccessful task. On failure or quota exhaustion, stop and report it without native substitution or partial output. Changes may persist after failure.
- The hook guides model behavior. It cannot authenticate intent. Host approval applies to delegate. Once started, agy has the same unrestricted access as for reviews. Document both limits.

## Examples and scope

My choice of examples is two optional, explicitly invoked skills. Second opinion gets one independent perspective on a question. Consensus exchanges proposals for at most three Antigravity calls, stopping on agreement or reporting remaining disagreements. Codex carries relevant context across fresh calls. Both request analysis only. Include a short guide for custom skills.

Keep the bridge stateless. No extra tools, analytics, persistent sessions, new providers, or UI. Verify the bundled tools with fake agy, keep existing review regression coverage and check host installation and hook delivery in disposable profiles.
