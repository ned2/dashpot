// Permission-prompt experiment for Issue #531: whether the transcript file a
// Claude Code hook names is modified while a permission prompt is open, and
// whether it is modified when the prompt is answered or denied.
// Drives a pinned Claude Code binary against a loopback Messages API fixture
// with an isolated configuration directory, as an interactive terminal and as
// a `claude --bg` session answered through `claude attach`. Each scenario has a
// session of its own, which raises one or two prompts and leaves the first open for
// HOLD ms before the runner types an answer. Meanwhile the runner reads every
// transcript file's modification time ten times a second and records each
// change with the types, never the text, of the lines it added. The command a
// prompt asks for creates a file, so the file's absence shows that the prompt
// was still open. The runner asserts only what it needs to keep going, and the
// verifier checks the trace against the claims.
//
// Usage: node run.mjs <absolute claude binary> <version> [scenario ...]
// Launch it detached with `setsid -f`, outside every harness session.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { spawn, execFileSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, closeSync, existsSync, mkdirSync, mkdtempSync, openSync, readFileSync, readSync, readdirSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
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
const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-531-"));
// Claude Code's messaging sockets need a short path, or it falls back to the
// directory the operator's own sessions share.
const runtime = mkdtempSync("/tmp/dp531-");
console.log(`Isolated fixture: ${root} (runtime ${runtime})`);
const fixture = path.join(root, "repository");
// Outside the checkout, so that auto mode puts the command to its classifier.
const marks = path.join(root, "marks");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const dashed = (directory) => directory.replace(/[^A-Za-z0-9]/g, "-");
const retained = (text) => text.replaceAll(root, "$ROOT").replaceAll(dashed(root), "$ROOT").replaceAll(runtime, "$RUNTIME").replaceAll(tmpParent, "$TMPDIR")
  .replaceAll(here, "$EXPERIMENT").replaceAll(shared, "$SHARED").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const [binary, expectedVersion, ...chosen] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary) && expectedVersion, "Pass the absolute path to the Claude Code binary and its version");

