import { execute, type ReviewInput } from "./execute.ts";
import type { ReviewResult, TaskResult } from "./result.ts";

export type { ReviewInput } from "./execute.ts";

export function delegate(input: ReviewInput, signal?: AbortSignal): Promise<TaskResult> {
  return execute("delegate", input, signal);
}

export async function review(input: ReviewInput, signal?: AbortSignal): Promise<ReviewResult> {
  const result = await execute("review", input, signal);
  switch (result.status) {
    case "ok": return { status: "ok", reviewer: result.agent, review: result.output };
    case "quota_exhausted": return { status: "quota_exhausted", reviewer: result.agent, detail: result.detail };
    case "error": return result;
  }
}
