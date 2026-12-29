// Headless-exit experiment for Issue #518: whether a `claude -p` client
// publishes `SessionEnd` when it exits, by output mode and by what its session
// still has running, and what Dashpot keeps of the session and of a bound
// Agent Run afterwards. Drives a pinned Claude Code binary against a loopback
// Messages API fixture with an isolated configuration directory. Every hook
// event goes to this checkout's real Claude Code publisher, subscribed exactly
// as `dashpot integrate claude-code` subscribes it, its timeout included.
//
// A hook the client's exit kills looks like one never invoked, so each hook
// leaves two records: a mark the hook's shell writes as its first act, and the
// wrapper's record once the publisher has answered. The trace is metadata
// only; the verifier checks it against the claims.
//
// Usage: node run.mjs <absolute claude binary> <version> [scenario ...]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, symlinkSync, writeFileSync } from "node:fs";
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
const [binary, expectedVersion, ...chosen] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary) && expectedVersion, "Pass the absolute path to the Claude Code binary and its version");

// A Claude Code session above the runner would be the host Dashpot finds for
// any fixture process it does not recognise, so refuse to start below one.
const above = ancestry(process.ppid, 64, 1);
const host = above.find((entry) => entry.comm === "claude" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every Claude Code session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);

const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-518-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const sibling = path.join(root, "sibling");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const retained = (text) => text.replaceAll(root, "$ROOT").replaceAll(tmpParent, "$TMPDIR").replaceAll(tmpParent.replace(/[^A-Za-z0-9]/g, "-"), "$TMPDIR").replaceAll(here, "$EXPERIMENT")
  .replaceAll(shared, "$SHARED").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const dashpot = path.join(checkout, ".venv", "bin", "dashpot");
const publisher = path.join(checkout, ".venv", "bin", "dashpot-claude-code-hook");
const python = path.join(checkout, ".venv", "bin", "python");

// Clients start through a launcher named `claude`, as a person's do.
const launcherDirectory = path.join(root, "bin");
mkdirSync(launcherDirectory);
symlinkSync(binary, path.join(launcherDirectory, "claude"));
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
  TERM: "dumb",
  SPIKE_STOP_PID: String(process.pid),
  SPIKE_DASHPOT: dashpot,
  SPIKE_PUBLISHER: publisher,
  SPIKE_MARKS: path.join(root, "marks.txt"),
  SPIKE_HOOKS: path.join(root, "hooks.jsonl"),
};
for (const dir of [fixture, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);

// A disposable Dashpot Project with one Issue and one linked Worktree, where
// every session runs, since only a linked Worktree has a Cleanup to block.
mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"), { recursive: true });
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
const front = { id: "I_fixture_1", number: 1, reference: "issue-1", state: "open", stateReason: null, labels: [], assignees: [], author: "fixture",
  relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null,
  createdAt: "2026-10-01T00:00:00Z", updatedAt: "2026-10-01T00:00:00Z", closedAt: null };
writeFileSync(path.join(fixture, "issues", "issue-1.md"), `---\n${JSON.stringify(front)}\n---\n# Fixture Issue 1\n\nBody.\n`);
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "sibling", sibling);

