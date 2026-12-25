import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import { review } from "./review.ts";

const server = new McpServer({ name: "agy_review", version: "1.0.0" });
server.registerTool("review", {
  description: "Send an independent review brief to Antigravity in the specified absolute Git worktree.",
  inputSchema: z.strictObject({ prompt: z.string(), cwd: z.string() })
}, async (input, { signal }) => {
  const result = await review(input, signal);
  return {
    structuredContent: result,
    content: [{ type: "text", text: JSON.stringify(result) }],
    isError: result.status === "error"
  };
});

// Closing the transport aborts the SDK signal for every active request.
const shutdown = () => { void server.close(); };
process.stdin.once("end", shutdown);
process.stdin.once("error", shutdown);
process.stdout.once("error", shutdown);
process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
await server.connect(new StdioServerTransport());
