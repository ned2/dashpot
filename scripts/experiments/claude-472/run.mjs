// Interim sub-agent stop run for Issue #472: what Claude Code publishes when a
// sub-agent ends its turn while its own background work still runs, when that
// work ends, and when the sub-agent resumes, beside a genuine final stop, and
// what Dashpot lists and Cleanup blocks on at each point.
// Drives a pinned Claude Code binary against a loopback Messages API fixture
// with an isolated configuration. A Lead session in the main checkout starts
// background sub-agents whose commands hold on gates the runner opens. Every
// event `dashpot integrate claude-code` subscribes goes to this checkout's
// real publisher; every other documented event is recorded without being
// published, so an event at the background work's end would show. The trace is
// metadata only, and the verifier checks it against the findings.
//
// Usage: node run.mjs <absolute claude binary> <version>
// SPIKE_SCENARIOS=<comma-separated names> runs a subset.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, spawnSync, execFileSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../claude-466/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const shared = path.resolve(here, "..", "claude-466");
const checkout = path.resolve(here, "..", "..", "..");
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-472-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const worktreeA = path.join(root, "repository.worktrees", "a");
const worktreeB = path.join(root, "repository.worktrees", "b");
const gates = path.join(root, "gates");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(tmpParent, "$TMPDIR")
  .replaceAll(here, "$EXPERIMENT").replaceAll(shared, "$SHARED").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const [binary, expectedVersion] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary) && expectedVersion, "Pass the absolute path to the Claude Code binary and its version");
const selected = process.env.SPIKE_SCENARIOS ? new Set(process.env.SPIKE_SCENARIOS.split(",")) : null;
const venv = (name) => path.join(checkout, ".venv", "bin", name);

// A harness session above the runner would be the host Dashpot finds for a
// fixture process it does not recognise, so refuse to start below one.
const host = ancestry(process.ppid, 64, 1).find((entry) => entry.comm === "claude" || entry.comm.startsWith("codex") || entry.comm === "opencode"
  || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
const launcherDirectory = path.join(root, "bin");
mkdirSync(launcherDirectory);
const launcher = path.join(launcherDirectory, "claude");
symlinkSync(binary, launcher);

const home = path.join(root, "home");
const env = {
  PATH: `${launcherDirectory}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: home,
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: path.join(home, ".claude"),
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  DISABLE_BUG_COMMAND: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  // The loopback fixture has no server-side auto-mode classifier; the fixture
  // model answers the local one.
  CLAUDE_CODE_AUTO_MODE_SERVER: "0",
  TERM: "dumb",
  SPIKE_STOP_PID: String(process.pid),
  SPIKE_PUBLISHER: venv("dashpot-claude-code-hook"),
  SPIKE_STORE: path.join(fixture, ".dashpot", "state", "sessions"),
  SPIKE_GATES: gates,
};
for (const dir of [fixture, gates, home, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);

// A Dashpot Project with two linked Worktrees beside it.
mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"), { recursive: true });
writeFileSync(path.join(fixture, "issues", ".keep"), "");
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
writeFileSync(path.join(fixture, ".git", "info", "exclude"), "/.claude/\n/.dashpot/state/\n");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
for (const [name, worktree] of [["a", worktreeA], ["b", worktreeB]]) git("worktree", "add", "-b", name, worktree);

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
  trace(new URL(req.url, "http://fixture").pathname === "/hook" ? "hook" : "command", record);
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

const python = venv("python");
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events}))"], { encoding: "utf8" }));
// The hook events the Claude Code hooks reference lists that Dashpot does not
// subscribe, or subscribes for named tools only. WorktreeCreate and
// WorktreeRemove would replace what Claude Code does, and FileChanged fires
// only for files a matcher names.
const observed = ["Setup", "UserPromptExpansion", "PreToolUse", "PermissionRequest", "PermissionDenied", "PostToolUse", "PostToolUseFailure",
  "PostToolBatch", "Notification", "MessageDisplay", "TaskCreated", "TaskCompleted", "TeammateIdle", "InstructionsLoaded", "ConfigChange",
  "CwdChanged", "DirectoryAdded", "PreCompact", "PostCompact", "PreModelSwitch", "PostModelSwitch", "Elicitation", "ElicitationResult"];
const handler = (mode = "") => ({ type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}${mode}`, timeout: 15 });
const subscriptions = {};
for (const event of integration.events) (subscriptions[event] ??= []).push({ hooks: [handler()] });
for (const [event, matcher] of integration.matched) (subscriptions[event] ??= []).push({ matcher, hooks: [handler()] });
for (const event of observed) (subscriptions[event] ??= []).push({ hooks: [handler(" observe")] });
// The narrow subscriptions that could name the sub-agent a background task
// belongs to: an `if` on the call's own `run_in_background`, in the form
// the permissions reference documents, and the tools that only start such
// work. `Bash(*)` is the control: an `if` that every Bash call meets. Each
// marks its records, so a call one leaves out shows beside the unfiltered
// PostToolUse above.
const launches = [["Bash", "Bash(run_in_background:true)"], ["Bash", "Bash(*)"], ["Agent"], ["Monitor"]];
for (const [matcher, condition] of launches) subscriptions.PostToolUse.push({ matcher, hooks: [{ ...handler(` observe '${condition ?? matcher}'`), ...(condition ? { if: condition } : {}) }] });
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ hooks: subscriptions }, null, 2));
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({
  hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
  customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
  projects: Object.fromEntries([fixture, worktreeA, worktreeB].map((dir) => [dir, { hasTrustDialogAccepted: true, allowedTools: [] }])),
}, null, 2));