const above = ancestry(process.ppid, 64, 1);
const host = above.find((entry) => entry.comm === "claude" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every Claude Code session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
for (const key of ["CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID"]) assert(!process.env[key], `Run this from a scrubbed environment: ${key} is set`);
const launcherDirectory = path.join(root, "bin");
mkdirSync(launcherDirectory);
const launcher = path.join(launcherDirectory, "claude");
symlinkSync(binary, launcher);
const env = {
  PATH: `${launcherDirectory}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  XDG_RUNTIME_DIR: runtime,
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: path.join(root, "claude-config"),
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  DISABLE_BUG_COMMAND: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  TERM: "xterm-256color",
  SPIKE_STOP_PID: String(process.pid),
};
for (const dir of [fixture, marks, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
writeFileSync(path.join(fixture, "README.md"), "Fixture\n");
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
const sink = await listen(async (req, res) => {
  const record = await body(req);
  if (new URL(req.url, "http://fixture").pathname === "/hook") trace("hook", record);
  else trace("command", { label: record.label, phase: record.phase });
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The fixture model: the latest `SPIKE:<label>` text selects a sequence whose
// steps are answered one by one. A step is one tool call, or a list of calls
// made in one message. A task notification ends the turn it wakes.
const HOLD = 75000;
const commandScript = path.join(shared, "command.mjs");
// `node` is allowed by a rule; `touch` is not, so it raises the prompt.
const allowed = (label, hold, background = false) => ({ tool: "Bash", input: { command: `node ${commandScript} ${label} ${hold}`, description: "Fixture step", timeout: 300000, ...(background ? { run_in_background: true } : {}) } });
const ask = (mark) => ({ tool: "Bash", input: { command: `touch ${path.join(marks, mark)}`, description: "Fixture ask" } });
const delegate = (child, background) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: background } });
const steadily = (label, times, each) => Array.from({ length: times }, (_, index) => allowed(`${label}-${index + 1}`, each));
const sequences = {
  "terminal-answered": [ask("terminal-answered")],
  "terminal-denied": [ask("terminal-denied")],
  "terminal-escaped": [ask("terminal-escaped")],
  "bg-answered": [ask("bg-answered")],
  "bg-denied": [ask("bg-denied")],
  // Auto mode asks at once where a rule says so. Otherwise it asks for what its
  // classifier would check once a person has chosen, in a notice of its own, to
  // approve such calls: the classifier cannot be reached through the fixture.
  "auto-rule": [ask("auto-rule")],
  "auto-unchecked": [ask("auto-unchecked")],
  "bg-auto": [ask("bg-auto")],
  "child-background": [delegate("child-background-ask", true)],
  "child-background-ask": [ask("child-background")],
  // The same once the sub-agent has run a command, with another after the ask.
  "child-later": [delegate("child-later-ask", true)],
  "child-later-ask": [allowed("child-later-before", 3000), ask("child-later"), allowed("child-later-after", 8000)],
  "child-denied": [delegate("child-denied-ask", true)],
  "child-denied-ask": [ask("child-denied")],
  // The session waits at a prompt while something else of it goes on.
  "beside-child-working": [delegate("child-steady", true), ask("beside-child-working")],
  "child-steady": steadily("child-steady", 14, 8000),
  "bg-beside-child": [delegate("child-steady", true), ask("bg-beside-child")],
  "beside-child-ending": [delegate("child-brief", true), ask("beside-child-ending")],
  "child-brief": steadily("child-brief", 3, 8000),
  "beside-command": [allowed("beside-command", 25000, true), ask("beside-command")],
  "parallel-command": [[allowed("parallel-command", 20000), ask("parallel-command")]],
  "parallel-child": [[delegate("child-parallel", false), ask("parallel-child")]],
  "child-parallel": steadily("child-parallel", 3, 8000),
  "parallel-children": [[delegate("child-quick", false), delegate("child-asking", false)]],
  "child-quick": steadily("child-quick", 3, 8000),
  "child-asking": [ask("parallel-children")],
};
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
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  let label = null;
  let latestUser = -1;
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    const parts = typeof message.content === "string" ? [{ type: "text", text: message.content }] : message.content ?? [];
    for (const part of parts) {
      if (part.type !== "text") continue;
      const match = part.text?.includes("<task-notification>") ? [null, "wake"] : part.text?.match(/SPIKE:([a-z0-9-]+)/);
      if (match) { label = match[1]; latestUser = index; }
    }
  });
  const offered = tools.includes("Bash");
  const answered = messages.slice(latestUser + 1).filter((message) => message.role === "assistant" && Array.isArray(message.content) && message.content.some((part) => part.type === "tool_use")).length;
  const planned = offered ? sequences[label]?.[answered] : undefined;
  const calls = planned ? [planned].flat() : [];
  const outcome = messages.at(-1)?.content;
  trace("model.request", { label, step: answered, calls: calls.map((call) => call.tool), available: calls.every((call) => tools.includes(call.tool)), tools: tools.length,
    errors: Array.isArray(outcome) ? outcome.filter((part) => part.type === "tool_result" && part.is_error).length : 0 });
  const message = { id: `msg_${randomUUID()}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  const content = calls.length ? calls.map((call) => ({ type: "tool_use", id: `toolu_${randomUUID().replaceAll("-", "")}`, name: call.tool, input: call.input })) : [{ type: "text", text: "Fixture complete." }];
  const reason = calls.length ? "tool_use" : "end_turn";
  if (!payload.stream) {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ...message, content, stop_reason: reason, usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  content.forEach((block, index) => {
    const use = block.type === "tool_use";
    sse("content_block_start", { index, content_block: use ? { ...block, input: {} } : { type: "text", text: "" } });
    sse("content_block_delta", { index, delta: use ? { type: "input_json_delta", partial_json: JSON.stringify(block.input) } : { type: "text_delta", text: block.text } });
    sse("content_block_stop", { index });
  });
  sse("message_delta", { delta: { stop_reason: reason, stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

// The events `dashpot integrate claude-code` subscribes at this checkout, and
// the two that tell of a prompt. A hook on every tool call is left out, as the
// Issue rejects one and its own output could reach the transcript.
const python = path.join(checkout, ".venv", "bin", "python");
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events, 'timeout': c.hook_timeout}))"], { encoding: "utf8" }));
const handler = { type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: integration.timeout };
const subscriptions = {};
for (const event of new Set([...integration.events, "PermissionRequest", "Notification"])) (subscriptions[event] ??= []).push({ hooks: [handler] });
for (const [event, matcher] of integration.matched) if (!subscriptions[event]) subscriptions[event] = [{ matcher, hooks: [handler] }];
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ env: { ANTHROPIC_BASE_URL: env.ANTHROPIC_BASE_URL }, hooks: subscriptions,
  permissions: { allow: ["Bash(node:*)", "Agent"] }, skipAutoPermissionPrompt: true }, null, 2));
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({
  hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
  customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
  projects: { [fixture]: { hasTrustDialogAccepted: true, allowedTools: [] } },
}, null, 2));
const askRule = path.join(root, "settings-ask.json");
writeFileSync(askRule, JSON.stringify({ permissions: { ask: ["Bash(touch:*)"] } }));

const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const sources = ["scripts/experiments/claude-162/ancestry.mjs", "scripts/experiments/claude-162/command.mjs",
  ...["hook.mjs", "run.mjs", "verify.mjs"].map((name) => `scripts/experiments/claude-531/${name}`)];
