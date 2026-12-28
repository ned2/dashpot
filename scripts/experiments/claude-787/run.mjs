// Late-hook experiment for Issue #787: whether a slow `Interrupt` or
// `StopFailure` hook of Claude Code can store its event after the events that
// followed it, what that late event names, and what Dashpot then shows of the
// session and of the Worktrees its Cleanup would remove.
// Drives a pinned Claude Code binary against a loopback Messages API fixture
// with an isolated configuration directory, as a headless SDK client and as an
// interactive terminal. Every hook event goes to this checkout's real Claude
// Code publisher, subscribed exactly as `dashpot integrate claude-code`
// subscribes it, its timeout included. One hook of each scenario waits before
// its publisher starts, which stands for a hook an overloaded machine starts
// late. The trace is metadata only; the runner asserts only what it needs to
// keep going, and the verifier checks the trace against the claims.
//
// Usage: node run.mjs <absolute claude binary> <version> [scenario ...]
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
const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-787-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const sibling = path.join(root, "sibling");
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
const [binary, expectedVersion, ...chosen] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary) && expectedVersion, "Pass the absolute path to the Claude Code binary and its version");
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
  SPIKE_DELAY: path.join(root, "delay.json"),
};
for (const dir of [fixture, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const versionOf = (target) => execFileSync(target, ["--version"], { env, encoding: "utf8" }).trim();
const version = versionOf(binary);
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);

// A Dashpot Project whose sessions stay unbound: the state is what is measured.
mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"), { recursive: true });
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
writeFileSync(path.join(fixture, "issues", ".gitkeep"), "");
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "sibling", sibling);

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
// The sub-agent the latest `SubagentStart` named, for a follow-up message.
let latestAgent = null;
const sink = await listen(async (req, res) => {
  const record = await body(req);
  if (record.env) delete record.env.CLAUDE_CODE_MESSAGING_TOKEN;
  if (record.event === "SubagentStart") latestAgent = record.payload.agent_id;
  trace(new URL(req.url, "http://fixture").pathname === "/hook" ? "hook" : "command", record);
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The fixture model: the latest `SPIKE:<label>` text selects a tool sequence,
// and the turn ends once every step has a result. A task notification selects
// the sequence named `wake`. A label ending in `-fail` answers its last request
// with HTTP 400. A step `think` holds the answer that follows it, as a model
// at work with no command running does. A step whose tool Claude Code defers is
// preceded by the ToolSearch call that loads it, which is not a step.
const commandScript = path.join(shared, "command.mjs");
const report = (label, hold, directory) => ({ tool: "Bash", input: { command: `${directory ? `cd ${directory} && ` : ""}node ${commandScript} ${label} ${hold}`, description: "Fixture step", timeout: 120000 } });
const delegate = (child, background) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: background } });
const send = (label) => ({ tool: "SendMessage", input: { to: "$AGENT_ID", summary: "Fixture message", message: `SPIKE:${label}` } });
const HOLD = 60000;
const LATE = 7000;
const WORK = 12000;
const THINK = 9000;
const sequences = {
  idle: { steps: [] },
  hold: { steps: [report("hold", HOLD)] },
  "turn-fail": { steps: [] },
  quick: { steps: [] },
  work: { steps: [report("work", WORK)] },
  move: { steps: [{ tool: "EnterWorktree", input: { path: sibling } }, report("move", WORK)], think: THINK },
  "delegate-later": { steps: [delegate("child-fail", true)] },
  "delegate-same": { steps: [delegate("child-fail", false), send("child-work")] },
  "child-fail": { steps: [] },
  wake: { steps: [] },
  resume: { steps: [send("child-work")] },
  "child-work": { steps: [report("child-work", WORK, sibling)], think: THINK },
  "bg-hold": { steps: [delegate("child-steady", true), report("bg-hold", HOLD)] },
  "child-steady": { steps: [report("child-steady", 25000)] },
  "delegate-twice": { steps: [delegate("child-fail", true)] },
  "child-again-fail": { steps: [report("child-again-fail", 6000)] },
  "resume-again": { steps: [send("child-again-fail")] },
  "delegate-running": { steps: [delegate("child-slow-fail", true)] },
  "child-slow-fail": { steps: [report("child-slow-fail", 10000)] },
  message: { steps: [send("note"), report("message", WORK)] },
  // Taken in at the running sub-agent's next step, whose request then fails.
  note: { steps: [], fail: true },
  "delegate-notified": { steps: [delegate("child-brief", true), report("delegate-notified", 6000), report("notified", HOLD)] },
  "child-brief": { steps: [report("child-brief", 500)] },
  notified: { steps: [report("notified", HOLD)] },
};
// What the turn a finished sub-agent wakes does: nothing, or the follow-up.
let woken = "wake";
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
      const match = part.text?.includes("<task-notification>") ? [null, woken] : part.text?.match(/SPIKE:([a-z0-9-]+)/);
      if (match) { label = match[1]; latestUser = index; }
    }
  });
  const later = messages.slice(latestUser + 1).flatMap((message) => Array.isArray(message.content) ? message.content : []);
  const searches = later.filter((part) => part.type === "tool_use" && part.name === "ToolSearch");
  const results = later.filter((part) => part.type === "tool_result" && !searches.some((use) => use.id === part.tool_use_id));
  const sequence = (label && sequences[label]) || { steps: [] };
  const planned = sequence.steps[results.length];
  let step = planned && { ...planned, input: JSON.parse(JSON.stringify(planned.input).replaceAll("$AGENT_ID", latestAgent ?? "none")) };
  const wanted = step?.tool ?? null;
  const available = step ? tools.includes(step.tool) : null;
  const query = `select:${wanted}`;
  const searching = step && !available && tools.includes("ToolSearch") && !searches.some((use) => use.input?.query === query);
  if (searching) step = { tool: "ToolSearch", input: { query, max_results: 1 } };
  const outcome = results.at(-1);
  const text = outcome && (typeof outcome.content === "string" ? outcome.content : outcome.content?.map((part) => part.text ?? "").join(" ") ?? "");
  const previous = later.find((part) => part.type === "tool_use" && part.id === outcome?.tool_use_id)?.name;
  const fail = !step && tools.length > 0 && (sequence.fail || /-fail$/.test(label ?? ""));
  trace("model.request", { label, step: results.length, tool: wanted, available: searching ? "deferred" : available, tools: tools.length, failed: fail,
    outcome: outcome && previous !== "Bash" ? { tool: previous, isError: outcome.is_error ?? null, text: text.slice(0, 400) } : undefined });
  if (fail) {
    res.writeHead(400, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "fixture failure" } }));
    return;
  }
  if (!step && tools.length > 0 && sequence.think) await delay(sequence.think);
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
// publisher. The timeout is the integration's too: it bounds how late a hook
// can store its event.
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events, 'timeout': c.hook_timeout}))"], { encoding: "utf8" }));
const handler = { type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: integration.timeout };
const subscriptions = {};
for (const event of integration.events) (subscriptions[event] ??= []).push({ hooks: [handler] });
for (const [event, matcher] of integration.matched) (subscriptions[event] ??= []).push({ matcher, hooks: [handler] });
const configure = (directory) => {
  mkdirSync(directory, { recursive: true });
  writeFileSync(path.join(directory, "settings.json"), JSON.stringify({ env: { ANTHROPIC_BASE_URL: env.ANTHROPIC_BASE_URL }, hooks: subscriptions }, null, 2));
  // Pre-accept onboarding and trust so neither clients nor workers prompt.
  writeFileSync(path.join(directory, ".claude.json"), JSON.stringify({
    hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
    customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
    projects: Object.fromEntries([fixture, sibling].map((directory) => [directory, { hasTrustDialogAccepted: true, allowedTools: [] }])),
  }, null, 2));
};
configure(env.CLAUDE_CONFIG_DIR);
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const sources = ["scripts/experiments/claude-162/ancestry.mjs", "scripts/experiments/claude-162/command.mjs",
  ...["hook.mjs", "run.mjs", "verify.mjs"].map((name) => `scripts/experiments/claude-787/${name}`),
  ...["sessions/agent_runs.py", "sessions/harnesses.py", "sessions/hook_publish.py", "sessions/hook_records.py", "sessions/integrate/registry.py", "repository/cleanup/obstacles.py"].map((name) => path.join("src", "dashpot", name))];
