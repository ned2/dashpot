// Restart run for Issue #942: what a session of the managed Codex daemon is
// told of its orphaned Agent Run after `codex app-server daemon restart`. It
// drives a pinned Codex CLI against a loopback Responses API fixture, isolated
// as the codex-663 runner isolates it, with Dashpot's real Codex hook publisher.
//
// The first restart waits for idle threads. The replacement daemon reloads
// them, and each then takes its first turn there:
//
// - `reload`: bound, started with `turn/start` alone, no `thread/resume`; a
//   second turn shows the message is not repeated, and a third runs the
//   `work start` it names;
// - `elsewhere`: the same, but its first turn is at another Worktree than its
//   run, and runs `work start` there;
// - `resumed`: bound, and a client calls `thread/resume` first;
// - `unbound`: a thread that never held an Issue.
//
// The second restart has `shutdownGraceSeconds` at 2 and finds one thread,
// `cut`, with its turn waiting on the model. Codex cuts the turn off, and the
// replacement continues it by itself, with no client connected.
//
// Each model request records the Dashpot messages its input carries.
//
//   node run.mjs <absolute codex binary> [expected version]
//   node verify.mjs <trace.jsonl> [--strict]
// SPIKE_FIXTURE_PARENT names the directory the fixture is created in (default
// /var/tmp).
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../codex-663/ancestry.mjs";
import { connectUnixWebSocket } from "../codex-663/uds-websocket.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const helpers = path.resolve(here, "..", "codex-663");
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Codex binary");
const expectedVersion = process.argv[3] ?? "0.180.0";
// Dashpot attributes a fixture process it does not recognise to the first
// harness process above it, so the runner refuses to start below one.
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);
const dashpotBin = path.join(checkout, ".venv", "bin");
const dashpotCommand = path.join(dashpotBin, "dashpot");
const publisher = path.join(dashpotBin, "dashpot-codex-hook");
assert(existsSync(dashpotCommand) && existsSync(publisher), `Dashpot's commands are installed in ${dashpotBin}`);

