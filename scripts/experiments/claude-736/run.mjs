// Cut-short turn experiment for Issue #736: what Claude Code publishes when a
// turn ends in an interrupt or an API error rather than a `Stop`, and what
// Dashpot then shows of the session, with and without a sub-agent working.
// Drives a pinned Claude Code binary against a loopback Messages API fixture
// with an isolated configuration directory, as a headless SDK client, as an
// interactive terminal, and as a `--bg` worker in an attached terminal. Every
// hook event goes to this checkout's real Claude Code publisher, subscribed
// exactly as `dashpot integrate claude-code` subscribes it. Given an older
// binary too, it records what that release makes of the same subscriptions
// when it starts. The trace is metadata only; the runner asserts only what it
// needs to keep going, and the verifier checks the trace against the claims.
//
// Usage: node run.mjs <absolute claude binary> <version> [<absolute older binary> <version>]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, execFileSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../claude-162/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const shared = path.resolve(here, "..", "claude-162");
const checkout = path.resolve(here, "..", "..", "..");
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-736-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const retained = (text) => text.replaceAll(root, "$ROOT").replaceAll(tmpParent, "$TMPDIR").replaceAll(tmpParent.replace(/[^A-Za-z0-9]/g, "-"), "$TMPDIR")
  .replaceAll(here, "$EXPERIMENT").replaceAll(shared, "$SHARED").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME")
  // An ancestor's command line is cut to length, which can cut a path short.
  .replace(/\/tmp\/[^\s"\\]*(?=")/g, (cut) => tmpParent.startsWith(cut) ? "$TMPDIR" : cut);
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const [binary, expectedVersion, olderBinary, olderVersion] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary) && expectedVersion, "Pass the absolute path to the Claude Code binary and its version");
assert(!olderBinary || (path.isAbsolute(olderBinary) && olderVersion), "Pass the older binary's absolute path with its version");
const dashpot = path.join(checkout, ".venv", "bin", "dashpot");
const publisher = path.join(checkout, ".venv", "bin", "dashpot-claude-code-hook");
const python = path.join(checkout, ".venv", "bin", "python");