// The fixture model: the latest `SPIKE:<label>` text selects the tool calls
// the turn makes one after the other, and the turn ends once each has a result.
// The label `fail` has its request answered with HTTP 400 instead.
const command = path.join(shared, "command.mjs");
// Longer than the 5 s for which 2.1.289 let a background command go on.
const LEFT = 9000;
const HOLD = 60000;
const bash = (command, background = false) => ({ tool: "Bash", input: { command, description: "Fixture step", timeout: 120000, ...(background ? { run_in_background: true } : {}) } });
const hold = (ms, background) => bash(`node ${command} hold ${ms}`, background);
const delegate = { tool: "Agent", input: { description: "Fixture sub-agent", prompt: "SPIKE:hold", subagent_type: "general-purpose", run_in_background: true } };
const start = bash(`${dashpot} work start issue-1`);
const stop = bash(`${dashpot} work stop`);
const sequences = {
  idle: [],
  fail: [],
  background: [hold(LEFT, true)],
  delegate: [delegate],
  hold: [hold(HOLD, false)],
  "bound-idle": [start],
  "bound-hold": [start, hold(HOLD, false)],
  "stop-hold": [stop, hold(HOLD, false)],
};
let holding = false;
const body = async (req) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
};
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
// Where `command.mjs` says that its hold began or ended.
const sink = await listen(async (req, res) => {
  const { label, phase } = await body(req);
  if (phase === "start") holding = true;
  trace("command", { label, phase });
  res.end("{}");
});
env.SPIKE_SINK = sink.url;
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/messages")) {
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "not_found_error", message: "fixture" } }));
    return;
  }
  const messages = payload.messages ?? [];
  let label = null;
  let latest = -1;
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    const parts = typeof message.content === "string" ? [{ type: "text", text: message.content }] : message.content ?? [];
    for (const part of parts) {
      if (part.type !== "text") continue;
      const match = part.text?.includes("<task-notification>") ? [null, "notified"] : part.text?.match(/SPIKE:([a-z0-9-]+)/);
      if (match) { label = match[1]; latest = index; }
    }
  });
  const later = messages.slice(latest + 1).flatMap((message) => Array.isArray(message.content) ? message.content : []);
  const results = later.filter((part) => part.type === "tool_result");
  const planned = sequences[label]?.[results.length];
  const step = payload.tools?.some((tool) => tool.name === planned?.tool) ? planned : undefined;
  const outcome = results.at(-1);
  const text = outcome && (typeof outcome.content === "string" ? outcome.content : outcome.content?.map((part) => part.text ?? "").join(" ") ?? "");
  trace("model.request", { label, step: results.length, tool: step?.tool ?? null, offered: planned ? Boolean(step) : undefined, outcome: outcome && { isError: outcome.is_error ?? null, text: /^(started|stopped) work/.test(text) ? text : undefined } });
  if (label === "fail") {
    res.writeHead(400, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "fixture failure" } }));
    return;
  }
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  if (!payload.stream) {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ...message, content: [{ type: "text", text: "Fixture complete." }], stop_reason: "end_turn", usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  sse("content_block_start", { index: 0, content_block: step ? { type: "tool_use", id: `toolu_${records.length}`, name: step.tool, input: {} } : { type: "text", text: "" } });
  sse("content_block_delta", { index: 0, delta: step ? { type: "input_json_delta", partial_json: JSON.stringify(step.input) } : { type: "text_delta", text: "Fixture complete." } });
  sse("content_block_stop", { index: 0 });
  sse("message_delta", { delta: { stop_reason: step ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

// Subscribe the hooks exactly as `dashpot integrate claude-code` does, read
// from this checkout's integration, with the wrapper in place of the
// publisher. The hook's shell first writes a mark: the subscribed event, the
// shell's pid, which the wrapper's record repeats, and the time.
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events, 'timeout': c.hook_timeout}))"], { encoding: "utf8" }));
const subscribed = (event) => ({ type: "command", timeout: integration.timeout,
  command: `echo "${event} $$ $(date +%s%3N)" >> "$SPIKE_MARKS"; ${process.execPath} ${path.join(here, "hook.mjs")} $$` });
const subscriptions = {};
for (const event of integration.events) (subscriptions[event] ??= []).push({ hooks: [subscribed(event)] });
for (const [event, matcher] of integration.matched) (subscriptions[event] ??= []).push({ matcher, hooks: [subscribed(event)] });
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ hooks: subscriptions }, null, 2));
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({
  hasCompletedOnboarding: true, bypassPermissionsModeAccepted: true,
  customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
  projects: Object.fromEntries([fixture, sibling].map((directory) => [directory, { hasTrustDialogAccepted: true, allowedTools: [] }])),
}, null, 2));

const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const sources = [...["ancestry.mjs", "command.mjs"].map((name) => `scripts/experiments/claude-162/${name}`),
  ...["hook.mjs", "run.mjs", "verify.mjs"].map((name) => `scripts/experiments/claude-518/${name}`),
  ...["hook.py", "sessions/agent_runs.py", "sessions/harnesses.py", "sessions/hook_publish.py", "sessions/hook_records.py", "sessions/hook_scan.py", "sessions/liveness.py",
    "sessions/orphaned_runs.py", "sessions/work.py", "sessions/work_reconciliation.py", "sessions/work_store.py", "sessions/integrate/registry.py", "repository/cleanup/obstacles.py"].map((name) => path.join("src", "dashpot", name))];
trace("environment", {
  version, platform: os.platform(), node: process.version, binarySHA256: sha(binary),
  dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
  left: LEFT, hold: HOLD,
  flags: Object.fromEntries(Object.entries(env).filter(([key]) => /^(DISABLE|CLAUDE_CODE)_/.test(key))),
  subscriptions: integration, sourceSHA256: Object.fromEntries(sources.map((file) => [file, sha(path.join(checkout, file))])),
});

const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = predicate(); if (found) return found; await delay(50); }
  throw new Error(`Timed out: ${label}`);
};
const lines = (file) => existsSync(file) ? readFileSync(file, "utf8").trim().split("\n").filter(Boolean) : [];
const marks = () => lines(env.SPIKE_MARKS).map((line) => { const [event, pid, at] = line.split(" "); return { event, pid, at: Number(at) }; });
const wrapped = () => lines(env.SPIKE_HOOKS).map((line) => JSON.parse(line));