trace("environment", {
  version, platform: os.platform(), node: process.version, binarySHA256: sha(binary),
  delays: { late: LATE, work: WORK, think: THINK },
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
const hookSince = (since, session, event, child = false) => records.slice(since).find((record) => record.kind === "hook" && record.payload.session_id === session && record.event === event && Boolean(record.payload.agent_id) === child);
const shellSince = (since, label, phase = "start") => records.slice(since).find((record) => record.kind === "command" && record.label === label && record.phase === phase);
// The hooks whose wrapper has started, one that is still waiting included.
const startedHooks = () => existsSync(env.SPIKE_STARTED) ? readFileSync(env.SPIKE_STARTED, "utf8").trim().split("\n").map((line) => JSON.parse(line)) : [];
// The next such event waits; the wrapper it reaches leaves the rest alone.
const slow = (event, child = false) => writeFileSync(env.SPIKE_DELAY, JSON.stringify({ event, child, ms: LATE }));
const lateSince = (since) => records.slice(since).find((record) => record.kind === "hook" && record.delayed > 0);
const lateStored = (since, label) => waitFor(() => lateSince(since), `${label} late hook`, 20000);
// The session's stored hook records, by the Worktree whose store holds each.
const stored = () => Object.fromEntries([["main", fixture], ["sibling", sibling]].map(([name, directory]) => {
  const store = path.join(directory, ".dashpot", "state", "sessions");
  const files = existsSync(store) ? readdirSync(store).filter((file) => file.endsWith(".json")) : [];
  return [name, files.map((file) => { try { return JSON.parse(readFileSync(path.join(store, file), "utf8")); } catch { return null; } }).filter(Boolean)
    .map(({ sessionId, state, event, turnStartedAt, lastActivityAt, liveSubagents }) => ({ sessionId, state, event, turn: Boolean(turnStartedAt), lastActivityAt, liveSubagents }))];
}));
const named = (directory) => directory === fixture ? "main" : directory === sibling ? "sibling" : directory;
// What a person's dashboard reads, every Agent Session of the Project, and
// what stands in the way of a Cleanup of the linked Worktree.
const observe = (scenario, label) => {
  const run = (...args) => {
    try { return JSON.parse(execFileSync(dashpot, args, { cwd: fixture, env, encoding: "utf8", timeout: 60000, stdio: ["ignore", "pipe", "pipe"] })); }
    catch (error) { if (error.stdout) return JSON.parse(error.stdout); throw error; }
  };
  const records = stored();
  const runs = run("--json").agentRuns.map(({ processOrSession, state, observationTarget, turnStartedAt }) => ({ session: processOrSession, state, at: named(observationTarget), turn: Boolean(turnStartedAt) }));
  const cleanup = run("worktree", "check", sibling, "--json");
  const obstacles = [cleanup].flat().flatMap((entry) => entry.obstacles ?? []).map(({ kind, sessionId, agents }) => ({ kind, sessionId, agents }));
  return trace("observation", { scenario, label, runs, obstacles, stored: records });
};
// Every process whose environment names a fixture configuration, so the
// operator's own Claude Code sessions are never observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`CLAUDE_CONFIG_DIR=${root}`) ? [describe(Number(name))] : []; } catch { return []; }
});

