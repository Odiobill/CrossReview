import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import manifest from "../plugin/.codex-plugin/plugin.json" with { type: "json" };
import { delegate, review } from "./review.ts";
import type { ReviewResult, TaskResult } from "./result.ts";

const server = new McpServer({ name: manifest.name, version: manifest.version });
const inputSchema = z.strictObject({ prompt: z.string(), cwd: z.string() });

function response(result: ReviewResult | TaskResult) {
  return {
    structuredContent: result,
    content: [{ type: "text" as const, text: JSON.stringify(result) }],
    isError: result.status === "error"
  };
}

server.registerTool("review", {
  description: "Send an independent review brief to Antigravity in the specified absolute Git worktree.",
  inputSchema
}, async (input, { signal }) => response(await review(input, signal)));

server.registerTool("delegate", {
  description: "Run a task with Antigravity in an absolute Git worktree root only on explicit user request " +
    "or via a delegation skill the user explicitly invoked. Can run commands and edit files without prompting. " +
    "Use review for independent reviews.",
  inputSchema
}, async (input, { signal }) => response(await delegate(input, signal)));

// Closing the transport aborts the SDK signal for every active request.
const shutdown = () => { void server.close(); };
process.stdin.once("end", shutdown);
process.stdin.once("error", shutdown);
process.stdout.once("error", shutdown);
process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
await server.connect(new StdioServerTransport());