// The records each store of the linked Worktree holds, as files: the session's
// hook record and the Agent Run.
const stored = () => {
  const read = (name) => {
    const store = path.join(sibling, ".dashpot", "state", name);
    return (existsSync(store) ? readdirSync(store) : []).filter((file) => file.endsWith(".json")).map((file) => JSON.parse(readFileSync(path.join(store, file), "utf8")));
  };
  return {
    sessions: read("sessions").map(({ sessionId, state, event }) => ({ sessionId, state, event })),
    work: read("work").map(({ sessionId, issueReference, startedAt, sessionProcess }) => ({ sessionId, issueReference, startedAt, pid: sessionProcess?.pid })),
  };
};
const cli = (cwd, ...args) => {
  const { status, stdout, stderr } = spawnSync(dashpot, args, { cwd, env, encoding: "utf8", timeout: 60000 });
  return { status, stdout, stderr };
};
// What each reader says of the exited session, with the stores before the
// first of them, after `work show` and Cleanup's check, and after observation.
const observe = (label) => {
  const before = stored();
  const show = cli(sibling, "work", "show");
  const cleanup = JSON.parse(cli(fixture, "worktree", "check", sibling, "--json").stdout);
  const checkedStores = stored();
  const snapshot = JSON.parse(cli(fixture, "--json").stdout);
  return trace("observation", { label, before, show, removable: cleanup.removable, obstacles: cleanup.obstacles, checked: checkedStores,
    runs: snapshot.agentRuns.map(({ processOrSession, state, orphaned, startedAt }) => ({ session: processOrSession, state, orphaned, startedAt })), after: stored() });
};
// Every process whose environment names the fixture's configuration, so the
// operator's own Claude Code sessions are never observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`CLAUDE_CONFIG_DIR=${root}`) ? [describe(Number(name))] : []; } catch { return []; }
});

const modes = {
  text: [],
  json: ["--output-format", "json"],
  "stream-json": ["--output-format", "stream-json", "--verbose"],
  // The SDK's shape: prompts on stdin, which the client closes once answered.
  "stream-input": ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"],
};
// One headless client, from its start to its exit, with its hooks.
const client = async (scenario, mode, label, { signal = null, resume = null, slowEnd = 0, ceiling = null } = {}) => {
  const seen = [marks().length, wrapped().length];
  holding = false;
  const input = mode === "stream-input";
  const args = ["-p", ...(input ? [] : [`SPIKE:${label}`]), ...modes[mode], ...(resume ? ["--resume", resume] : []), "--dangerously-skip-permissions", "--model", "fixture-model"];
  const child = spawn(launcher, args, { cwd: sibling, env: { ...env, SPIKE_SLOW_END: String(slowEnd), ...(ceiling === null ? {} : { CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS: String(ceiling) }) }, stdio: [input ? "pipe" : "ignore", "pipe", "pipe"] });
  const spawnedAt = Date.now();
  let output = "";
  let errors = "";
  let resultAt = null;
  child.stdout.on("data", (chunk) => {
    output += chunk;
    if (resultAt === null && (!input || output.includes('"type":"result"'))) { resultAt = Date.now(); if (input) child.stdin.end(); }
  });
  child.stderr.on("data", (chunk) => { errors += chunk; });
  if (input) child.stdin.write(JSON.stringify({ type: "user", message: { role: "user", content: [{ type: "text", text: `SPIKE:${label}` }] } }) + "\n");
  const exited = once(child, "exit").then(([status, by]) => ({ status, signal: by, at: Date.now() }));
  let signalledAt = null;
  if (signal) {
    await waitFor(() => holding, `${scenario} hold`);
    if (label === "background") await waitFor(() => wrapped().slice(seen[1]).some((hook) => hook.event === "Stop"), `${scenario} Stop`);
    await delay(500);
    signalledAt = Date.now();
    child.kill(signal);
  }
  const timer = setTimeout(() => child.kill("SIGKILL"), 90000);
  const exit = await exited;
  clearTimeout(timer);
  // A hook the client left running would still finish; one it killed cannot.
  await delay(2000 + slowEnd);
  // A client killed outright leaves the command it ran. Record what Cleanup
  // says of the Worktree meanwhile, then end the command, so that what is
  // observed next is what the session alone leaves.
  const left = fixtureProcesses();
  const leftObstacles = left.length ? JSON.parse(cli(fixture, "worktree", "check", sibling, "--json").stdout).obstacles : undefined;
  for (const entry of left) { try { process.kill(entry.pid, "SIGKILL"); } catch {} }
  if (left.length) await delay(300);
  return trace("client", { scenario, mode, work: label, args: args.filter((arg) => arg !== resume), pid: child.pid, resumed: resume ?? undefined, slowEnd: slowEnd || undefined, ceiling: ceiling ?? undefined, sent: signal ?? undefined, spawnedAt, signalledAt: signalledAt ?? undefined,
    // When the client printed its answer, or first printed anything.
    resultAt, exit, left: left.map(({ pid, comm }) => ({ pid, comm })), leftObstacles, stderr: errors.slice(0, 400), marks: marks().slice(seen[0]), hooks: wrapped().slice(seen[1]) });
};
const sessionOf = (record) => record.hooks[0].payload.session_id;
const scenario = async (name, repeats, run) => {
  if (chosen.length && !chosen.some((prefix) => name.startsWith(prefix))) return;
  for (let repeat = 1; repeat <= repeats; repeat += 1) {
    trace("scenario", { scenario: name, repeat });
    try { await run(name); trace("scenario.end", { scenario: name, repeat }); } catch (error) {
      trace("scenario.failed", { scenario: name, repeat, error: String(error).replaceAll("\n", " ").slice(0, 300) });
    }
  }
};