const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-codex-942-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const issueA = path.join(root, "repository.worktrees", "issue-a");
const issueB = path.join(root, "repository.worktrees", "issue-b");
const issueC = path.join(root, "repository.worktrees", "issue-c");
const worktrees = { main: fixture, "issue-a": issueA, "issue-b": issueB, "issue-c": issueC };
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// The operator's home directory, host name and the fixture's root never
// enter the trace.
const home = os.homedir();
const hostName = new RegExp(`\\b${os.hostname().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "g");
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(here, "$EXPERIMENT").replaceAll(checkout, "$CHECKOUT").replaceAll(home, "~").replace(hostName, "<host>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  const kept = record.ancestry ? { ...record, ancestry: record.ancestry.slice(0, 5) } : record;
  appendFileSync(tracePath, retained(JSON.stringify(kept)) + "\n");
  return record;
};
// The pinned release runs through a fixture-local `codex` on PATH.
const fixtureBin = path.join(root, "bin");
mkdirSync(fixtureBin);
symlinkSync(binary, path.join(fixtureBin, "codex"));
const env = {
  PATH: `${fixtureBin}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  // Dashpot's machine-local state, like Codex's, stays inside the fixture.
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CODEX_HOME: path.join(root, "codex-home"),
  TERM: "dumb",
  SPIKE_PUBLISHER: publisher,
  // Ancestry walks from hooks end at this runner.
  SPIKE_STOP_PID: String(process.pid),
};
for (const dir of [fixture, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CODEX_HOME]) mkdirSync(dir, { recursive: true });
const version = execFileSync("codex", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `codex-cli ${expectedVersion}`, `unexpected Codex version: ${version}`);
// The disposable Dashpot Project: the main Worktree and three linked Issue
// Worktrees, with one Markdown Issue for each bound thread.
const issueNumbers = [1, 2, 3, 4];
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
mkdirSync(path.join(fixture, "issues"));
for (const number of issueNumbers) {
  const metadata = { id: `I_fixture_${number}`, number, reference: `fixture-${number}`, state: "open", stateReason: null, labels: [], assignees: [], author: null,
    relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null,
    createdAt: "2026-01-01T00:00:00Z", updatedAt: "2026-01-01T00:00:00Z", closedAt: null };
  writeFileSync(path.join(fixture, "issues", `${number}.md`), `---\n${JSON.stringify(metadata, null, 2)}\n---\n# Fixture Issue ${number}\n\nDisposable.\n`);
}
const run = (command, args, { cwd = fixture, timeout = 60000 } = {}) => new Promise((resolve) => {
  const child = spawn(command, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const timer = setTimeout(() => child.kill("SIGTERM"), timeout);
  child.on("exit", (status, signal) => { clearTimeout(timer); resolve({ status, signal, stdout, stderr }); });
});
const dashpotSync = (args, cwd = fixture) => {
  const ran = spawnSync(dashpotCommand, args, { cwd, env, encoding: "utf8", timeout: 60000 });
  return { status: ran.status, stdout: ran.stdout ?? "", stderr: ran.stderr ?? "" };
};
const initialized = dashpotSync(["init", "--markdown", "issues"]);
assert.equal(initialized.status, 0, `dashpot init: ${initialized.stderr}`);
writeFileSync(path.join(fixture, ".git", "info", "exclude"), "/.dashpot/state/\n");
git("add", "-A");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "issue-a", issueA);
git("worktree", "add", "-b", "issue-b", issueB);
git("worktree", "add", "-b", "issue-c", issueC);
for (const worktree of Object.values(worktrees)) mkdirSync(path.join(worktree, ".dashpot", "state"), { recursive: true });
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
  return { server, url: `http://127.0.0.1:${server.address().port}`, port: server.address().port };
};
const body = async (req) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
};
const sink = await listen(async (req, res) => {
  trace("hook", await body(req));
  res.end("{}");
});
env.SPIKE_SINK = sink.url;
const parseJson = (text) => { try { return JSON.parse(text); } catch { return null; } };