// A Claude Code session above the runner would be the host Dashpot finds for
// any fixture process it does not recognise, so refuse to start below one.
const above = ancestry(process.ppid, 64, 1);
const host = above.find((entry) => entry.comm === "claude" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every Claude Code session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
// Clients start through a launcher named `claude`, as a person's do.
const launch = (name, target) => {
  const directory = path.join(root, name);
  mkdirSync(directory);
  symlinkSync(target, path.join(directory, "claude"));
  return directory;
};
const launcherDirectory = launch("bin", binary);
const launcher = path.join(launcherDirectory, "claude");
const env = {
  PATH: `${launcherDirectory}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: path.join(root, "claude-config"),
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  DISABLE_BUG_COMMAND: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  TERM: "dumb",
  SPIKE_STOP_PID: String(process.pid),
  SPIKE_DASHPOT: dashpot,
  SPIKE_PUBLISHER: publisher,
  SPIKE_STARTED: path.join(root, "started.jsonl"),
};
for (const dir of [fixture, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const versionOf = (target) => execFileSync(target, ["--version"], { env, encoding: "utf8" }).trim();
const version = versionOf(binary);
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);
if (olderBinary) assert.equal(versionOf(olderBinary), `${olderVersion} (Claude Code)`);

// A Dashpot Project whose sessions stay unbound: the state is what is measured.
mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"), { recursive: true });
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
writeFileSync(path.join(fixture, "issues", ".gitkeep"), "");
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");

const listen = async (handler) => {
  const server = http.createServer(async (req, res) => {
    try { await handler(req, res); } catch (error) {
      trace("server.error", { path: req.url, error: String(error?.stack ?? error) });
      if (!res.headersSent) res.writeHead(500);
      res.end();
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return { server, url: `http://127.0.0.1:${server.address().port}` };
};
const body = async (req) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
};
const failing = new Set();
const failed = new Set();
const sink = await listen(async (req, res) => {
  const record = await body(req);
  if (record.env) delete record.env.CLAUDE_CODE_MESSAGING_TOKEN;
  if (record.event === "StopFailure") for (const label of failing) failed.add(label);
  trace(new URL(req.url, "http://fixture").pathname === "/hook" ? "hook" : "command", record);
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The fixture model: the latest `SPIKE:<label>` text selects a tool sequence,
// and the turn ends once every step has a result. A label ending in `-fail`
// answers its request after the last step with HTTP 400, and Claude Code's
// retries of it too, until a `StopFailure` arrives; later requests under the
// label, such as the turn a finished sub-agent wakes, are answered normally.
// `-queued-fail` and `-queued-stop` hold their last answer while the next
// prompt is queued, with no tool step left to take it in at.
const commandScript = path.join(shared, "command.mjs");
const report = (label, hold) => ({ tool: "Bash", input: { command: `node ${commandScript} ${label} ${hold}`, description: "Fixture step", timeout: 120000 } });
const delegate = (child) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: true } });
const HOLD = 60000;
const CHILD = 20000;
const sequences = {};
for (const lead of ["h", "t", "w", "f", "c"]) {
  sequences[`${lead}-idle`] = [];
  sequences[`${lead}-hold`] = [report(`${lead}-hold`, HOLD)];
  sequences[`${lead}-race`] = [report(`${lead}-race`, HOLD)];
  sequences[`${lead}-next`] = [report(`${lead}-next`, 8000)];
  sequences[`${lead}-early`] = [];
  sequences[`${lead}-fail`] = [];
  sequences[`${lead}-queued-fail`] = [];
  sequences[`${lead}-dequeued`] = [report(`${lead}-dequeued`, 8000)];
  sequences[`${lead}-slow`] = [];
  sequences[`${lead}-taken`] = [report(`${lead}-taken`, 6000)];
  sequences[`${lead}-taken-in`] = [report(`${lead}-taken-in`, HOLD)];
  sequences[`${lead}-queued-stop`] = [];
  sequences[`${lead}-after`] = [report(`${lead}-after`, 8000)];
  sequences[`${lead}-delegate`] = [delegate(`${lead}-child-fail`)];
  sequences[`${lead}-child-fail`] = [];
  sequences[`${lead}-bg-hold`] = [delegate(`${lead}-child-a`), report(`${lead}-bg-hold`, HOLD)];
  sequences[`${lead}-bg-fail`] = [delegate(`${lead}-child-b`)];
  sequences[`${lead}-queued-hold`] = [report(`${lead}-queued-hold`, HOLD)];
  sequences[`${lead}-popped`] = [report(`${lead}-popped`, 8000)];
  for (const child of ["a", "b"]) sequences[`${lead}-child-${child}`] = [report(`${lead}-child-${child}`, CHILD)];
}
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/messages")) {
    trace("model.other", { path: url.pathname, method: req.method });
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "not_found_error", message: "fixture" } }));
    return;
  }
  const messages = payload.messages ?? [];
  let label = null;
  let latestUser = -1;
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    const parts = typeof message.content === "string" ? [{ type: "text", text: message.content }] : message.content ?? [];
    for (const part of parts) {
      const match = part.type === "text" && part.text?.match(/SPIKE:([a-z0-9-]+)/);
      if (match) { label = match[1]; latestUser = index; }
    }
  });
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  const results = messages.slice(latestUser + 1).flatMap((message) => Array.isArray(message.content) ? message.content.filter((part) => part.type === "tool_result") : []);
  const step = ((label && sequences[label]) || [])[results.length];
  const fail = !step && tools.length > 0 && /-fail$/.test(label ?? "") && !failed.has(label);
  trace("model.request", { label, step: results.length, tool: step?.tool ?? null, available: step ? tools.includes(step.tool) : null, tools: tools.length, failed: fail });
  if (fail) {
    failing.add(label);
    if (label.endsWith("-queued-fail")) await delay(2500);
    res.writeHead(400, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "fixture failure" } }));
    return;
  }
  if (!step && tools.length > 0 && label?.endsWith("-queued-stop")) await delay(2500);
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  if (!payload.stream) {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ...message, content: [{ type: "text", text: "Fixture complete." }], stop_reason: "end_turn", usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  const use = step && tools.includes(step.tool);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  sse("content_block_start", { index: 0, content_block: use ? { type: "tool_use", id: `toolu_${records.length}`, name: step.tool, input: {} } : { type: "text", text: "" } });
  sse("content_block_delta", { index: 0, delta: use ? { type: "input_json_delta", partial_json: JSON.stringify(step.input) } : { type: "text_delta", text: "Fixture complete." } });
  sse("content_block_stop", { index: 0 });
  sse("message_delta", { delta: { stop_reason: use ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

// Subscribe the hook exactly as `dashpot integrate claude-code` does, read
// from this checkout's integration, with the wrapper in place of the
// publisher. Only the timeout is the fixture's: the wrapper adds a hop. One
// more `UserPromptSubmit` hook stands for a person's own, which can outlast
// Dashpot's; it does nothing until the `slow` scenario asks it to.
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events}))"], { encoding: "utf8" }));
const handler = { type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: 15 };
const subscriptions = {};
for (const event of integration.events) (subscriptions[event] ??= []).push({ hooks: [handler] });
for (const [event, matcher] of integration.matched) (subscriptions[event] ??= []).push({ matcher, hooks: [handler] });
const slowFlag = path.join(root, "slow");
subscriptions.UserPromptSubmit.push({ hooks: [{ type: "command", command: `if [ -e ${slowFlag} ]; then sleep 8; fi`, timeout: 15 }] });
// A supervised worker takes its gateway from the settings, not from the
// environment of the client that dispatched it.
const configure = (directory) => {
  mkdirSync(directory, { recursive: true });
  writeFileSync(path.join(directory, "settings.json"), JSON.stringify({ env: { ANTHROPIC_BASE_URL: env.ANTHROPIC_BASE_URL }, hooks: subscriptions }, null, 2));
  // Pre-accept onboarding and trust so neither clients nor workers prompt.
  writeFileSync(path.join(directory, ".claude.json"), JSON.stringify({
    hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
    customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
    projects: { [fixture]: { hasTrustDialogAccepted: true, allowedTools: [] } },
  }, null, 2));
};
configure(env.CLAUDE_CONFIG_DIR);
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const sources = ["scripts/experiments/claude-162/ancestry.mjs", "scripts/experiments/claude-162/command.mjs",
  ...["hook.mjs", "run.mjs", "verify.mjs"].map((name) => `scripts/experiments/claude-736/${name}`),
  ...["sessions/agent_runs.py", "sessions/harnesses.py", "sessions/hook_publish.py", "sessions/hook_records.py", "sessions/integrate/registry.py"].map((name) => path.join("src", "dashpot", name))];
trace("environment", {
  version, platform: os.platform(), node: process.version, binarySHA256: sha(binary),
  older: olderBinary ? { version: `${olderVersion} (Claude Code)`, binarySHA256: sha(olderBinary) } : null,
  flags: Object.fromEntries(Object.entries(env).filter(([key]) => /^(DISABLE|CLAUDE_CODE)_/.test(key))),
  subscriptions: integration, sourceSHA256: Object.fromEntries(sources.map((file) => [file, sha(path.join(checkout, file))])),
});

const commonArgs = ["--dangerously-skip-permissions", "--model", "fixture-model"];
const hooks = () => records.filter((record) => record.kind === "hook");
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = predicate(); if (found) return found; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
// The first hook of a session's own turn, or of its sub-agents, since a point.
const hookSince = (since, session, event) => records.slice(since).find((record) => record.kind === "hook" && record.payload.session_id === session && record.event === event);
const shellSince = (since, label) => records.slice(since).find((record) => record.kind === "command" && record.label === label && record.phase === "start");
const shellEnd = (since, label) => records.slice(since).find((record) => record.kind === "command" && record.label === label && record.phase === "end");
const requestSince = (since, label) => records.slice(since).find((record) => record.kind === "model.request" && record.label === label && record.tools > 0);
// The hooks whose wrapper has started, which one killed never posts.
const startedHooks = () => existsSync(env.SPIKE_STARTED) ? readFileSync(env.SPIKE_STARTED, "utf8").trim().split("\n").map((line) => JSON.parse(line)) : [];
// What a person's dashboard reads: the headless snapshot of the Project.
const observe = (label, session) => {
  const snapshot = JSON.parse(execFileSync(dashpot, ["--json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 }));
  const runs = snapshot.agentRuns.filter((run) => run.processOrSession.startsWith(session))
    .map(({ harness, state, issueId, orphaned }) => ({ harness, state, issueId, orphaned }));
  return trace("observation", { label, session, runs });
};
const claude = async (args, timeout = 60000) => {
  const child = spawn(launcher, args, { cwd: fixture, env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const timer = setTimeout(() => child.kill("SIGTERM"), timeout);
  const [status, signal] = await once(child, "exit");
  clearTimeout(timer);
  trace("action.claude", { args, status, signal, stderr: stderr.slice(-500) });
  return { status, stdout, stderr };
};
// Every process whose environment names a fixture configuration, so the
// operator's own Claude Code sessions are never observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`CLAUDE_CONFIG_DIR=${root}`) ? [describe(Number(name))] : []; } catch { return []; }
});

// A headless SDK client: `claude -p` over stream-json.
const headless = async () => {
  const child = spawn(launcher, ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", ...commonArgs], { cwd: fixture, env, stdio: ["pipe", "ignore", "ignore"] });
  const write = (message) => child.stdin.write(JSON.stringify(message) + "\n");
  let interrupts = 0;
  return {
    child,
    prompt: (label) => write({ type: "user", message: { role: "user", content: [{ type: "text", text: `SPIKE:${label}` }] } }),
    interrupt: () => write({ type: "control_request", request_id: `interrupt-${interrupts += 1}`, request: { subtype: "interrupt" } }),
    close: () => child.stdin.end(),
  };
};
// A terminal on a pseudo-terminal, whose Esc is the interrupt a person types.
const stripAnsi = (text) => text.replace(/\u001b\[[0-9;?>]*[ -\/]*[@-~]/g, " ").replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "");
const terminal = (command, environment = env) => {
  const child = spawn("script", ["-qfec", `stty cols 120 rows 40; exec ${command}`, "/dev/null"], { cwd: fixture, env: { ...environment, TERM: "xterm-256color" }, stdio: ["pipe", "pipe", "ignore"] });
  const state = { child, terminal: true, output: "" };
  child.stdout.on("data", (chunk) => { state.output += chunk; });
  state.screen = () => stripAnsi(state.output).replace(/\s+/g, " ");
  state.key = (text) => child.stdin.write(text);
  // A prompt interrupted early comes back into the input, so clear the line.
  state.prompt = async (label) => { state.key("\u0015"); await delay(200); state.key(`SPIKE:${label}`); await delay(300); state.key("\r"); };
  state.interrupt = () => state.key("\u001b");
  state.close = () => child.kill("SIGTERM");
  return state;
};

// Each way a turn is cut short, on one client. Every step records which hooks
// arrived since its prompt by receipt, and what Dashpot shows at each point.
const cutShort = async (name, session, client, steps) => {
  const step = (label) => `${name}-${label}`;
  const begin = async (label) => {
    const since = records.length;
    trace("prompt", { client: name, session, label: step(label) });
    await client.prompt(step(label));
    return since;
  };
  const settle = async (label) => { await delay(1500); observe(step(label), session); };
  if (steps.includes("hold")) {
    const since = await begin("hold");
    await waitFor(() => shellSince(since, step("hold")), `${step("hold")} shell`);
    observe(step("hold-working"), session);
    trace("interrupt", { client: name, label: step("hold") });
    client.interrupt();
    await waitFor(() => hookSince(since, session, "Interrupt"), `${step("hold")} Interrupt`);
    await settle("hold-interrupted");
  }
  // The next prompt follows the interrupt at once: the new turn must not be
  // left reading as the interrupted one. Which hook is stored last varies.
  for (let races = steps.filter((entry) => entry === "race").length; races > 0; races -= 1) {
    const since = await begin("race");
    await waitFor(() => shellSince(since, step("race")), `${step("race")} shell`);
    trace("interrupt", { client: name, label: step("race") });
    client.interrupt();
    // A terminal reads an Esc with text straight after it as Alt and a key.
    if (client.terminal) await delay(200);
    await client.prompt(step("next"));
    await waitFor(() => shellSince(since, step("next")), `${step("next")} shell`);
    await settle("next-working");
    await waitFor(() => hookSince(since, session, "Stop"), `${step("next")} Stop`);
    await settle("next-stopped");
  }
  if (steps.includes("early")) {
    // Interrupted while the prompt's own hook still runs, before any request.
    const before = startedHooks().length;
    const since = await begin("early");
    while (startedHooks().length === before) await delay(5);
    trace("interrupt", { client: name, label: step("early") });
    client.interrupt();
    await delay(6000);
    observe(step("early-interrupted"), session);
    trace("early", { client: name, started: startedHooks().slice(before), hooks: records.slice(since).filter((record) => record.kind === "hook").map((record) => record.event) });
  }
  if (steps.includes("slow")) {
    // Interrupted once Dashpot's hook has finished, while another of the same
    // prompt's hooks still runs.
    writeFileSync(slowFlag, "");
    const since = await begin("slow");
    await waitFor(() => hookSince(since, session, "UserPromptSubmit"), `${step("slow")} UserPromptSubmit`);
    await delay(500);
    trace("interrupt", { client: name, label: step("slow") });
    client.interrupt();
    await delay(4000);
    observe(step("slow-interrupted"), session);
    trace("slow", { client: name, requested: Boolean(requestSince(since, step("slow"))), hooks: records.slice(since).filter((record) => record.kind === "hook").map((record) => record.event) });
    rmSync(slowFlag);
  }
  if (steps.includes("taken")) {
    // A prompt sent while a tool runs is taken in by the same turn at its next
    // step, which is then interrupted.
    const since = await begin("taken");
    await waitFor(() => shellSince(since, step("taken")), `${step("taken")} shell`);
    await client.prompt(step("taken-in"));
    await waitFor(() => shellSince(since, step("taken-in")), `${step("taken-in")} shell`);
    await settle("taken-working");
    trace("interrupt", { client: name, label: step("taken") });
    client.interrupt();
    await waitFor(() => hookSince(since, session, "Interrupt"), `${step("taken")} Interrupt`);
    await settle("taken-interrupted");
  }
  if (steps.includes("queued-stop")) {
    // A prompt queued behind a turn's last answer runs once the turn stops.
    const since = await begin("queued-stop");
    await waitFor(() => requestSince(since, step("queued-stop")), `${step("queued-stop")} request`);
    await client.prompt(step("after"));
    await waitFor(() => shellSince(since, step("after")), `${step("after")} shell`);
    await settle("after-working");
    await waitFor(() => shellEnd(since, step("after")), `${step("after")} shell end`);
    await delay(2000);
    await settle("after-stopped");
  }
  if (steps.includes("fail")) {
    const since = await begin("fail");
    await waitFor(() => hookSince(since, session, "StopFailure"), `${step("fail")} StopFailure`);
    await settle("fail-failed");
  }
  if (steps.includes("queued-fail")) {
    // A prompt queued behind a turn starts as soon as that turn fails.
    const since = await begin("queued-fail");
    await waitFor(() => records.slice(since).find((record) => record.kind === "model.request" && record.failed), `${step("queued-fail")} request`);
    await client.prompt(step("dequeued"));
    await waitFor(() => shellSince(since, step("dequeued")), `${step("dequeued")} shell`);
    await waitFor(() => hookSince(since, session, "StopFailure"), `${step("queued-fail")} StopFailure`);
    await settle("dequeued-working");
    await waitFor(() => hookSince(since, session, "Stop"), `${step("dequeued")} Stop`);
    await settle("dequeued-stopped");
  }
  if (steps.includes("bg-fail")) {
    const since = await begin("bg-fail");
    await waitFor(() => hookSince(since, session, "StopFailure"), `${step("bg-fail")} StopFailure`);
    await settle("bg-fail-failed");
    await waitFor(() => hookSince(since, session, "SubagentStop"), `${step("bg-fail")} SubagentStop`);
    // The finished sub-agent wakes its session for one more turn.
    await waitFor(() => hookSince(since, session, "Stop"), `${step("bg-fail")} Stop`);
    await settle("bg-fail-done");
  }
  if (steps.includes("queued-hold")) {
    // A person queues a prompt behind a working turn, then presses Esc.
    const since = await begin("queued-hold");
    await waitFor(() => shellSince(since, step("queued-hold")), `${step("queued-hold")} shell`);
    await client.prompt(step("popped"));
    await delay(2000);
    trace("interrupt", { client: name, label: step("queued-hold") });
    client.interrupt();
    await waitFor(() => shellSince(since, step("popped")), `${step("popped")} shell`, 8000).catch(() => {});
    await settle("queued-hold-interrupted");
    trace("queued", { client: name, ran: Boolean(shellSince(since, step("popped"))) });
    await delay(12000);
    observe(step("queued-hold-later"), session);
  }
  if (steps.includes("bg-hold")) {
    const since = await begin("bg-hold");
    await waitFor(() => shellSince(since, step("child-a")) && shellSince(since, step("bg-hold")), `${step("bg-hold")} shells`);
    observe(step("bg-hold-working"), session);
    trace("interrupt", { client: name, label: step("bg-hold") });
    client.interrupt();
    await waitFor(() => hookSince(since, session, "Interrupt"), `${step("bg-hold")} Interrupt`);
    await settle("bg-hold-interrupted");
    // Longer than the sub-agent's command, so one still working stops here.
    await delay(CHILD + 8000);
    observe(step("bg-hold-later"), session);
  }
  if (steps.includes("delegate")) {
    // The sub-agent's own request fails, not its session's.
    const since = await begin("delegate");
    await waitFor(() => requestSince(since, step("child-fail")), `${step("child-fail")} request`);
    await delay(25000);
    observe(step("delegate-later"), session);
  }
};

const sessionStarted = (since, label) => waitFor(() => records.slice(since).find((record) => record.kind === "hook" && record.event === "SessionStart"), `${label} SessionStart`);
try {
  // 1. A headless SDK client. The interrupt that kills a background sub-agent
  // comes last, since nothing but the session's end releases it.
  let since = records.length;
  const sdk = await headless();
  await sdk.prompt("h-idle");
  let session = (await sessionStarted(since, "h")).payload.session_id;
  await waitFor(() => hookSince(since, session, "Stop"), "h-idle Stop");
  trace("client", { name: "h", session });
  await cutShort("h", session, sdk, ["hold", "race", "race", "race", "race", "race", "early", "slow", "fail", "queued-fail", "taken", "queued-stop", "bg-fail", "bg-hold"]);
  sdk.close();
  await waitFor(() => hookSince(since, session, "SessionEnd"), "h SessionEnd");
  // Another, since a sub-agent that fails may be left holding its session.
  since = records.length;
  const delegating = await headless();
  await delegating.prompt("f-idle");
  session = (await sessionStarted(since, "f")).payload.session_id;
  await waitFor(() => hookSince(since, session, "Stop"), "f-idle Stop");
  trace("client", { name: "f", session });
  await cutShort("f", session, delegating, ["delegate"]);
  delegating.close();
  await waitFor(() => hookSince(since, session, "SessionEnd"), "f SessionEnd");

  // 2. An interactive terminal.
  since = records.length;
  const tty = terminal(`${launcher} ${commonArgs.join(" ")}`);
  session = (await sessionStarted(since, "t")).payload.session_id;
  trace("client", { name: "t", session });
  await delay(3000);
  await cutShort("t", session, tty, ["hold", "race", "early", "slow", "fail", "queued-fail", "taken", "queued-stop", "bg-fail", "queued-hold", "bg-hold", "delegate"]);
  if (process.env.SPIKE_DEBUG_TERMINAL === "1") writeFileSync(path.join(root, "terminal-t.txt"), tty.output);
  tty.close();
  // Another, whose conversation `/clear` ends straight after each Esc.
  since = records.length;
  const cleared = terminal(`${launcher} ${commonArgs.join(" ")}`);
  session = (await sessionStarted(since, "c")).payload.session_id;
  trace("client", { name: "c", session });
  await delay(3000);
  for (let clears = 3; clears > 0; clears -= 1) {
    since = records.length;
    trace("prompt", { client: "c", session, label: "c-hold" });
    await cleared.prompt("c-hold");
    await waitFor(() => shellSince(since, "c-hold"), "c-hold shell");
    trace("interrupt", { client: "c", label: "c-hold" });
    cleared.interrupt();
    await delay(60);
    cleared.key("/clear");
    await delay(60);
    cleared.key("\r");
    const next = (await sessionStarted(since, "c cleared")).payload.session_id;
    await delay(2500);
    trace("cleared", { client: "c", ended: session, began: next });
    observe("c-ended", session);
    observe("c-began", next);
    session = next;
  }
  if (process.env.SPIKE_DEBUG_TERMINAL === "1") writeFileSync(path.join(root, "terminal-c.txt"), cleared.output);
  cleared.close();

  // 3. A supervised worker, interrupted from an attached terminal.
  since = records.length;
  const dispatched = await claude(["--bg", "SPIKE:w-idle", "--name", "w", ...commonArgs]);
  assert.equal(dispatched.status, 0, `dispatch: ${dispatched.stderr}`);
  session = (await waitFor(() => records.slice(since).find((record) => record.kind === "hook" && record.event === "Stop"), "w-idle Stop", 90000)).payload.session_id;
  trace("client", { name: "w", session });
  const listed = JSON.parse((await claude(["agents", "--json"])).stdout).find((entry) => entry.sessionId === session);
  const attached = terminal(`${launcher} attach ${listed.id}`);
  await delay(4000);
  await cutShort("w", session, attached, ["hold", "fail"]);
  if (process.env.SPIKE_DEBUG_TERMINAL === "1") writeFileSync(path.join(root, "terminal-w.txt"), attached.output);
  attached.close();

  // 4. A release from before `Interrupt`, started with the same subscriptions:
  // a terminal twice, since the first start's answer might be kept, and
  // headless once.
  if (olderBinary) {
    const directory = launch("older-bin", olderBinary);
    const older = { ...env, PATH: `${directory}:${env.PATH}`, CLAUDE_CONFIG_DIR: path.join(root, "older-config") };
    configure(older.CLAUDE_CONFIG_DIR);
    const events = (from) => records.slice(from).filter((record) => record.kind === "hook").map((record) => record.event);
    for (const start of [1, 2]) {
      since = records.length;
      const started = terminal(`${path.join(directory, "claude")} ${commonArgs.join(" ")}`, older);
      await delay(8000);
      const beforeAnswer = events(since);
      const screen = started.screen();
      started.key("\r");
      await sessionStarted(since, "older");
      trace("older.start", { start, screen: screen.slice(0, 1500), beforeAnswer, afterAnswer: events(since) });
      started.close();
      await delay(3000);
    }
    since = records.length;
    const child = spawn(path.join(directory, "claude"), ["-p", "SPIKE:h-idle", ...commonArgs], { cwd: fixture, env: older, stdio: ["ignore", "ignore", "pipe"] });
    let stderr = "";
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    const [status] = await once(child, "exit");
    trace("older.headless", { status, stderr: stderr.slice(0, 600), hooks: events(since) });
  }
  trace("complete");
} finally {
  // Leave nothing of the isolated clients and supervisor behind.
  await claude(["daemon", "stop", "--any"], 30000).catch(() => {});
  await delay(1500);
  for (const entry of fixtureProcesses()) {
    trace("cleanup.kill", { pid: entry.pid, comm: entry.comm });
    try { process.kill(entry.pid, "SIGKILL"); } catch {}
  }
  await delay(500);
  trace("cleanup.remaining", { pids: fixtureProcesses().map((entry) => entry.pid) });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  console.log(`Metadata trace: ${tracePath}`);
}
