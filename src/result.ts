export type Operation = "review" | "delegate";

export type TaskResult =
  | { status: "ok", agent: "antigravity", output: string }
  | { status: "quota_exhausted", agent: "antigravity", detail: string }
  | { status: "error", detail: string };

export type ReviewResult =
  | { status: "ok", reviewer: "antigravity", review: string }
  | { status: "quota_exhausted", reviewer: "antigravity", detail: string }
  | { status: "error", detail: string };

const quotaWarning = "⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached.";

export function withMarker(prompt: string, marker: string, kind: Operation): string {
  const instruction = kind === "review"
    ? "You are the assigned reviewer. Perform the review yourself. Do not delegate or spawn another reviewer. " +
      "After the complete report, including a negative verdict, "
    : "Perform the task yourself. Do not delegate or spawn another agent. " +
      "After your complete response, including any limitations or failures, ";
  return prompt + "\n\nTransport instruction: " + instruction +
    "print the following marker exactly once on its own final line.\n" + marker;
}

function insideFence(report: string): boolean {
  let fence = "";
  for (const line of report.split(/\r?\n/)) {
    const match = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
    if (!match) continue;

    const [, delimiter, rest] = match;
    if (!fence) {
      if (delimiter[0] !== "`" || !rest.includes("`")) fence = delimiter;
    } else if (delimiter.startsWith(fence) && /^[ \t]*$/.test(rest)) {
      fence = "";
    }
  }
  return fence !== "";
}

export function classify(text: string, stopReason: string, marker: string, kind: Operation): TaskResult {
  const subject = kind === "review" ? "review" : "task";
  if (stopReason !== "end_turn") {
    return { status: "error", detail: `Antigravity stopped before completing the ${subject}.` };
  }

  const output = text.trimEnd();
  const boundary = output.lastIndexOf("\n") + 1;
  const lastLine = output.slice(boundary);
  const preceding = output.slice(0, boundary);
  if (lastLine.startsWith(quotaWarning) && !insideFence(preceding)) {
    return { status: "quota_exhausted", agent: "antigravity", detail: quotaWarning };
  }

  const body = preceding.trimEnd();
  if (lastLine === marker && body && !body.includes(marker)) {
    return { status: "ok", agent: "antigravity", output: body };
  }

  return { status: "error", detail: `Antigravity returned an incomplete ${subject} or invalid completion marker.` };
}