// The fixture model. The latest input item that is not a tool call and
// carries `SPIKE:<label>` selects the plan `plans[label]`; the number of tool
// outputs after it selects the step, a command.mjs call that runs the
// `dashpot work` command the step names. When the plan runs out, the model
// answers `DONE:<label>`. The label `hold` is never answered, so its turn runs
// until Codex cuts it off; the text Codex adds when it continues such a turn
// selects the plan `continued`.
const commandScript = path.join(helpers, "command.mjs");
const plans = {};
const CONTINUES = "The server restarted and interrupted the previous turn.";
const markerPattern = /SPIKE:([a-z0-9_-]+)/g;
const isCall = (item) => /(_call|_call_output)$/.test(item.type ?? "");
const isCallOutput = (item) => /_call_output$/.test(item.type ?? "");
const probeOf = (output) => {
  const line = String(output ?? "").split("\n").find((entry) => entry.startsWith("PROBE "));
  return line ? parseJson(line.slice("PROBE ".length)) : null;
};
const modelRequests = [];
const sse = (res, event) => res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
let modelPort = null;
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/responses")) {
    trace("model.other", { path: url.pathname, method: req.method });
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { type: "not_found", message: "fixture" } }));
    return;
  }
  const thread = payload.client_metadata?.thread_id ?? req.headers["thread_id"] ?? null;
  const input = payload.input ?? [];
  let directiveAt = -1;
  let label = null;
  input.forEach((item, index) => {
    if (isCall(item)) return;
    const text = JSON.stringify(item);
    const found = [...text.matchAll(markerPattern)].map((match) => match[1]);
    if (found.length) { directiveAt = index; label = found.at(-1); }
    if (text.includes(CONTINUES)) { directiveAt = index; label = "continued"; }
  });
  const tools = (payload.tools ?? []).flatMap((tool) => tool.type === "namespace" ? (tool.tools ?? []).map((nested) => [tool.name, nested.name ?? nested.type]) : [[null, tool.name ?? tool.type]]);
  const outputs = input.slice(directiveAt + 1).filter(isCallOutput);
  const step = (plans[label] ?? [])[outputs.length] ?? null;
  const tool = tools.find(([, name]) => name === "exec_command") ?? null;
  const item = step && tool && { type: "function_call", call_id: `call_${label}_${outputs.length}_${modelRequests.length}`, ...(tool[0] ? { namespace: tool[0] } : {}), name: "exec_command",
    arguments: JSON.stringify({ cmd: `node ${commandScript} ${label}.${outputs.length} ${dashpotCommand} ${step} ${modelPort}`, login: false, yield_time_ms: 120000 }) };
  // Dashpot's messages, wherever Codex put them; `turn` says whether one came
  // with the label's own turn rather than an earlier one. The turn begins
  // after the last answer the model gave.
  const turnFrom = input.slice(0, Math.max(directiveAt, 0)).findLastIndex((entry) => entry.role === "assistant");
  const messages = input.flatMap((entry, index) => (Array.isArray(entry.content) ? entry.content : [])
    .filter((part) => part.text?.startsWith("Dashpot: "))
    .map((part) => ({ role: entry.role ?? null, turn: index > turnFrom, afterDirective: index > directiveAt, text: retained(part.text) })));
  const latestOutput = outputs.at(-1);
  const request = trace("model.request", { thread, label, step: outputs.length, action: item ? step : null, missing: Boolean(step && !item), messages,
    probe: latestOutput ? probeOf(latestOutput.output) : null });
  modelRequests.push(request);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  const responseId = `resp_${records.length}`;
  sse(res, { type: "response.created", response: { id: responseId } });
  if (label === "hold") {
    while (!req.socket.destroyed) await delay(50);
    trace("model.cut", { thread, label });
    return;
  }
  sse(res, { type: "response.output_item.done", item: item || { type: "message", role: "assistant", id: `msg_${records.length}`, content: [{ type: "output_text", text: label ? `DONE:${label}` : "Fixture complete." }] } });
  sse(res, { type: "response.completed", response: { id: responseId, usage: { input_tokens: 10, input_tokens_details: null, output_tokens: 4, output_tokens_details: null, total_tokens: 14 } } });
  res.end();
});
modelPort = model.port;

// The hook events `dashpot integrate codex` subscribes, each routed through
// the metadata wrapper to Dashpot's real publisher: the lifecycle events
// without a matcher, and each matched group with its own (#709).
const dashpotHooks = JSON.parse(readFileSync(path.join(checkout, "examples", "codex-hooks.json"), "utf8")).hooks;
const hookEvents = Object.keys(dashpotHooks).filter((event) => dashpotHooks[event].every((group) => !group.matcher));
const matchedHooks = Object.entries(dashpotHooks).flatMap(([event, groups]) => groups.filter((group) => group.matcher).map((group) => [event, group.matcher]));
const hookCommand = `${process.execPath} ${path.join(helpers, "hook.mjs")}`;
writeFileSync(path.join(env.CODEX_HOME, "hooks.json"), JSON.stringify({
  hooks: Object.fromEntries([...hookEvents.map((event) => [event, [{ hooks: [{ type: "command", command: hookCommand, timeout: 15 }] }]]),
    ...matchedHooks.map(([event, matcher]) => [event, [{ matcher, hooks: [{ type: "command", command: hookCommand, timeout: 15 }] }]])]),
}, null, 2));