trace("environment", {
  version, platform: os.platform(), node: process.version, binarySHA256: sha(binary), hold: HOLD,
  flags: Object.fromEntries(Object.entries(env).filter(([key]) => /^(DISABLE|CLAUDE_CODE)_/.test(key))),
  subscriptions: { events: Object.keys(subscriptions), matched: integration.matched, timeout: integration.timeout },
  sourceSHA256: Object.fromEntries(sources.filter((file) => existsSync(path.join(checkout, file))).map((file) => [file, sha(path.join(checkout, file))])),
});

// Every transcript below the configuration directory, read ten times a second.
const projects = path.join(env.CLAUDE_CONFIG_DIR, "projects");
const seen = new Map();
const transcripts = (directory = projects) => existsSync(directory) ? readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
  const target = path.join(directory, entry.name);
  return entry.isDirectory() ? transcripts(target) : entry.name.endsWith(".jsonl") ? [target] : [];
}) : [];
const added = (file, from, to) => {
  if (to <= from) return [];
  const descriptor = openSync(file, "r");
  const buffer = Buffer.alloc(to - from);
  try { readSync(descriptor, buffer, 0, buffer.length, from); } finally { closeSync(descriptor); }
  return buffer.toString("utf8").split("\n").filter(Boolean).map((line) => {
    try {
      const entry = JSON.parse(line);
      const content = Array.isArray(entry.message?.content) ? entry.message.content.map((part) => part.type) : undefined;
      return { type: entry.type, subtype: entry.subtype, operation: entry.operation, attachment: entry.attachment?.type, content, timestamp: entry.timestamp };
    } catch { return { type: "partial" }; }
  });
};
const sample = () => {
  for (const file of transcripts()) {
    let stat;
    try { stat = statSync(file); } catch { continue; }
    const before = seen.get(file);
    if (before && before.mtimeMs === stat.mtimeMs && before.size === stat.size) continue;
    seen.set(file, { mtimeMs: stat.mtimeMs, size: stat.size });
    const relative = path.relative(projects, file).split(path.sep).slice(1);
    trace("transcript", { session: relative[0].replace(/\.jsonl$/, ""), agent: relative.length > 1 ? path.basename(file, ".jsonl") : null, mtimeMs: stat.mtimeMs, size: stat.size, lines: added(file, before?.size ?? 0, stat.size) });
  }
};
const sampler = setInterval(sample, 100);

const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = predicate(); if (found) return found; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
const hookOf = (session, event, since = 0) => records.slice(since).find((record) => record.kind === "hook" && record.payload.session_id === session && record.event === event);
const claude = (args) => {
  try { return execFileSync(launcher, args, { cwd: fixture, env, encoding: "utf8", timeout: 30000, stdio: ["ignore", "pipe", "pipe"] }); }
  catch (error) { return String(error.stdout ?? ""); }
};
const listed = (session) => {
  try { const entry = JSON.parse(claude(["agents", "--json"])).find((agent) => agent.sessionId === session); return entry ? { id: entry.id, kind: entry.kind, state: entry.state, status: entry.status, waitingFor: entry.waitingFor } : null; }
  catch { return null; }
};
const stripAnsi = (text) => text.replace(/\u001b\[[0-9;?>]*[ -\/]*[@-~]/g, " ").replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "");
const terminal = (args) => {
  const child = spawn("script", ["-qfec", `stty cols 120 rows 40; exec ${launcher} ${args.join(" ")}`, "/dev/null"], { cwd: fixture, env, stdio: ["pipe", "pipe", "ignore"] });
  const state = { child, output: "" };
  child.stdout.on("data", (chunk) => { state.output += chunk; });
  state.screen = (from = 0) => stripAnsi(state.output.slice(from)).replace(/\s+/g, " ");
  state.key = (text) => child.stdin.write(text);
  return state;
};
// The option a person would pick, by the number the prompt gives it.
const keyFor = (answer, screen) => {
  if (answer === "answered" && /proceed\? ❯ ?No\b/.test(screen)) return "\u001b[B";
  if (answer === "escaped") return "\u001b";
  const option = [...screen.matchAll(answer === "denied" ? /(\d)\. ?No\b/g : /(\d)\. ?Yes\b/g)];
  return (answer === "denied" ? option.at(-1) : option[0])?.[1];
};