// A headless SDK client: `claude -p` over stream-json.
const headless = () => {
  const child = spawn(launcher, ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", ...commonArgs], { cwd: fixture, env, stdio: ["pipe", "ignore", "ignore"] });
  const write = (message) => child.stdin.write(JSON.stringify(message) + "\n");
  let interrupts = 0;
  const say = (text) => write({ type: "user", message: { role: "user", content: [{ type: "text", text }] } });
  return {
    child,
    prompt: (label) => say(`SPIKE:${label}`),
    interrupt: () => write({ type: "control_request", request_id: `interrupt-${interrupts += 1}`, request: { subtype: "interrupt" } }),
    clear: () => say("/clear"),
    close: () => child.stdin.end(),
  };
};
// A terminal on a pseudo-terminal, whose Esc is the interrupt a person types.
const stripAnsi = (text) => text.replace(/\u001b\[[0-9;?>]*[ -\/]*[@-~]/g, " ").replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "");
const terminal = () => {
  const child = spawn("script", ["-qfec", `stty cols 120 rows 40; exec ${launcher} ${commonArgs.join(" ")}`, "/dev/null"], { cwd: fixture, env: { ...env, TERM: "xterm-256color" }, stdio: ["pipe", "pipe", "ignore"] });
  const state = { child, terminal: true, output: "" };
  child.stdout.on("data", (chunk) => { state.output += chunk; });
  state.screen = () => stripAnsi(state.output).replace(/\s+/g, " ");
  state.key = (text) => child.stdin.write(text);
  // A prompt interrupted early comes back into the input, so clear the line.
  state.prompt = async (label) => { state.key("\u0015"); await delay(200); state.key(`SPIKE:${label}`); await delay(300); state.key("\r"); };
  state.interrupt = () => state.key("\u001b");
  state.clear = async () => { state.key("/clear"); await delay(60); state.key("\r"); };
  state.close = () => child.kill("SIGTERM");
  return state;
};

// Run one scenario on a client and session of its own.
const scenario = async (name, kind, body) => {
  if (chosen.length && !chosen.includes(name)) return;
  const since = records.length;
  rmSync(env.SPIKE_DELAY, { force: true });
  woken = "wake";
  const client = kind === "sdk" ? headless() : terminal();
  if (kind === "sdk") client.prompt("idle");
  const session = (await waitFor(() => records.slice(since).find((record) => record.kind === "hook" && record.event === "SessionStart"), `${name} SessionStart`)).payload.session_id;
  if (kind === "sdk") await waitFor(() => hookSince(since, session, "Stop"), `${name} idle Stop`);
  else await delay(3000);
  trace("scenario", { scenario: name, client: kind, session });
  const from = records.length;
  const prompt = async (label) => { trace("prompt", { scenario: name, label }); await client.prompt(label); };
  try {
    await body({ client, session, from, prompt, observe: (label) => observe(name, label) });
    trace("scenario.end", { scenario: name });
  } catch (error) {
    if (client.terminal) writeFileSync(path.join(root, `terminal-${name}.txt`), client.output);
    trace("scenario.failed", { scenario: name, error: String(error).replaceAll("\n", " ").slice(0, 300) });
  }
  client.close();
  if (client.child.exitCode === null && client.child.signalCode === null) await Promise.race([once(client.child, "exit"), delay(15000)]);
  await delay(2000);
  observe(name, "exited");
};
// Cut the session's turn short, its hook made slow, and go straight on.
const cutShort = async (how, { client, from, prompt }) => {
  const event = how === "interrupt" ? "Interrupt" : "StopFailure";
  slow(event);
  if (how === "interrupt") {
    await prompt("hold");
    await waitFor(() => shellSince(from, "hold"), "hold shell");
    trace("interrupt", {});
    client.interrupt();
    // A terminal reads an Esc with text straight after it as Alt and a key.
    if (client.terminal) await delay(200);
  } else {
    const before = startedHooks().length;
    await prompt("turn-fail");
    await waitFor(() => startedHooks().slice(before).find((hook) => hook.event === event), "StopFailure started");
  }
};

try {
  // a. A second turn ends and a third works before the first turn's end is
  // stored.
  for (const [name, kind, how] of [["a-sdk-interrupt", "sdk", "interrupt"], ["a-sdk-failure", "sdk", "failure"], ["a-terminal-interrupt", "terminal", "interrupt"]]) {
    await scenario(name, kind, async (run) => {
      await cutShort(how, run);
      await run.prompt("quick");
      await waitFor(() => hookSince(run.from, run.session, "Stop"), "quick Stop");
      await run.prompt("work");
      await waitFor(() => shellSince(run.from, "work"), "work shell");
      run.observe("before");
      await lateStored(run.from, name);
      run.observe("after");
      await waitFor(() => records.slice(run.from).filter((record) => record.kind === "hook" && record.event === "Stop").length === 2, "work Stop");
      run.observe("stopped");
    });
  }
  // The first turn's end is still outstanding once two later turns have begun,
  // the second of which was cut short too.
  await scenario("a-sdk-twice", "sdk", async (run) => {
    await cutShort("interrupt", run);
    const second = records.length;
    await run.prompt("hold");
    await waitFor(() => shellSince(second, "hold"), "second hold shell");
    trace("interrupt", {});
    run.client.interrupt();
    await run.prompt("work");
    await waitFor(() => shellSince(second, "work"), "work shell");
    run.observe("before");
    await lateStored(run.from, "a-sdk-twice");
    run.observe("after");
    await waitFor(() => hookSince(second, run.session, "Stop"), "work Stop");
    run.observe("stopped");
  });
  // The second turn is a queued prompt's, which only its own `Stop` names.
  await scenario("a-terminal-queued", "terminal", async (run) => {
    slow("Interrupt");
    await run.prompt("hold");
    await waitFor(() => shellSince(run.from, "hold"), "hold shell");
    await run.prompt("quick");
    await delay(2000);
    trace("interrupt", {});
    run.client.interrupt();
    await waitFor(() => hookSince(run.from, run.session, "Stop"), "queued Stop");
    const third = records.length;
    await run.prompt("work");
    await waitFor(() => shellSince(third, "work"), "work shell");
    run.observe("before");
    await lateStored(run.from, "a-terminal-queued");
    run.observe("after");
    await waitFor(() => hookSince(third, run.session, "Stop"), "work Stop");
    run.observe("stopped");
  });
  // b. `/clear` ends the conversation and begins another before the first
  // one's interrupted turn is stored; the last also leaves a sub-agent working.
  for (const [name, kind, how] of [["b-terminal-interrupt", "terminal", "interrupt"], ["b-terminal-failure", "terminal", "failure"], ["b-sdk-interrupt", "sdk", "interrupt"], ["b-terminal-subagent", "terminal", "subagent"]]) {
    await scenario(name, kind, async (run) => {
      if (how === "subagent") {
        slow("Interrupt");
        await run.prompt("bg-hold");
        await waitFor(() => shellSince(run.from, "bg-hold") && shellSince(run.from, "child-steady"), "bg-hold shells");
        run.client.interrupt();
        await delay(200);
      } else await cutShort(how, run);
      trace("clear", { scenario: name });
      await run.client.clear();
      const began = await waitFor(() => records.slice(run.from).find((record) => record.kind === "hook" && record.event === "SessionStart"), "cleared SessionStart");
      trace("cleared", { scenario: name, ended: run.session, began: began.payload.session_id });
      if (!lateSince(run.from)) run.observe("before");
      await lateStored(run.from, name);
      run.observe("after");
      await run.prompt("quick");
      await waitFor(() => hookSince(run.from, began.payload.session_id, "Stop"), "quick Stop");
      run.observe("later");
    });
  }
  // c. A sub-agent an API error ended is given another turn before its end is
  // stored: by the turn its failure wakes, or by the turn that started it.
  for (const [name, prompt] of [["c-later-turn", "delegate-later"], ["c-same-turn", "delegate-same"]]) {
    await scenario(name, "sdk", async (run) => {
      slow("StopFailure", true);
      woken = "resume";
      await run.prompt(prompt);
      await waitFor(() => shellSince(run.from, "child-work"), "child-work shell");
      woken = "wake";
      if (!lateSince(run.from)) run.observe("before");
      await lateStored(run.from, name);
      run.observe("after-commanding");
      await waitFor(() => shellSince(run.from, "child-work", "end"), "child-work shell end");
      await delay(1000);
      run.observe("after-thinking");
      await waitFor(() => hookSince(run.from, run.session, "SubagentStop", true), "child-work SubagentStop");
      await delay(3000);
      run.observe("stopped");
    });
  }
  // What a sub-agent's end names, with no hook slow: one that fails, is resumed
  // in a later turn and fails again; and one started in one turn and sent a
  // message in the next while it runs, which then fails.
  await scenario("c-fails-twice", "sdk", async (run) => {
    woken = "resume-again";
    await run.prompt("delegate-twice");
    await waitFor(() => shellSince(run.from, "child-again-fail"), "child-again-fail shell");
    woken = "wake";
    const failures = () => records.slice(run.from).filter((record) => record.kind === "hook" && record.event === "StopFailure" && record.payload.agent_id);
    await waitFor(() => failures().length === 2, "second StopFailure");
    await delay(3000);
    run.observe("stopped");
  });
  await scenario("c-messaged", "sdk", async (run) => {
    await run.prompt("delegate-running");
    await waitFor(() => shellSince(run.from, "child-slow-fail") && hookSince(run.from, run.session, "Stop"), "child-slow-fail shell");
    await run.prompt("message");
    await waitFor(() => shellSince(run.from, "message"), "message shell");
    await waitFor(() => hookSince(run.from, run.session, "StopFailure", true), "messaged StopFailure");
    await waitFor(() => shellSince(run.from, "message", "end"), "message shell end");
    await delay(3000);
    run.observe("stopped");
  });
  // d. The next turn moves the session to the linked Worktree before the first
  // turn's end is stored.
  for (const [name, kind, how] of [["d-sdk-interrupt", "sdk", "interrupt"], ["d-sdk-failure", "sdk", "failure"], ["d-terminal-interrupt", "terminal", "interrupt"]]) {
    await scenario(name, kind, async (run) => {
      await cutShort(how, run);
      await run.prompt("move");
      await waitFor(() => shellSince(run.from, "move"), "move shell");
      run.observe("before");
      await lateStored(run.from, name);
      run.observe("after-commanding");
      await waitFor(() => shellSince(run.from, "move", "end"), "move shell end");
      await delay(1000);
      run.observe("after-thinking");
      await waitFor(() => hookSince(run.from, run.session, "Stop"), "move Stop");
      run.observe("stopped");
    });
  }
  // The same move, by a prompt queued behind the turn Esc ends, which runs
  // with no `UserPromptSubmit` of its own.
  await scenario("d-terminal-queued", "terminal", async (run) => {
    slow("Interrupt");
    await run.prompt("hold");
    await waitFor(() => shellSince(run.from, "hold"), "hold shell");
    await run.prompt("move");
    await delay(2000);
    trace("interrupt", {});
    run.client.interrupt();
    await waitFor(() => shellSince(run.from, "move"), "move shell");
    run.observe("before");
    await lateStored(run.from, "d-terminal-queued");
    run.observe("after-commanding");
    await waitFor(() => shellSince(run.from, "move", "end"), "move shell end");
    await delay(1000);
    run.observe("after-thinking");
    await waitFor(() => hookSince(run.from, run.session, "Stop"), "move Stop");
    run.observe("stopped");
  });
  // Whether a turn told of a finished sub-agent while it works goes on under
  // its own prompt, so that its interrupt still names the turn running.
  await scenario("notified", "sdk", async (run) => {
    woken = "notified";
    await run.prompt("delegate-notified");
    await waitFor(() => shellSince(run.from, "notified"), "notified shell");
    run.observe("working");
    trace("interrupt", {});
    run.client.interrupt();
    await waitFor(() => hookSince(run.from, run.session, "Interrupt"), "notified Interrupt");
    await delay(1500);
    run.observe("interrupted");
  });
  trace("complete");
} finally {
  // Leave nothing of the isolated clients behind.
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
