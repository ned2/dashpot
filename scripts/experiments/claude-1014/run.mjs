// The Issue #1014 run, Claude Code's half: whether a session whose process is
// gone is told, once it is resumed at another Worktree than its Agent Run's,
// that the run is orphaned, and whether a background session whose process was
// replaced, which continues its run by itself, is told nothing. It drives a
// pinned Claude Code against a loopback Messages API fixture, with an isolated
// configuration, its updater off and no login. Every hook event goes to this
// checkout's real publisher, subscribed as `dashpot integrate claude-code`
// subscribes it, save for the `PreToolUse` check, which publishes nothing.
//
// - `elsewhere` binds Issue 1 at Worktree `a`, is killed, and is resumed at
//   `b`. It takes two turns, is killed and resumed at `b` again, and then runs
//   the command the message names.
// - `unbound` holds no Issue, is killed, and is resumed at `b`.
// - `background` is dispatched with `--bg` from the main checkout, binds
//   Issue 2, enters Worktree `c`, and its process is killed. The supervisor
//   replaces it, and two turns are typed into it through `claude attach`.
//
//   env -i PATH="$PATH" TMPDIR=<private dir> setsid -f node run.mjs <absolute claude binary> > log 2>&1
//   node verify.mjs <trace.jsonl> [--strict]
// The run is done when it prints the trace's path.
import { refuseInsideHarness } from "../start-guard.mjs";
refuseInsideHarness();

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Claude Code binary");
const parent = os.tmpdir();
assert(parent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");

const root = mkdtempSync(path.join(parent, "dp-cc-1014-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const tree = (name) => path.join(root, "repository.worktrees", name);
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const sessions = {};
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sha256 = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const scrubbed = [[root, "$ROOT"], [parent, "$TMPDIR"], [checkout, "$CHECKOUT"], [os.homedir(), "$HOME"]]
  .flatMap(([value, name]) => [[value, name], [value.replace(/[^A-Za-z0-9]/g, "-"), `${name}-SLUG`]]);
const clean = (text) => [...Object.entries(sessions).map(([name, id]) => [id, `<${name}>`]), ...scrubbed].reduce((kept, [value, name]) => kept.replaceAll(value, name), text);
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, clean(JSON.stringify(record)) + "\n");
  return record;
};
const waitFor = async (predicate, label, timeout = 90000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

const installed = (name) => path.join(checkout, ".venv", "bin", name);
const dashpot = installed("dashpot");
const python = installed("python");
const bin = path.join(root, "bin");
mkdirSync(bin);
// Named as a person's launcher is, which is how Dashpot recognises the host.
const launcher = path.join(bin, "claude");
symlinkSync(binary, launcher);
symlinkSync(dashpot, path.join(bin, "dashpot"));
const env = { PATH: `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`, TERM: "dumb", ANTHROPIC_API_KEY: "fixture-unused", DISABLE_AUTOUPDATER: "1", DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1", DISABLE_BUG_COMMAND: "1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1", CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1", SPIKE_PUBLISHER: installed("dashpot-claude-code-hook") };
for (const [variable, directory] of Object.entries({ HOME: "home", XDG_CONFIG_HOME: "config", XDG_DATA_HOME: "data", XDG_CACHE_HOME: "cache", XDG_STATE_HOME: "state", TMPDIR: "tmp", CLAUDE_CONFIG_DIR: "claude", DASHPOT_STATE_DIR: "dashpot-state" })) {
  env[variable] = path.join(root, directory);
  mkdirSync(env[variable]);
}
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, "2.1.358 (Claude Code)", `unexpected Claude Code version: ${version}`);

// A Dashpot Project with Local Issues, and three linked Worktrees.
mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"));
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
for (const number of [1, 2]) {
  const front = { id: `I_fixture_${number}`, number, reference: `issue-${number}`, state: "open", stateReason: null, labels: [], assignees: [], author: "fixture",
    relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null, createdAt: "2026-12-01T00:00:00Z", updatedAt: "2026-12-01T00:00:00Z", closedAt: null };
  writeFileSync(path.join(fixture, "issues", `issue-${number}.md`), `---\n${JSON.stringify(front)}\n---\n# Title of fixture Issue ${number}\n\nBody.\n`);
}
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "-q", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Disposable fixture");
for (const name of ["a", "b", "c"]) git("worktree", "add", "-q", "-b", name, tree(name));

const listen = async (handler) => {
  const server = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    try { await handler(req, res, raw ? JSON.parse(raw) : {}); } catch (error) { trace("server.error", { error: String(error?.stack ?? error) }); res.end(); }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return { server, url: `http://127.0.0.1:${server.address().port}` };
};
const sink = await listen((_, res, body) => { trace("hook", body); res.end("{}"); });
env.SPIKE_SINK = sink.url;

// The fixture model: the `SPIKE:<label>` that opens the latest prompt selects
// a sequence of tool calls, and the turn ends once each has a result. A tool
// Claude Code defers is first loaded with ToolSearch, which is no step.
// RECOVER stands for the command the latest message from Dashpot names.
const RECOVER = Symbol("recover");
const bash = (command) => ({ tool: "Bash", input: { command, description: "Fixture step" } });
const show = bash("dashpot work show");
const sequences = {
  "elsewhere-bind": [bash("dashpot work start issue-1")],
  "elsewhere-recover": [RECOVER, show],
  "background-bind": [bash("dashpot work start issue-2"), { tool: "EnterWorktree", input: { path: tree("c") } }, show],
  "background-first": [show],
};
const parts = (message) => typeof message.content === "string" ? [message.content] : (message.content ?? []).filter((item) => item.type === "text").map((item) => item.text ?? "");
const uses = (messages, type) => messages.flatMap((message) => Array.isArray(message.content) ? message.content.filter((item) => item.type === type) : []);
const model = await listen((req, res, payload) => {
  if (!req.url.includes("/messages")) { res.writeHead(404); res.end("{}"); return; }
  const messages = payload.messages ?? [];
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  const labelOf = (message) => message.role === "user" ? parts(message).join("\n").match(/SPIKE:([a-z-]+)/)?.[1] : undefined;
  const anchor = messages.findLastIndex(labelOf);
  const label = anchor >= 0 && tools.length ? labelOf(messages[anchor]) : null;
  const since = messages.slice(anchor + 1);
  const searches = uses(since, "tool_use").filter((use) => use.name === "ToolSearch");
  const results = uses(since, "tool_result").filter((result) => !searches.some((use) => use.id === result.tool_use_id));
  // Every message from Dashpot, and where it is beside the prompt.
  const notices = messages.flatMap((message, index) => message.role === "assistant" ? [] : parts(message).filter((part) => /Dashpot: /.test(part)).map((text) => ({ role: message.role, after: index - anchor, text })));
  const planned = sequences[label]?.[results.length];
  const command = notices.at(-1)?.text.match(/run '(dashpot work start [^']+)'/)?.[1];
  const step = planned === RECOVER ? command && bash(command) : planned;
  const load = step && !tools.includes(step.tool) && !searches.length ? { tool: "ToolSearch", input: { query: `select:${step.tool}`, max_results: 1 } } : null;
  const call = load ?? step;
  if (label) trace("model.request", { label, step: results.length, notices, call: call ?? null, missing: planned && !step ? true : undefined,
    results: results.map((result) => (typeof result.content === "string" ? result.content : parts(result).join("\n")).slice(0, 400)) });
  const block = call ? { type: "tool_use", id: `toolu_${records.length}`, name: call.tool, input: call.input } : { type: "text", text: "Fixture complete." };
  const usage = { input_tokens: 10, output_tokens: 4 };
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture" };
  const stopped = { stop_reason: call ? "tool_use" : "end_turn", stop_sequence: null };
  if (!payload.stream) { res.writeHead(200, { "content-type": "application/json" }); res.end(JSON.stringify({ ...message, content: [block], ...stopped, usage })); return; }
  res.writeHead(200, { "content-type": "text/event-stream" });
  const send = (type, fields = {}) => res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...fields })}\n\n`);
  send("message_start", { message: { ...message, content: [], stop_reason: null, stop_sequence: null, usage } });
  send("content_block_start", { index: 0, content_block: call ? { ...block, input: {} } : { type: "text", text: "" } });
  send("content_block_delta", { index: 0, delta: call ? { type: "input_json_delta", partial_json: JSON.stringify(call.input) } : { type: "text_delta", text: block.text } });
  send("content_block_stop", { index: 0 });
  send("message_delta", { delta: stopped, usage });
  send("message_stop");
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

// Dashpot's own subscriptions, with the reporting hook where the publisher is
// bound. The settings name the loopback gateway too, which a worker the
// supervisor replaces would otherwise lack.
const integration = JSON.parse(execFileSync(python, ["-c", "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events}))"], { encoding: "utf8" }));
const handler = { type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: 30 };
const subscriptions = {};
for (const event of integration.events) (subscriptions[event] ??= []).push({ hooks: [handler] });
for (const [event, matcher] of integration.matched) (subscriptions[event] ??= []).push({ matcher, hooks: [handler] });
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ env: { ANTHROPIC_BASE_URL: model.url }, hooks: subscriptions }));
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({ hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
  customApiKeyResponses: { approved: ["fixture-unused"], rejected: [] }, projects: Object.fromEntries([fixture, tree("a"), tree("b"), tree("c")].map((directory) => [directory, { hasTrustDialogAccepted: true, allowedTools: [] }])) }));

// --- Sessions --------------------------------------------------------------------
const common = ["--dangerously-skip-permissions", "--model", "fixture-model"];
const hooksOf = (name, event) => records.filter((record) => record.kind === "hook" && record.event === event && record.payload.session_id === sessions[name] && !record.payload.agent_id);
// A headless client taking its turns as stream-json, so one process has several.
const client = (name, directory, ...args) => {
  const child = spawn(launcher, ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", ...common, ...args], { cwd: directory, env, stdio: ["pipe", "pipe", "pipe"] });
  trace("client.start", { session: name, directory, resumes: args.includes("--resume"), pid: child.pid });
  let ended = 0;
  let output = "";
  child.stdout.on("data", (chunk) => {
    output += chunk;
    const lines = output.split("\n");
    output = lines.pop();
    for (const line of lines) { let message; try { message = JSON.parse(line); } catch { continue; } if (message.session_id) sessions[name] ??= message.session_id; if (message.type === "result") ended += 1; }
  });
  let errors = "";
  child.stderr.on("data", (chunk) => { errors += chunk; });
  child.on("exit", (status, signal) => trace("client.exit", { session: name, status, signal, stderr: errors.slice(-500) }));
  return {
    turn: async (label) => {
      const before = ended;
      child.stdin.write(JSON.stringify({ type: "user", message: { role: "user", content: [{ type: "text", text: `SPIKE:${label}` }] } }) + "\n");
      await waitFor(() => { assert(child.exitCode === null, `${name} exited: ${errors.slice(-300)}`); return ended > before; }, label);
      trace("turn", { session: name, label });
    },
    kill: async () => { child.kill("SIGKILL"); await once(child, "exit"); await delay(500); },
    end: async () => { child.stdin.end(); await once(child, "exit"); },
  };
};
const claude = async (args, timeout = 60000) => {
  const child = spawn(launcher, args, { cwd: fixture, env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const timer = setTimeout(() => child.kill("SIGTERM"), timeout);
  const [status] = await once(child, "exit");
  clearTimeout(timer);
  return { status, stdout, stderr };
};
const listed = async () => JSON.parse((await claude(["agents", "--json"])).stdout || "[]").find((entry) => entry.name === "fixture-background" && entry.sessionId);
// The background session's process, once three sources agree on it: the listing
// gives the session a pid, which its first entry may lack; the session's latest
// start was reported by a hook of that pid; and the pid is the fixture's own.
const background = (label, gone) => waitFor(async () => {
  const entry = await listed();
  if (!entry?.pid || entry.pid === gone || entry.pid !== hooksOf("background", "SessionStart").at(-1)?.host) return null;
  return fixtureProcesses().includes(entry.pid) ? entry : null;
}, label);
// A turn typed into the background session, as a person attached to it would.
const attached = async (job, label) => {
  const before = hooksOf("background", "Stop").length;
  const child = spawn("script", ["-qfec", `${launcher} attach ${job.id}`, "/dev/null"], { cwd: fixture, env: { ...env, TERM: "xterm-256color", COLUMNS: "120", LINES: "40" }, stdio: ["pipe", "ignore", "ignore"] });
  try {
    await delay(5000);
    child.stdin.write(`SPIKE:${label}`);
    await delay(500);
    child.stdin.write("\r");
    await waitFor(() => hooksOf("background", "Stop").length > before, `${label} typed`);
    trace("turn", { session: "background", label });
  } finally {
    child.kill("SIGTERM");
    await delay(1000);
  }
};
// Only the fixture's processes: their environment names its configuration.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid)
  .filter((name) => { try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`CLAUDE_CONFIG_DIR=${env.CLAUDE_CONFIG_DIR}\0`); } catch { return false; } }).map(Number);
// What a person's dashboard reads of each run that holds an Issue.
const observe = (label) => {
  const ran = spawnSync(dashpot, ["--compact-json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 });
  trace("observation", { label, status: ran.status, runs: (JSON.parse(ran.stdout).agentRuns ?? []).filter((run) => run.issueId)
    .map(({ processOrSession, issueId, workingDirectory, orphaned }) => ({ processOrSession, issueId, workingDirectory, orphaned })) });
};

const exercised = ["hook.py", "sessions/hook_publish.py", "sessions/orphaned_runs.py", "sessions/hook_records.py", "sessions/work_reconciliation.py", "sessions/session_identity.py", "sessions/work.py", "sessions/work_store.py", "sessions/liveness.py", "sessions/processes.py"];
const sources = ["scripts/experiments/claude-1014/run.mjs", "scripts/experiments/claude-1014/hook.mjs", "scripts/experiments/start-guard.mjs", "scripts/experiments/codex-663/ancestry.mjs", ...exercised.map((file) => `src/dashpot/${file}`)];
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, sha256(path.join(checkout, file))]));

let failure = null;
try {
  trace("environment", { version, binarySHA256: sha256(binary), node: process.version, platform: `${os.platform()} ${os.arch()}`, dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(), sourceSHA256: sourceHashes() });

  const first = client("elsewhere", tree("a"));
  await first.turn("elsewhere-bind");
  const unbound = client("unbound", tree("a"));
  await unbound.turn("unbound-before");
  observe("bound");
  await first.kill();
  await unbound.kill();
  observe("killed");
  const resumed = client("elsewhere", tree("b"), "--resume", sessions.elsewhere);
  await resumed.turn("elsewhere-first");
  await resumed.turn("elsewhere-second");
  observe("told");
  await resumed.kill();
  const again = client("elsewhere", tree("b"), "--resume", sessions.elsewhere);
  await again.turn("elsewhere-recover");
  observe("recovered");
  await again.turn("elsewhere-after");
  await again.end();
  const other = client("unbound", tree("b"), "--resume", sessions.unbound);
  await other.turn("unbound-first");
  await other.end();

  const dispatched = await claude(["--bg", "SPIKE:background-bind", "--name", "fixture-background", ...common]);
  assert.equal(dispatched.status, 0, dispatched.stderr);
  sessions.background = (await waitFor(listed, "the background session")).sessionId;
  await waitFor(() => hooksOf("background", "Stop").length, "the background session's first turn");
  const job = await background("the background session's process");
  trace("background", { pid: job.pid, job: job.id });
  observe("background-bound");
  assert(fixtureProcesses().includes(job.pid), "the background process is the fixture's");
  const starts = hooksOf("background", "SessionStart").length;
  process.kill(job.pid, "SIGKILL");
  await waitFor(() => !alive(job.pid) && hooksOf("background", "SessionStart").length > starts, "the killed process's replacement");
  const replacement = await background("the replacement process", job.pid);
  await delay(2000);
  trace("background.replaced", { killed: job.pid, pid: replacement.pid });
  observe("background-replaced");
  await attached(job, "background-first");
  observe("background-continued");
  await attached(job, "background-second");
  trace("completed");
} catch (error) {
  failure = error;
  trace("run.failed", { error: String(error?.stack ?? error).slice(0, 2000) });
} finally {
  await claude(["daemon", "stop", "--any"], 30000).catch(() => {});
  for (const signal of ["SIGTERM", "SIGKILL"]) { await delay(1000); for (const pid of fixtureProcesses()) try { process.kill(pid, signal); } catch {} }
  await delay(500);
  trace("stopped", { remaining: fixtureProcesses().length, sourceSHA256: sourceHashes() });
  for (const { server } of [model, sink]) { server.closeAllConnections(); server.close(); }
}
// A session's first hooks can come before the runner learns its id, so the
// names are put in once every id is known.
writeFileSync(tracePath, records.map((record) => clean(JSON.stringify(record)) + "\n").join(""));
console.log(failure ? `FAILED: ${failure.message}` : "Run complete");
console.log(`Trace: ${tracePath}`);