const scenario = async (name, { background = false, mode = "manual", settings, answer = "answered", mark = name, notice } = {}) => {
  if (chosen.length && !chosen.includes(name)) return;
  // A background session is given its own identifier, whatever it is asked for.
  let session = background ? null : randomUUID();
  const args = [...(background ? [] : ["--session-id", session]), "--permission-mode", mode, "--model", "fixture-model", ...(settings ? ["--settings", settings] : [])];
  let client;
  let short;
  const since = records.length;
  try {
    if (background) {
      claude(["--bg", "--name", name, ...args, `SPIKE:${name}`]);
      session = await waitFor(() => JSON.parse(claude(["agents", "--json"]) || "[]").find((agent) => agent.name === name)?.sessionId, `${name} listed`);
      await waitFor(() => hookOf(session, "SessionStart"), `${name} SessionStart`);
    } else {
      client = terminal(args);
      await waitFor(() => hookOf(session, "SessionStart"), `${name} SessionStart`);
      await delay(3000);
      client.key(`SPIKE:${name}`);
      await delay(400);
      client.key("\r");
    }
    trace("scenario", { scenario: name, session, client: background ? "bg" : "terminal", mode, rule: Boolean(settings), answer });
    if (notice) {
      await waitFor(() => client.screen().includes(notice), `${name} notice`);
      await delay(1000);
      trace("notice", { scenario: name, session, agent: listed(session) });
      client.key("\r");
    }
    // The prompt that follows the notice publishes no `PermissionRequest`.
    const told = (record) => record.kind === "hook" && record.payload.session_id === session && (record.event === "PermissionRequest" || record.payload.notification_type === "permission_prompt");
    const asked = await waitFor(() => records.slice(since).find(told), `${name} prompt`, 90000);
    const marked = () => existsSync(path.join(marks, mark));
    trace("asked", { scenario: name, session, marked: marked(), hook: asked.receipt });
    await delay(20000);
    trace("listed", { scenario: name, session, agent: listed(session), marked: marked() });
    await delay(Math.max(0, asked.startedAt + HOLD - Date.now()));
    if (background) {
      short = listed(session)?.id;
      trace("attach", { scenario: name, session, marked: marked() });
      client = terminal(["attach", short]);
      await delay(6000);
    }
    sample();
    const screenshot = client.output.length;
    const key = keyFor(answer, client.screen());
    assert(key, `${name}: the prompt is on the screen`);
    trace("answer", { scenario: name, session, answer, marked: marked(), agent: listed(session) });
    client.key(key);
    // The unnumbered prompt puts No first: move down to Yes, then accept.
    if (notice) { await delay(300); client.key("\r"); }
    await delay(12000);
    trace("after", { scenario: name, session, marked: marked(), agent: listed(session) });
    writeFileSync(path.join(root, `terminal-${name}.txt`), `${client.screen(0)}\n---- after the key ----\n${client.screen(screenshot)}\n`);
    trace("scenario.end", { scenario: name });
  } catch (error) {
    if (client) writeFileSync(path.join(root, `terminal-${name}.txt`), client.screen());
    trace("scenario.failed", { scenario: name, error: String(error).replaceAll("\n", " ").slice(0, 300) });
  }
  if (background) claude(["stop", short ?? listed(session)?.id ?? name]);
  if (client) {
    client.child.kill("SIGTERM");
    if (client.child.exitCode === null && client.child.signalCode === null) await Promise.race([once(client.child, "exit"), delay(10000)]);
  }
  await delay(1000);
};

// Every process whose environment names the fixture configuration, so the
// operator's own Claude Code sessions are never observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`CLAUDE_CONFIG_DIR=${root}`) ? [describe(Number(name))] : []; } catch { return []; }
});

const plan = [
  ["terminal-answered"],
  ["terminal-denied", { answer: "denied" }],
  ["terminal-escaped", { answer: "escaped" }],
  ["bg-answered", { background: true }],
  ["bg-denied", { background: true, answer: "denied" }],
  ["auto-rule", { mode: "auto", settings: askRule }],
  ["auto-unchecked", { mode: "auto", notice: "check actions in this session" }],
  ["bg-auto", { background: true, mode: "auto", settings: askRule }],
  ["child-background"],
  ["child-later"],
  ["child-denied", { answer: "denied" }],
  ["beside-child-working"],
  ["bg-beside-child", { background: true }],
  ["beside-child-ending"],
  ["beside-command"],
  ["parallel-command"],
  ["parallel-child"],
  ["parallel-children"],
];
try {
  // Two at a time: each is a session of its own.
  const queue = [...plan];
  await Promise.all([0, 1].map(async () => { while (queue.length) await scenario(...queue.shift()); }));
  trace("complete");
} finally {
  await delay(1000);
  for (const signal of ["SIGTERM", "SIGKILL"]) {
    for (const entry of fixtureProcesses()) {
      trace("cleanup.signal", { signal, comm: entry.comm });
      try { process.kill(entry.pid, signal); } catch {}
    }
    await delay(2000);
  }
  clearInterval(sampler);
  trace("cleanup.remaining", { pids: fixtureProcesses().map((entry) => entry.pid) });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  rmSync(runtime, { recursive: true, force: true });
  console.log(`Metadata trace: ${tracePath}`);
}