// The model catalog names `fixture` only, a copy of a bundled entry without a
// tool set or code mode.
const bundled = JSON.parse(execFileSync("codex", ["debug", "models", "--bundled"], { env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }));
const base = bundled.models.find((entry) => !entry.multi_agent_version && !entry.tool_mode);
assert(base, "a bundled model without a tool set or code mode");
const catalogPath = path.join(env.CODEX_HOME, "fixture-models.json");
writeFileSync(catalogPath, JSON.stringify({ models: [{ ...base, slug: "fixture", display_name: "Fixture", prefer_websockets: false }] }, null, 2));
// No approval is ever asked, and every checkout is trusted.
const configPath = path.join(env.CODEX_HOME, "config.toml");
writeFileSync(configPath, `model = "fixture"
model_catalog_json = "${catalogPath}"
approval_policy = "never"
sandbox_mode = "danger-full-access"
model_provider = "fixture"
check_for_update_on_startup = false

[features]
hooks = true
# The curated plugin marketplace sync clones a GitHub repository at startup.
plugins = false
apps = false

[analytics]
enabled = false

[model_providers.fixture]
name = "Fixture"
base_url = "${model.url}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
${Object.values(worktrees).map((dir) => `\n[projects."${dir}"]\ntrust_level = "trusted"\n`).join("")}`);

// The fixture daemon's updater stays off: it would fetch the standalone
// installer over the network, and installing a release could replace or
// restart the pinned daemon mid-run. Codex reads the grace when it stops the
// daemon.
const daemonSettingsPath = path.join(env.CODEX_HOME, "app-server-daemon", "settings.json");
mkdirSync(path.dirname(daemonSettingsPath), { recursive: true });
const daemonSettings = (extra = {}) => {
  const settings = { ...extra, updater: { autoUpdateEnabled: false } };
  writeFileSync(daemonSettingsPath, JSON.stringify(settings));
  trace("daemon.settings", { settings });
};
daemonSettings();
// The shared per-user daemon directory, which the operator's own Codex
// sessions use too: the run only counts its entries and never removes any.
const sharedDaemonDir = `/tmp/codex-daemon-${os.userInfo().uid}`;
const sharedEntries = () => { try { return readdirSync(sharedDaemonDir).sort(); } catch { return []; } };
const sharedBefore = sharedEntries();
// The entry this fixture's daemon binds there; other users' daemons, the
// operator's or a concurrent experiment's, add and remove entries of their own.
const ownSharedEntries = new Set();

