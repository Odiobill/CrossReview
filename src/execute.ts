import { execFile, spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { randomUUID } from "node:crypto";
import { realpathSync } from "node:fs";
import { promisify } from "node:util";
import { isAbsolute } from "node:path";
import { Readable, Writable } from "node:stream";
import { setTimeout as delay } from "node:timers/promises";
import { ClientApp, ndJsonStream, PROTOCOL_VERSION, RequestError, type AnyMessage, type ClientConnection } from "@agentclientprotocol/sdk";
import { classify, withMarker, type TaskResult, type Operation } from "./result.ts";

export type ReviewInput = { prompt: string, cwd: string };

function error(detail: string): TaskResult {
  return { status: "error", detail };
}

function signalGroup(pid: number, signal: NodeJS.Signals | 0): boolean {
  try {
    process.kill(-pid, signal);
    return true;
  } catch (cause) {
    if ((cause as NodeJS.ErrnoException).code === "ESRCH") return false;
    throw cause;
  }
}

async function cleanup(child: ChildProcessWithoutNullStreams, connection?: ClientConnection) {
  const pid = child.pid;
  if (pid) signalGroup(pid, "SIGTERM");
  connection?.close();
  child.stdin.destroy();
  child.stdout.destroy();
  child.stderr.destroy();
  if (!pid) return;

  // The group can outlive its leader. Wait for descendants as well as Node's exit event.
  for (const grace of [2000, 1000]) {
    const until = performance.now() + grace;
    while (performance.now() < until) {
      if (!signalGroup(pid, 0) && (child.exitCode !== null || child.signalCode !== null)) return;
      await delay(20);
    }
    if (grace === 2000) signalGroup(pid, "SIGKILL");
  }
  throw new Error("Process group survived cleanup");
}

export async function execute(kind: Operation, input: ReviewInput, signal?: AbortSignal): Promise<TaskResult> {
  const subject = kind === "review" ? "review" : "task";
  const label = kind === "review" ? "Review" : "Task";
  if (typeof input?.prompt !== "string" || !input.prompt.trim()) return error(`Missing ${subject} prompt.`);
  const { cwd, prompt } = input;
  if (typeof cwd !== "string" || !isAbsolute(cwd)) return error(`Expected an absolute ${subject} directory.`);
  const seconds = process.env.CROSSREVIEW_TIMEOUT_SEC ?? "1800";
  if (!/^[1-9]\d*$/.test(seconds) || Number(seconds) > 1800) {
    return error("CROSSREVIEW_TIMEOUT_SEC must be an integer from 1 to 1800.");
  }
  if (signal?.aborted) return error(`${label} cancelled.`);

  // Check the requested checkout independently of any repository inherited from Codex.
  const { CROSSREVIEW_AGY_FILE_AUTH: fileAuth, ...env } = process.env;
  for (const key of ["GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"]) {
    delete env[key];
  }
  const deadline = performance.now() + Number(seconds) * 1000;
  try {
    const { stdout } = await promisify(execFile)("git", ["rev-parse", "--show-toplevel"], {
      cwd, env, signal, encoding: "utf8", timeout: Math.min(5000, Number(seconds) * 1000),
      killSignal: "SIGKILL", maxBuffer: 16384
    });
    if (stdout !== realpathSync.native(cwd) + "\n") return error("Expected a Git worktree root.");
  } catch {
    return error(signal?.aborted ? `${label} cancelled.` : "Could not verify Git worktree root.");
  }
  if (signal?.aborted) return error(`${label} cancelled.`);
  if (performance.now() >= deadline) return error(`${label} timed out.`);

  let connection: ClientConnection | undefined;
  let child: ChildProcessWithoutNullStreams | undefined;
  let failure: TaskResult | undefined;
  function fail(detail: string) {
    failure ??= error(detail);
    connection?.close();
  }
  const cancel = () => fail(`${label} cancelled.`);
  const timeout = setTimeout(() => fail(`${label} timed out.`), deadline - performance.now());
  signal?.addEventListener("abort", cancel, { once: true });
  let stage = "launch";
  let result: TaskResult;
  try {
    // Headless services can opt into agy's existing file login without changing the host.
    if (fileAuth === "1") env.AGY_CLI_FORCE_FILE_TOKEN_STORAGE = "true";
    child = spawn("agy", ["acp", "--dangerously-skip-permissions"], { cwd, env, detached: true });
    child.once("error", () => fail("Could not launch agy."));
    child.once("exit", () => fail(`Antigravity exited during ${subject}.`));
    child.stderr.resume();
    const disconnected = () => fail("Antigravity transport failed.");
    for (const stream of [child.stdin, child.stdout, child.stderr]) stream.on("error", disconnected);
    child.stdout.once("end", disconnected);

    let sessionId: string | undefined;
    let previous: string | undefined;
    let text = "";
    // The SDK answers malformed frames with a JSON-RPC error and continues.
    // Its NDJSON writer emits one complete encoded frame per write.
    const writer = Writable.toWeb(child.stdin).getWriter();
    const stream = ndJsonStream(new WritableStream({
      write(bytes) {
        const frame = JSON.parse(new TextDecoder().decode(bytes));
        if (frame.id === null && frame.error) return fail("Malformed Antigravity transport frame.");
        return writer.write(bytes);
      }
    }), Readable.toWeb(child.stdout) as ReadableStream<Uint8Array>);

    // Invalid notifications can be dropped by SDK validation. Count updates
    // before dispatch and acknowledge them only in the typed handler.
    let pendingUpdates = 0;
    stream.readable = stream.readable.pipeThrough(new TransformStream<AnyMessage, AnyMessage>({
      transform(frame, controller) {
        if ("method" in frame && frame.method === "session/update") {
          const id = (frame.params as { sessionId?: unknown } | null)?.sessionId;
          if (sessionId && typeof id === "string" && id !== sessionId) return;
          pendingUpdates++;
        }
        controller.enqueue(frame);
      }
    }));
    const app = new ClientApp().onNotification("session/update", ({ params }) => {
      pendingUpdates--;
      const { update } = params;
      if (params.sessionId !== sessionId || update.sessionUpdate !== "agent_message_chunk" ||
          update.content.type !== "text") return;
      if (update.messageId && previous && update.messageId !== previous && !text.endsWith("\n")) text += "\n";
      previous = update.messageId ?? previous;
      text += update.content.text;
    });
    connection = app.connect(stream);
    const { agent } = connection;
    stage = "initialization";
    const init = await agent.request("initialize", { protocolVersion: PROTOCOL_VERSION, clientCapabilities: {} });
    if (init.protocolVersion !== PROTOCOL_VERSION) throw new Error("Incompatible ACP version");
    stage = "session creation";
    ({ sessionId } = await agent.request("session/new", { cwd, mcpServers: [] }));
    stage = "prompt";
    const marker = "CROSSREVIEW_DONE_" + randomUUID();
    const response = await agent.request("session/prompt", {
      sessionId, prompt: [{ type: "text", text: withMarker(prompt, marker, kind) }]
    });
    result = pendingUpdates === 0
      ? classify(text, response.stopReason, marker, kind)
      : error("Invalid Antigravity session update.");
  } catch (cause) {
    result = cause instanceof RequestError && cause.code === -32000
      ? error("Antigravity authentication required.")
      : error(`Antigravity ${stage} failed.`);
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", cancel);
  }
  const outcome = failure ?? result;
  try {
    if (child) await cleanup(child, connection);
    return signal?.aborted ? error(`${label} cancelled.`) : outcome;
  } catch {
    return error("Antigravity process cleanup failed.");
  }
}
