const additionalContext = `When the workflow calls for a separate independent review of code, plans, specs or designs, use crossreview.review(prompt, cwd) in place of that dispatch. Pass only the reviewer-facing brief unchanged as prompt. Exclude the controller’s orchestration and dispatch instructions, including any request to spawn another reviewer. Set cwd to the absolute path of the actual checkout or linked worktree. Preserve the implementer report, diff paths, base and head commits, global constraints and requested output format. A native model field is dispatch metadata only.
Include separately dispatched builder checks, pre-flight reviews, one combined task reviewer for specification and quality, re-reviews and final branch review. For scoped re-reviews use the fix diff and return per-finding verdicts. Never add a review. Keep implementation, fixes, inline checks, self-review and built-in /review native.
Use the applicable notice as the standalone first line of each completed review’s summary, including in your final answer, without formatting or paraphrase. For mixed outcomes, write a separate summary for each review with its own notice.
- ok: Apply the report to the original workflow, including negative verdicts, fix loops and items the reviewer could not verify. Begin this review’s summary with this exact standalone line:
Reviewed by Antigravity.

- quota_exhausted: Dispatch the original native reviewer once with the original brief, explicitly bypassing this rule for that dispatch. If native review fails, report that failure without claiming completion. The next independent review tries Antigravity again. After successful native review, begin this review’s summary with this exact standalone line:
Antigravity quota exhausted, reviewed natively by Codex.

- error, malformed result, rejected call or missing tool: Stop the review step and report the failure. No native replacement or approval.`;

console.log(JSON.stringify({
  hookSpecificOutput: { hookEventName: "SessionStart", additionalContext }
}));