// The fixture model. A conversation is named by the last `SPIKE:<label>` in its
// user text, and each task notification it takes in begins that label's next
// turn. Every tool result since then advances the turn by a step, and a turn
// with no step left ends in text. A tool Claude Code defers is loaded with
// ToolSearch first, as a model reading the deferred-tool list does.
const commandScript = path.join(shared, "command.mjs");
const held = (label, gate, extra = {}, directory = null) => ({ tool: "Bash", input: { command: `${directory ? `cd ${directory} && ` : ""}${process.execPath} ${commandScript} ${label} wait ${gate}`, description: "Fixture step", ...extra } });
const backgrounded = (label, gate, directory = null) => held(label, gate, { run_in_background: true }, directory);
const delegate = (child) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: true } });
const handback = { tool: "SubagentHandback", input: { message: "Fixture report." } };
const turns = {};
const texts = (content) => typeof content === "string" ? [content] : (content ?? []).filter((part) => part.type === "text").map((part) => part.text ?? "");
const uses = (message, type) => Array.isArray(message.content) ? message.content.filter((part) => part.type === type) : [];
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/messages")) {
    res.writeHead(url.pathname.endsWith("/count_tokens") ? 200 : 404, { "content-type": "application/json" });
    res.end(JSON.stringify(url.pathname.endsWith("/count_tokens") ? { input_tokens: 100 } : { type: "error", error: { type: "not_found_error", message: "fixture" } }));
    return;
  }
  const messages = payload.messages ?? [];
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  let label = null;
  let turn = 0;
  let trigger = -1;
  let enforced = 0;
  // What a notice delivered to this conversation says of the task it names.
  let notice;
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    const text = texts(message.content).join("\n");
    // A resumed sub-agent's text can quote the Lead's prompt, so only the Lead
    // takes a new label; a sub-agent keeps the one it was started with.
    const named = !label || label.includes("-lead") ? [...text.matchAll(/SPIKE:([a-z0-9-]+)/g)].at(-1)?.[1] : undefined;
    if (text.includes("[handback-send-enforce]")) enforced += 1;
    if (named) { label = named; turn = 0; trigger = index; }
    else if (text.includes("<task-notification>")) {
      if (messages.slice(trigger + 1, index).some((entry) => entry.role === "assistant")) turn += 1;
      trigger = index;
      notice = [...text.matchAll(/<task-notification>[\s\S]*?(?:<\/task-notification>|$)/g)].map(([block]) => ({
        task: block.match(/<task-id>([^<]*)/)?.[1] ?? null, status: block.match(/<status>([^<]*)/)?.[1] ?? null,
        ownWorkRunning: /background work of its own still running|waiting on/i.test(block) }));
    }
  });
  const since = messages.slice(trigger + 1);
  const searches = since.flatMap((message) => uses(message, "tool_use").filter((part) => part.name === "ToolSearch"));
  const done = since.filter((message) => message.role === "user" && uses(message, "tool_result").some((part) => !searches.some((use) => use.id === part.tool_use_id))).length;
  const step = tools.length ? turns[label]?.[turn]?.[done] ?? null : null;
  const lastText = texts(messages.at(-1)?.content).join(" ");
  const classifier = !tools.length && /<severity>/.test(lastText);
  const query = step && !tools.includes(step.tool) ? `select:${step.tool}` : null;
  const load = query && tools.includes("ToolSearch") && !searches.some((use) => use.input?.query === query);
  const call = load ? { tool: "ToolSearch", input: { query, max_results: 1 } } : query ? null : step;
  trace("model.request", { label, turn, step: done, tool: call?.tool ?? null, unavailable: query && !load ? step.tool : undefined, classifier, enforced, notice,
    handbackOffered: tools.includes("SubagentHandback"), tools: tools.length, stream: Boolean(payload.stream) });
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  if (!payload.stream) {
    const stopped = classifier && Boolean(payload.stop_sequences?.includes("</severity>"));
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ...message, content: [{ type: "text", text: classifier ? `<severity>5${stopped ? "" : "</severity>"}` : "Fixture complete." }],
      stop_reason: stopped ? "stop_sequence" : "end_turn", stop_sequence: stopped ? "</severity>" : null, usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  sse("content_block_start", { index: 0, content_block: call ? { type: "tool_use", id: `toolu_${records.length}`, name: call.tool, input: {} } : { type: "text", text: "" } });
  sse("content_block_delta", { index: 0, delta: call ? { type: "input_json_delta", partial_json: JSON.stringify(call.input) } : { type: "text_delta", text: "Fixture complete." } });
  sse("content_block_stop", { index: 0 });
  sse("message_delta", { delta: { stop_reason: call ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = predicate(); if (found) return found; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
// A wait that is itself the measurement records a timeout, not a failure.
const settle = async (predicate, label, timeout) => {
  try { await waitFor(predicate, label, timeout); trace("wait", { label, met: true }); return true; } catch { trace("wait", { label, met: false, timeout }); return false; }
};
const hooks = (event, agent) => records.filter((record) => record.kind === "hook" && record.event === event && (agent === undefined || record.payload.agent_id === agent));
const command = (label, phase = "start") => records.find((record) => record.kind === "command" && record.label === label && record.phase === phase);
const open = (gate) => { trace("gate", { gate }); writeFileSync(path.join(gates, gate), ""); };
const running = (pid) => { try { return !/\) Z /.test(readFileSync(`/proc/${pid}/stat`, "utf8")); } catch { return false; } };
// Every process whose environment names this fixture, so no other Claude Code
// session is ever observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`SPIKE_GATES=${gates}`) ? [describe(Number(name))] : []; } catch { return []; }
});
const check = (worktree) => {
  const ran = spawnSync(venv("dashpot"), ["worktree", "check", worktree, "--json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 });
  try {
    const parsed = JSON.parse(ran.stdout);
    return { removable: parsed.removable, blockers: parsed.obstacles.map((obstacle) => obstacle.kind) };
  } catch { return { status: ran.status, stderr: retained(ran.stderr ?? "").slice(-400) }; }
};
// What Dashpot lists and Cleanup would block on now, and which of the
// scenario's commands still run.
const probe = (p, label, commands) => {
  const state = readdirSync(env.SPIKE_STORE).filter((name) => name.endsWith(".json")).map((name) => JSON.parse(readFileSync(path.join(env.SPIKE_STORE, name), "utf8")))
    .filter((record) => record.sessionId === sessions[p].session).map(({ event, state, liveSubagents }) => ({ event, state, liveSubagents }));
  return trace("probe", { scenario: p, label, commands: Object.fromEntries(commands.map((name) => [name, running(command(name)?.pid)])), store: state, checks: { a: check(worktreeA), b: check(worktreeB) } });
};

const sessions = {};
const stripAnsi = (text) => text.replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "").replace(/\u001b\[[0-9;?<=>]*[ -\/]*[@-~]/g, "").replace(/\u001b[()][0-9A-Za-z]|\u001b[=>78]/g, "");
// The Lead: an interactive session in the main checkout, typed into as a
// person would.
const lead = async (p, mode = "bypass") => {
  const since = records.length;
  const args = [...(mode === "auto" ? ["--permission-mode", "auto"] : ["--dangerously-skip-permissions"]), "--model", "fixture-model"];
  const child = spawn("script", ["-qfec", [launcher, ...args].join(" "), "/dev/null"],
    { cwd: fixture, env: { ...env, TERM: "xterm-256color", COLUMNS: "120", LINES: "40" }, stdio: ["pipe", "pipe", "ignore"] });
  const client = { p, child, exited: false, output: "" };
  sessions[p] = client;
  child.stdout.on("data", (chunk) => { client.output = (client.output + stripAnsi(String(chunk))).slice(-100000); });
  child.on("exit", () => { client.exited = true; });
  client.session = (await waitFor(() => records.slice(since).find((record) => record.kind === "hook" && record.event === "SessionStart"), `${p} SessionStart`)).payload.session_id;
  trace("client", { scenario: p, session: client.session, mode });
  await delay(3000);
  client.type = async (text) => { child.stdin.write(text); await delay(400); child.stdin.write("\r"); };
  client.turn = async (label, steps) => {
    turns[label] = [steps];
    const from = records.length;
    trace("prompt", { scenario: p, label });
    await client.type(`SPIKE:${label}`);
    await waitFor(() => records.slice(from).find((record) => record.kind === "hook" && record.event === "Stop" && record.payload.session_id === client.session), `${label} Stop`, 90000);
  };
  return client;
};
// The sub-agent the fixture model started under `label`, by the start hook the
// label's first model request follows; labels start one at a time.
const started = async (since, label, nth = 0) => {
  const start = await waitFor(() => records.slice(since).filter((record) => record.kind === "hook" && record.event === "SubagentStart")[nth], `${label} SubagentStart`);
  trace("agent", { label, agent: start.payload.agent_id });
  return start.payload.agent_id;
};
const stops = (agent) => hooks("SubagentStop", agent).length;
const stopped = async (agent, count, label) => { await waitFor(() => stops(agent) >= count, `${label} SubagentStop ${count}`); await delay(1500); };
const closed = async (client) => {
  const since = records.length;
  await client.type("/exit");
  await delay(1500);
  if (!client.exited) client.child.stdin.write("\r");
  await settle(() => client.exited, `${client.p} exit`, 15000);
  trace("closed", { scenario: client.p, ended: records.slice(since).some((record) => record.kind === "hook" && record.event === "SessionEnd") });
};

const scenarios = {
  // The control: a sub-agent whose turn ends with nothing left running.
  final: async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-worker`] = [[held(`${p}-work`, `${p}-1`)]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await waitFor(() => command(`${p}-work`), `${p}-work start`);
    probe(p, "working", [`${p}-work`]);
    open(`${p}-1`);
    await stopped(worker, 1, p);
    probe(p, "stopped", [`${p}-work`]);
    await closed(client);
  },
  // A sub-agent waits on its own background command, resumes when it ends, and
  // then stops for good.
  shell: async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-worker`] = [[backgrounded(`${p}-bg`, `${p}-1`, worktreeA)], [held(`${p}-after`, `${p}-2`)]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await stopped(worker, 1, p);
    probe(p, "waiting", [`${p}-bg`]);
    // Long enough for a hook that only lags the stop, before the work ends.
    await delay(5000);
    open(`${p}-1`);
    await waitFor(() => command(`${p}-after`), `${p}-after start`);
    await delay(1500);
    probe(p, "resumed", [`${p}-bg`, `${p}-after`]);
    open(`${p}-2`);
    await stopped(worker, 2, p);
    probe(p, "stopped", [`${p}-bg`, `${p}-after`]);
    await closed(client);
  },
  // The same, waiting on a sub-agent of its own.
  nested: async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-reviewer`] = [[held(`${p}-review`, `${p}-1`)]];
    turns[`${p}-worker`] = [[delegate(`${p}-reviewer`)], [held(`${p}-after`, `${p}-2`)]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    const reviewer = await started(since, `${p}-reviewer`, 1);
    await waitFor(() => command(`${p}-review`), `${p}-review start`);
    await stopped(worker, 1, p);
    probe(p, "waiting", [`${p}-review`]);
    await delay(5000);
    open(`${p}-1`);
    await stopped(reviewer, 1, p);
    await waitFor(() => command(`${p}-after`), `${p}-after start`);
    await delay(1500);
    probe(p, "resumed", [`${p}-review`, `${p}-after`]);
    open(`${p}-2`);
    await stopped(worker, 2, p);
    probe(p, "stopped", [`${p}-after`]);
    await closed(client);
  },
  // One sub-agent waits on its own command, a second finishes for good, and
  // the Lead has a command of its own: whose work does a stop report?
  siblings: async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-waiter`] = [[backgrounded(`${p}-waiter-bg`, `${p}-1`)]];
    turns[`${p}-finisher`] = [[held(`${p}-finisher-work`, `${p}-2`)]];
    await client.turn(`${p}-lead`, [backgrounded(`${p}-lead-bg`, `${p}-3`), delegate(`${p}-waiter`)]);
    const waiter = await started(since, `${p}-waiter`);
    await stopped(waiter, 1, `${p}-waiter`);
    const later = records.length;
    await client.turn(`${p}-lead-again`, [delegate(`${p}-finisher`)]);
    const finisher = await started(later, `${p}-finisher`);
    await waitFor(() => command(`${p}-finisher-work`), `${p}-finisher-work start`);
    open(`${p}-2`);
    await stopped(finisher, 1, `${p}-finisher`);
    probe(p, "finisher-stopped", [`${p}-lead-bg`, `${p}-waiter-bg`]);
    open(`${p}-1`);
    await stopped(waiter, 2, `${p}-waiter`);
    probe(p, "waiter-stopped", [`${p}-lead-bg`, `${p}-waiter-bg`]);
    open(`${p}-3`);
    await delay(3000);
    await closed(client);
  },
  // A waiting sub-agent whose session stops it.
  "task-stop": async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-worker`] = [[backgrounded(`${p}-bg`, `${p}-1`)]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await stopped(worker, 1, p);
    await client.turn(`${p}-lead-stop`, [{ tool: "TaskStop", input: { task_id: worker } }]);
    await delay(3000);
    probe(p, "task-stopped", [`${p}-bg`]);
    open(`${p}-1`);
    await settle(() => stops(worker) >= 2, `${p} second SubagentStop`, 15000);
    probe(p, "released", [`${p}-bg`]);
    await closed(client);
  },
  // A waiting sub-agent whose command is killed from outside.
  killed: async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-worker`] = [[backgrounded(`${p}-bg`, `${p}-1`)]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await stopped(worker, 1, p);
    trace("kill", { scenario: p, label: `${p}-bg` });
    process.kill(command(`${p}-bg`).pid, "SIGKILL");
    await settle(() => stops(worker) >= 2, `${p} second SubagentStop`, 15000);
    probe(p, "killed", [`${p}-bg`]);
    await closed(client);
  },
  // A foreground command that outlives its timeout, which Claude Code may move
  // to the background without the call having asked for it.
  timeout: async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-worker`] = [[held(`${p}-bg`, `${p}-1`, { timeout: 3000 })]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await stopped(worker, 1, p);
    probe(p, "waiting", [`${p}-bg`]);
    open(`${p}-1`);
    await settle(() => stops(worker) >= 2, `${p} second SubagentStop`, 15000);
    probe(p, "released", [`${p}-bg`]);
    await closed(client);
  },
  // A sub-agent that waits on a Monitor of its own.
  monitor: async (p) => {
    const client = await lead(p);
    const since = records.length;
    turns[`${p}-worker`] = [[{ tool: "Monitor", input: { command: `${process.execPath} ${commandScript} ${p}-bg wait ${p}-1`, description: "Fixture monitor", timeout_ms: 300000, persistent: false } }]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await stopped(worker, 1, p);
    probe(p, "waiting", [`${p}-bg`]);
    open(`${p}-1`);
    await settle(() => stops(worker) >= 2, `${p} second SubagentStop`, 15000);
    probe(p, "released", [`${p}-bg`]);
    await closed(client);
  },
  // Auto mode, where a sub-agent hands its report back with a tool: after its
  // background command ends, and while the command still runs.
  handback: async (p) => {
    const client = await lead(p, "auto");
    const since = records.length;
    turns[`${p}-worker`] = [[backgrounded(`${p}-bg`, `${p}-1`)], [handback]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await stopped(worker, 1, p);
    await delay(5000);
    probe(p, "waiting", [`${p}-bg`]);
    const before = stops(worker);
    open(`${p}-1`);
    await stopped(worker, before + 1, p);
    await delay(3000);
    probe(p, "handed-back", [`${p}-bg`]);
    await closed(client);
  },
  "handback-early": async (p) => {
    const client = await lead(p, "auto");
    const since = records.length;
    turns[`${p}-worker`] = [[backgrounded(`${p}-bg`, `${p}-1`), handback]];
    await client.turn(`${p}-lead`, [delegate(`${p}-worker`)]);
    const worker = await started(since, `${p}-worker`);
    await stopped(worker, 1, p);
    await delay(5000);
    probe(p, "handed-back", [`${p}-bg`]);
    open(`${p}-1`);
    await settle(() => stops(worker) >= 2, `${p} second SubagentStop`, 15000);
    probe(p, "released", [`${p}-bg`]);
    await closed(client);
  },
};

const sha = (file) => createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex");
const sources = ["scripts/experiments/claude-466/ancestry.mjs", "scripts/experiments/claude-466/command.mjs",
  ...["hook.mjs", "run.mjs"].map((name) => `scripts/experiments/claude-472/${name}`),
  ...["sessions/harnesses.py", "sessions/hook_publish.py", "sessions/hook_records.py", "sessions/hook_scan.py", "sessions/integrate/registry.py", "repository/cleanup/obstacles.py"].map((name) => `src/dashpot/${name}`)];
try {
  trace("environment", { version, platform: os.platform(), node: process.version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"),
    flags: Object.fromEntries(Object.entries(env).filter(([key]) => /^(DISABLE|CLAUDE_CODE)_/.test(key))),
    subscriptions: integration, observed, launches, dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    sourceSHA256: Object.fromEntries(sources.map((file) => [file, sha(file)])) });
  for (const [name, run] of Object.entries(scenarios)) {
    if (selected && !selected.has(name)) continue;
    trace("scenario", { name });
    try {
      await run(name);
      const missed = records.filter((record) => record.kind === "model.request" && record.unavailable && record.label?.startsWith(`${name}-`));
      assert(!missed.length, `a tool the scenario calls was unavailable: ${missed.map((record) => record.unavailable).join(", ")}`);
      trace("scenario.end", { name, ok: true });
    } catch (error) {
      process.exitCode = 1;
      trace("scenario.end", { name, ok: false, error: String(error?.stack ?? error).slice(0, 600) });
      writeFileSync(path.join(root, `screen-${name}.txt`), sessions[name]?.output ?? "");
      console.log(`Scenario ${name} failed: ${error}`);
    }
    for (const entry of fixtureProcesses()) { trace("scenario.kill", { scenario: name, pid: entry.pid, comm: entry.comm }); try { process.kill(entry.pid, "SIGKILL"); } catch {} }
    await delay(1000);
  }
  trace("complete");
} finally {
  for (const entry of fixtureProcesses()) try { process.kill(entry.pid, "SIGKILL"); } catch {}
  await delay(500);
  trace("cleanup.remaining", { pids: fixtureProcesses().map((entry) => entry.pid) });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  writeFileSync(path.join(root, "done"), "");
  console.log(`${process.exitCode ? "Ended with failures" : "Complete"}. Metadata trace: ${tracePath}`);
}