// Every process whose environment names the fixture CODEX_HOME.
const codexProcesses = () => {
  const found = [];
  for (const name of readdirSync("/proc")) {
    if (!/^\d+$/.test(name) || Number(name) === process.pid) continue;
    let environ = "";
    try { environ = readFileSync(`/proc/${name}/environ`, "utf8"); } catch { continue; }
    if (!environ.includes(`CODEX_HOME=${env.CODEX_HOME}`)) continue;
    try { found.push(describe(Number(name))); } catch {}
  }
  return found;
};
// The daemon runs from its own copy of the release under CODEX_HOME, whose
// long path pushes its flags past the ancestry record's short command line.
const fullCommand = (pid) => { try { return readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0").join(" "); } catch { return ""; } };
const isDaemon = (entry) => entry.comm.startsWith("codex") && / app-server /.test(fullCommand(entry.pid)) && / --managed-daemon/.test(fullCommand(entry.pid));
const daemonPid = () => codexProcesses().find(isDaemon)?.pid ?? null;
const socketPath = path.join(env.CODEX_HOME, "app-server-control", "app-server-control.sock");
const hooks = () => records.filter((record) => record.kind === "hook");
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (predicate()) return; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};

// What Dashpot reports: its published view's Agent Runs and Diagnostics.
const view = async (label) => {
  const ran = await run(dashpotCommand, ["--compact-json"]);
  const parsed = parseJson(ran.stdout);
  return trace("dashpot.view", { label, status: ran.status, stderr: retained(ran.stderr).slice(0, 400),
    agentRuns: (parsed?.agentRuns ?? []).map((entry) => ({ id: entry.id, issueId: entry.issueId, orphaned: entry.orphaned, processOrSession: entry.processOrSession,
      workingDirectory: retained(entry.workingDirectory ?? ""), startedAt: entry.startedAt })),
    diagnostics: (parsed?.diagnostics ?? []).map((diagnostic) => ({ code: diagnostic.code, message: retained(String(diagnostic.message ?? "")).slice(0, 400) })) });
};

const freePort = async () => {
  const probe = net.createServer();
  probe.listen(0, "127.0.0.1");
  await once(probe, "listening");
  const port = probe.address().port;
  probe.close();
  return port;
};
// A JSON-RPC client over a WebSocket: loopback TCP, or the daemon's control
// socket, which speaks WebSocket over a Unix domain socket.
const rpcClient = async (name, socket) => {
  let nextId = 0;
  const pending = new Map();
  const listeners = [];
  socket.on((text) => {
    const parsed = parseJson(text);
    if (parsed === null) return;
    if (parsed.id !== undefined && pending.has(parsed.id)) { pending.get(parsed.id)(parsed); pending.delete(parsed.id); return; }
    if (parsed.method) for (const listener of listeners) listener(parsed, Date.now());
  });
  const send = (method, params = {}, onReply = null) => {
    const id = ++nextId;
    if (onReply) pending.set(id, onReply);
    socket.send(JSON.stringify({ id, method, params }));
    return id;
  };
  const call = (method, params = {}, timeout = 30000) => Promise.race([
    new Promise((resolve) => send(method, params, resolve)),
    delay(timeout).then(() => ({ error: { message: `${method} timed out` } })),
  ]);
  const init = await call("initialize", { clientInfo: { name: `dashpot-942-${name}`, version: "0" }, capabilities: { experimentalApi: true } });
  socket.send(JSON.stringify({ method: "initialized", params: {} }));
  trace("client.connect", { client: name, transport: socket.transport, error: init.error ?? null });
  assert(init.result, `${name} initialized: ${JSON.stringify(init)}`);
  return { name, call, send, onNotification: (listener) => listeners.push(listener), close: () => socket.close() };
};
const tcpClient = async (name, port) => {
  const socket = new WebSocket(`ws://127.0.0.1:${port}`);
  await once(socket, "open");
  return rpcClient(name, { transport: "loopback-websocket", on: (listener) => socket.addEventListener("message", (message) => listener(message.data)), send: (text) => socket.send(text), close: () => socket.close() });
};
// The advertised socket path is a symlink to the socket Codex binds in its
// shared daemon directory; a fixture path can be too long to connect to.
const daemonClient = async (name) => {
  const socket = await connectUnixWebSocket(realpathSync(socketPath));
  return rpcClient(name, { transport: "unix-websocket", on: (listener) => socket.on("message", listener), send: (text) => socket.send(text), close: () => socket.close() });
};

// One turn, waited for by its `Stop` hook: a client that only sent
// `turn/start` to a loaded thread may be told nothing of it.
const threads = {};
const turn = async (client, name, label, options = {}) => {
  const threadId = threads[name];
  const since = records.length;
  const started = await client.call("turn/start", { threadId, input: [{ type: "text", text: `SPIKE:${label}` }], ...options });
  trace("turn.start", { client: client.name, name, threadId, label, cwd: options.cwd ? retained(options.cwd) : null, error: started.error ?? null });
  assert(started.result?.turn?.id, `turn ${label} started: ${JSON.stringify(started.error)}`);
  if (label === "hold") return;
  await waitFor(() => hooks().some((record) => record.receipt > since && record.event === "Stop" && record.payload.session_id === threadId), `${label} Stop`);
};
const bind = async (client, name, cwd, issue = null) => {
  const thread = (await client.call("thread/start", { cwd })).result?.thread;
  assert(thread?.id, `${name} thread started`);
  threads[name] = thread.id;
  plans[`${name}-bind`] = [issue ? `start-${issue}` : "show"];
  await turn(client, name, `${name}-bind`);
};
const loaded = async (client) => (await client.call("thread/loaded/list", {})).result?.data ?? [];
const restart = async (label) => {
  const before = daemonPid();
  const began = Date.now();
  const ran = await run("codex", ["app-server", "daemon", "restart"], { timeout: 120000 });
  await waitFor(() => existsSync(socketPath) && daemonPid() && daemonPid() !== before, `${label}: the replacement daemon`, 30000);
  ownSharedEntries.add(path.basename(realpathSync(socketPath)));
  return trace("daemon.restart", { label, status: ran.status, stderr: retained(ran.stderr).slice(0, 400), before, after: daemonPid(), beforeGone: !existsSync(`/proc/${before}`), ms: Date.now() - began });
};
const clients = [];
const connect = async (name) => { const client = await daemonClient(name); clients.push(client); return client; };
const disconnect = async () => { for (const client of clients.splice(0)) client.close(); await delay(300); };

const scripts = ["codex-942/run.mjs", ...["hook.mjs", "command.mjs", "ancestry.mjs", "uds-websocket.mjs"].map((file) => `codex-663/${file}`)];
const modules = ["hook.py", ...["hook_publish.py", "hook_records.py", "hook_scan.py", "deferred_end.py", "orphaned_runs.py", "ended_run_notices.py", "work.py", "work_store.py", "work_reconciliation.py", "liveness.py", "processes.py", "harnesses.py"]
  .map((file) => `sessions/${file}`)].map((file) => `src/dashpot/${file}`);
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const digests = () => Object.fromEntries([...scripts.map((file) => [file, path.resolve(here, "..", file)]), ...modules.map((file) => [file, path.join(checkout, file)])]
  .map(([name, file]) => [name, sha(readFileSync(file))]));
try {
  trace("environment", { version, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version,
    binaryTarget: retained(execFileSync("readlink", ["-f", binary], { encoding: "utf8" }).trim()), binarySHA256: sha(readFileSync(binary)),
    dashpot: { version: dashpotSync(["--version"]).stdout.trim(), head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
      dirtySource: execFileSync("git", ["-C", checkout, "status", "--porcelain", "--", "src", "scripts"], { encoding: "utf8" }).trim().split("\n").filter(Boolean) },
    hookEvents, matchedHooks, sharedDaemonDirBefore: sharedBefore.length, sourceSHA256: digests() });

  // Setup: trust the fixture hooks through the ledger on a loopback server.
  trace("scenario", { name: "hook-trust" });
  const port = await freePort();
  const trustServer = spawn("codex", ["app-server", "--listen", `ws://127.0.0.1:${port}`], { cwd: fixture, env, stdio: ["ignore", "pipe", "pipe"] });
  let trustBanner = "";
  trustServer.stderr.on("data", (chunk) => { trustBanner += chunk; });
  trustServer.stdout.on("data", () => {});
  await waitFor(() => trustBanner.includes("listening on"), "trust server listening", 20000);
  const trust = await tcpClient("trust", port);
  const listed = await trust.call("hooks/list", { cwds: [fixture] });
  const entries = listed.result?.data?.[0]?.hooks ?? [];
  assert.equal(entries.length, hookEvents.length + matchedHooks.length, `fixture hooks listed: ${JSON.stringify(listed.error ?? listed.result)}`);
  appendFileSync(configPath, "\n" + entries.map((entry) => `[hooks.state.${JSON.stringify(entry.key)}]\ntrusted_hash = ${JSON.stringify(entry.currentHash)}\n`).join("\n"));
  const relisted = (await trust.call("hooks/list", { cwds: [fixture] })).result?.data?.[0]?.hooks ?? [];
  trace("hooks.list", { after: relisted.map((entry) => [entry.eventName, entry.trustStatus, entry.enabled]) });
  assert(relisted.every((entry) => entry.trustStatus === "trusted"), "fixture hooks trusted through the ledger");
  trust.close();
  trustServer.kill("SIGTERM");
  await once(trustServer, "exit");
  await delay(500);
  trace("scenario", { name: "daemon-start" });
  const started = await run("codex", ["app-server", "daemon", "start"]);
  await waitFor(() => existsSync(socketPath) && daemonPid(), "daemon control socket", 30000);
  ownSharedEntries.add(path.basename(realpathSync(socketPath)));
  trace("daemon.ready", { status: started.status, pid: daemonPid(), sharedSocket: path.dirname(realpathSync(socketPath)) === sharedDaemonDir });

  trace("scenario", { name: "idle-restart" });
  const first = await connect("first");
  await bind(first, "reload", issueA, 1);
  await bind(first, "elsewhere", issueB, 2);
  await bind(first, "resumed", fixture, 3);
  await bind(first, "unbound", fixture);
  await view("bound");
  await disconnect();
  await restart("idle");
  const second = await connect("second");
  trace("threads.loaded", { label: "idle", loaded: await loaded(second), threads: { ...threads }, hooks: hooks().filter((record) => record.event !== "SessionEnd" && record.ancestry?.some((entry) => entry.pid === daemonPid())).length });
  await view("restarted");

  plans["reload-first"] = ["show"];
  await turn(second, "reload", "reload-first");
  await view("told");
  await turn(second, "reload", "reload-second");
  plans["reload-recover"] = ["start-1", "show"];
  await turn(second, "reload", "reload-recover");
  await view("recovered");

  plans["elsewhere-first"] = ["start-2", "show"];
  await turn(second, "elsewhere", "elsewhere-first", { cwd: issueC });
  await view("recovered-elsewhere");

  const resume = await second.call("thread/resume", { threadId: threads.resumed });
  trace("thread.resume", { name: "resumed", error: resume.error ?? null });
  await turn(second, "resumed", "resumed-first");
  await turn(second, "unbound", "unbound-first");

  trace("scenario", { name: "cut-restart" });
  daemonSettings({ shutdownGraceSeconds: 2 });
  await bind(second, "cut", issueA, 4);
  plans.continued = ["start-4", "show"];
  await view("cut-bound");
  await turn(second, "cut", "hold");
  await waitFor(() => modelRequests.some((record) => record.label === "hold"), "the held model request");
  await disconnect();
  const since = records.length;
  await restart("cut");
  await waitFor(() => hooks().some((record) => record.receipt > since && record.event === "Stop" && record.payload.session_id === threads.cut), "the continued turn's Stop");
  await view("cut-recovered");
  trace("scenario", { name: "end" });
  trace("sources.after", { sourceSHA256: digests() });
  trace("completed");
  console.log(`All scenarios completed: ${root}`);
} catch (error) {
  trace("runner.error", { error: retained(String(error?.stack ?? error)).slice(0, 2000) });
  throw error;
} finally {
  for (const client of clients) { try { client.close(); } catch {} }
  if (daemonPid()) spawnSync("codex", ["app-server", "daemon", "stop"], { cwd: fixture, env, timeout: 60000 });
  await delay(1000);
  const left = codexProcesses();
  trace("cleanup.left", { processes: left.map((entry) => ({ pid: entry.pid, comm: entry.comm })) });
  for (const entry of left) {
    trace("cleanup.kill", { pid: entry.pid, comm: entry.comm });
    try { process.kill(entry.pid, "SIGKILL"); } catch {}
  }
  await delay(500);
  trace("cleanup.remaining", { pids: codexProcesses().map((entry) => entry.pid) });
  const sharedAfter = sharedEntries();
  const own = (name) => ownSharedEntries.has(name.replace(/\.lock$/, ""));
  trace("shared-daemon-dir", { ownBound: ownSharedEntries.size > 0, ownLeft: sharedAfter.filter(own).length, ownBefore: sharedBefore.filter(own).length,
    othersAdded: sharedAfter.filter((name) => !own(name) && !sharedBefore.includes(name)).length, othersRemoved: sharedBefore.filter((name) => !own(name) && !sharedAfter.includes(name)).length });
  sink.server.closeAllConnections(); sink.server.close(); model.server.closeAllConnections(); model.server.close();
  trace("artifact", { root });
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
  if (process.env.SPIKE_REMOVE_FIXTURE === "1") rmSync(root, { recursive: true });
}