const REPEATS = 10;
const FEW = 3;
try {
  // What each mode publishes as it exits: with nothing left running, with a
  // background command its last turn started still running, and after a turn an
  // API error ended.
  for (const mode of Object.keys(modes)) {
    const repeats = mode === "text" || mode === "stream-json" ? REPEATS : FEW;
    for (const [work, count] of [["idle", repeats], ["background", repeats], ["fail", FEW]]) {
      await scenario(`${work}/${mode}`, count, async (name) => { await client(name, mode, work); observe(name); });
    }
  }
  for (const mode of ["text", "stream-json"]) {
    // A client that stops waiting for its background sub-agent, after 2 s
    // rather than the 10 minutes it waits by default.
    await scenario(`capped/${mode}`, FEW, async (name) => { await client(name, mode, "delegate", { ceiling: 2000 }); observe(name); });
    // A `SessionEnd` hook that takes 3 s: whether the client waits for it.
    await scenario(`slow-end/${mode}`, FEW, async (name) => { await client(name, mode, "idle", { slowEnd: 3000 }); observe(name); });
    // Issue work bound and never stopped, by a client that exits on its own.
    await scenario(`bound-idle/${mode}`, FEW, async (name) => { await client(name, mode, "bound-idle"); observe(name); });
    // The same by a client a signal ends while a command of its turn runs.
    for (const signal of ["SIGINT", "SIGTERM"]) {
      await scenario(`bound-${signal}/${mode}`, FEW, async (name) => { await client(name, mode, "bound-hold", { signal }); observe(name); });
    }
    // An unbound client killed outright in its turn, and one killed once its
    // turn has stopped, while it waits for its background command.
    await scenario(`killed-running/${mode}`, FEW, async (name) => { await client(name, mode, "hold", { signal: "SIGKILL" }); observe(name); });
    await scenario(`killed-waiting/${mode}`, FEW, async (name) => { await client(name, mode, "background", { signal: "SIGKILL" }); observe(name); });
    // The run SIGKILL orphans, which a person then stops with the command
    // Cleanup's blocker gives.
    await scenario(`killed-stop/${mode}`, FEW, async (name) => {
      await client(name, mode, "bound-hold", { signal: "SIGKILL" });
      const { obstacles } = observe(name);
      const given = obstacles.find((obstacle) => obstacle.kind === "agent-run").command;
      trace("stop", { scenario: name, given, ...cli(sibling, ...given.split(" && dashpot ")[1].split(" ")) });
      observe(name);
    });
    // The run a resumed session continues, and ends as it exits.
    await scenario(`killed-resume/${mode}`, FEW, async (name) => {
      const killed = await client(name, mode, "bound-hold", { signal: "SIGKILL" });
      observe(name);
      await client(name, mode, "idle", { resume: sessionOf(killed) });
      observe(name);
    });
    // The run a resumed session continues and is killed with again, and the one
    // a third resumption stops itself before it too is killed.
    await scenario(`killed-again/${mode}`, FEW, async (name) => {
      const killed = await client(name, mode, "bound-hold", { signal: "SIGKILL" });
      observe(name);
      await client(name, mode, "hold", { resume: sessionOf(killed), signal: "SIGKILL" });
      observe(name);
      await client(name, mode, "stop-hold", { resume: sessionOf(killed), signal: "SIGKILL" });
      observe(name);
    });
  }
  trace("complete");
} finally {
  // Leave nothing of the isolated clients behind.
  await delay(1000);
  for (const entry of fixtureProcesses()) {
    trace("cleanup.kill", { pid: entry.pid, comm: entry.comm });
    try { process.kill(entry.pid, "SIGKILL"); } catch {}
  }
  await delay(500);
  trace("cleanup.remaining", { pids: fixtureProcesses().map((entry) => entry.pid) });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  console.log(`Metadata trace: ${tracePath}`);
}
