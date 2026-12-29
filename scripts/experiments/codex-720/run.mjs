// Goal-turn run for Issue #720: drives a pinned Codex CLI against a loopback
// Responses API fixture with an isolated CODEX_HOME, whose updater is off, and
// Dashpot's own Codex hook publisher, in a disposable Dashpot Project. One
// `codex app-server --listen` over loopback serves three threads:
//
// - `goal`: a prompt's turn ends, then the client sets a goal. The first goal
//   turn spawns a Sub-agent and runs a command, the second answers with text
//   alone while the Sub-agent works, and the client completes the goal during
//   the third.
// - `error`: the second model request of its goal turn fails.
// - `interrupt`: the client pauses the goal and interrupts its goal turn while
//   a command runs.
//
// The trace records each hook's turn and what the publisher did and cost, the
// session's stored record after it, and Dashpot's published view during and
// after the goal turns, metadata only.
//
//   setsid -f node run.mjs <absolute codex binary> [expected version] [dashpot bin dir]
//   node verify.mjs <trace.jsonl> [expected version] [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry } from "./ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Codex binary");
const expectedVersion = process.argv[3] ?? "0.180.0";
// Dashpot attributes a fixture process it does not recognise to the first
// harness process above it, so the runner refuses to start below one.
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);
const dashpotBin = path.resolve(process.argv[4] ?? path.join(checkout, ".venv", "bin"));
const dashpotCommand = path.join(dashpotBin, "dashpot");
const publisher = path.join(dashpotBin, "dashpot-codex-hook");
assert(existsSync(dashpotCommand) && existsSync(publisher), `Dashpot's commands are installed in ${dashpotBin}`);

const root = mkdtempSync(path.join("/var/tmp", "dashpot-720-codex-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const clean = (text) => text.replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "~");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, clean(JSON.stringify(record)) + "\n");
  return record;
};

// The pinned release runs read-only through a fixture-local `codex` on PATH.
mkdirSync(path.join(root, "bin"));
symlinkSync(binary, path.join(root, "bin", "codex"));
const env = {
  PATH: `${path.join(root, "bin")}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CODEX_HOME: path.join(root, "codex-home"),
  TERM: "dumb",
  SPIKE_PUBLISHER: publisher,
};
for (const dir of [fixture, ...["HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "TMPDIR", "CODEX_HOME"].map((name) => env[name])]) mkdirSync(dir, { recursive: true });
const version = execFileSync("codex", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `codex-cli ${expectedVersion}`, `unexpected Codex version: ${version}`);

const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
mkdirSync(path.join(fixture, "issues"));
const initialized = spawnSync(dashpotCommand, ["init", "--markdown", "issues"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 });
assert.equal(initialized.status, 0, `dashpot init: ${initialized.stderr}`);
git("add", "-A");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");

// The session's record as the publisher left it. Codex waits for the hook, and
// the hook for this answer, so nothing of the session's own writes in between.
const store = path.join(fixture, ".dashpot", "state", "sessions");
const stored = (session) => {
  for (const name of existsSync(store) ? readdirSync(store).filter((one) => one.endsWith(".json")) : []) {
    const record = JSON.parse(readFileSync(path.join(store, name), "utf8"));
    if (record.sessionId === session) return Object.fromEntries(["state", "event", "turnStartedAt", "reportedTurnId", "endedTurnId", "liveSubagents"].map((key) => [key, record[key] ?? null]));
  }
  return null;
};
const names = {};
const view = (label) => {
  const ran = spawnSync(dashpotCommand, ["--compact-json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 });
  const runs = JSON.parse(ran.stdout).agentRuns ?? [];
  return trace("dashpot.view", { label, status: ran.status, runs: runs.map(({ processOrSession, state, turnStartedAt }) => ({ processOrSession, state, turnStartedAt })) });
};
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
const sink = await listen((req, res, body) => {
  trace("hook", { thread: names[body.payload.session_id] ?? null, ...body, record: stored(body.payload.session_id) });
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The scripted model. A thread's turns are planned by ordinal, the prompt's own
// first; each step is one response, and a plan that runs out answers with text.
const command = (seconds) => ["exec_command", { cmd: `sleep ${seconds}`, login: false, yield_time_ms: 60000 }];
const plans = {
  goal: [[], [["spawn_agent", { message: "SPIKE-CHILD", task_name: "child", fork_turns: "none" }], command(4)], [], [command(2)]],
  error: [[], [command(1), "fail"]],
  interrupt: [[], [command(30)]],
  child: [[command(8)]],
};
const turns = new Map();
const model = await listen(async (req, res, payload) => {
  if (!req.url.endsWith("/responses")) { res.writeHead(404); res.end("{}"); return; }
  const metadata = JSON.parse(payload.client_metadata?.["x-codex-turn-metadata"] ?? "{}");
  const { thread_id: thread, turn_id: turn, turn_trigger: trigger = null } = metadata;
  const name = names[thread] ?? "child";
  if (!turns.has(thread)) turns.set(thread, []);
  const seen = turns.get(thread);
  if (seen.at(-1)?.turn !== turn) seen.push({ turn, requests: 0 });
  const step = plans[name][seen.length - 1]?.[seen.at(-1).requests++] ?? null;
  trace("model.request", { thread: name, turn, trigger, ordinal: seen.length, request: seen.at(-1).requests, response: Array.isArray(step) ? step[0] : step ?? "text" });
  // Long enough for a view to fall inside a turn that only answers.
  if (!step) await delay(name === "goal" ? 2500 : 300);
  if (step === "fail") {
    res.writeHead(400, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { type: "invalid_request_error", message: "fixture refuses this request", code: "fixture_refusal" } }));
    return;
  }
  const id = `${records.length}`;
  let item = { type: "message", role: "assistant", id: `msg_${id}`, content: [{ type: "output_text", text: "Fixture." }] };
  if (step) {
    const tool = (payload.tools ?? []).flatMap((one) => one.type === "namespace" ? one.tools.map((nested) => ({ namespace: one.name, name: nested.name })) : [{ name: one.name }]).find((one) => one.name === step[0]);
    assert(tool, `${step[0]} is offered`);
    item = { type: "function_call", call_id: `call_${id}`, ...tool, arguments: JSON.stringify(step[1]) };
  }
  const usage = { input_tokens: 10, input_tokens_details: null, output_tokens: 4, output_tokens_details: null, total_tokens: 14 };
  res.writeHead(200, { "content-type": "text/event-stream" });
  for (const event of [{ type: "response.created", response: { id } }, { type: "response.output_item.done", item }, { type: "response.completed", response: { id, usage } }]) res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
  res.end();
});

const example = JSON.parse(readFileSync(path.join(checkout, "examples", "codex-hooks.json"), "utf8")).hooks;
const hookEvents = Object.keys(example);
writeFileSync(path.join(env.CODEX_HOME, "hooks.json"), JSON.stringify({ hooks: Object.fromEntries(hookEvents.map((event) =>
  [event, [{ hooks: [{ type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: 15 }] }]])) }));
const bundled = JSON.parse(execFileSync("codex", ["debug", "models", "--bundled"], { env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }));
const base = bundled.models.find((entry) => !entry.multi_agent_version && !entry.tool_mode);
assert(base, "a bundled model without a tool set or code mode");
const catalog = path.join(env.CODEX_HOME, "fixture-models.json");
writeFileSync(catalog, JSON.stringify({ models: [{ ...base, slug: "fixture-v2", display_name: "Fixture v2", multi_agent_version: "v2", prefer_websockets: false }] }));
const configPath = path.join(env.CODEX_HOME, "config.toml");
writeFileSync(configPath, `model = "fixture-v2"
model_catalog_json = ${JSON.stringify(catalog)}
approval_policy = "never"
sandbox_mode = "danger-full-access"
model_provider = "fixture"
check_for_update_on_startup = false
suppress_unstable_features_warning = true

[features]
hooks = true
multi_agent = true
multi_agent_v2 = true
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

[projects.${JSON.stringify(fixture)}]
trust_level = "trusted"
`);
mkdirSync(path.join(env.CODEX_HOME, "app-server-daemon"));
writeFileSync(path.join(env.CODEX_HOME, "app-server-daemon", "settings.json"), JSON.stringify({ updater: { autoUpdateEnabled: false } }));

const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (predicate()) return; await delay(50); }
  throw new Error(`Timed out: ${label}`);
};
const freePort = async () => {
  const probe = net.createServer().listen(0, "127.0.0.1");
  await once(probe, "listening");
  const { port } = probe.address();
  probe.close();
  return port;
};
const servers = [];
const connect = async () => {
  const port = await freePort();
  const server = spawn("codex", ["app-server", "--listen", `ws://127.0.0.1:${port}`], { cwd: fixture, env, stdio: "ignore" });
  servers.push(server);
  let socket;
  for (let tries = 0; ; tries++) {
    socket = new WebSocket(`ws://127.0.0.1:${port}`);
    if (await new Promise((resolve) => { socket.onopen = () => resolve(true); socket.onerror = () => resolve(false); })) break;
    assert(tries < 100, "the app-server listens");
    await delay(200);
  }
  const pending = new Map();
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(String(data));
    if (message.id !== undefined && !message.method) { pending.get(message.id)?.(message); return; }
    if (message.id !== undefined) { trace("server.request", { method: message.method }); return; }
    const params = message.params ?? {};
    if (/^(turn\/(started|completed)|thread\/goal\/updated)$/.test(message.method)) trace("rpc.event", { method: message.method, thread: names[params.threadId] ?? "child", turn: params.turn?.id ?? params.turnId ?? null, status: params.turn?.status ?? params.goal?.status ?? null });
  };
  let id = 0;
  const call = async (method, params = {}) => {
    const reply = await new Promise((resolve) => { pending.set(++id, resolve); socket.send(JSON.stringify({ id, method, params })); });
    assert(!reply.error, `${method}: ${JSON.stringify(reply.error)}`);
    return reply.result;
  };
  await call("initialize", { clientInfo: { name: "dashpot-720", version: "0" }, capabilities: { experimentalApi: true } });
  socket.send(JSON.stringify({ method: "initialized", params: {} }));
  return { call, stop: async () => { socket.close(); server.kill("SIGTERM"); await once(server, "exit"); } };
};

const scripts = ["ancestry.mjs", "hook.mjs", "run.mjs", "verify.mjs"];
const modules = ["src/dashpot/entry.py", "src/dashpot/hook.py", "src/dashpot/sessions/hook_publish.py", "src/dashpot/sessions/hook_records.py", "src/dashpot/sessions/record_places.py", "src/dashpot/sessions/turn_reports.py"];
const events = (thread, method, status) => records.filter((record) => record.kind === "rpc.event" && record.thread === thread && record.method === method && (!status || record.status === status));
const hooks = (thread, event) => records.filter((record) => record.kind === "hook" && record.thread === thread && record.event === event);
const requests = (thread, ordinal) => records.filter((record) => record.kind === "model.request" && record.thread === thread && record.ordinal === ordinal);
try {
  trace("environment", { version, expectedVersion, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version, binarySHA256: sha(binary),
    dashpot: { head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim() }, hookEvents, config: readFileSync(configPath, "utf8"),
    sourceSHA256: Object.fromEntries([...scripts.map((file) => [file, path.join(here, file)]), ...modules.map((file) => [file, path.join(checkout, file)])].map(([name, file]) => [name, sha(file)])) });

  // Trust the fixture's hooks through the ledger, as a person's review does.
  const trust = await connect();
  const listed = (await trust.call("hooks/list", { cwds: [fixture] })).data[0].hooks;
  assert.equal(listed.length, hookEvents.length, "every fixture hook is listed");
  appendFileSync(configPath, "\n" + listed.map((entry) => `[hooks.state.${JSON.stringify(entry.key)}]\ntrusted_hash = ${JSON.stringify(entry.currentHash)}\n`).join("\n"));
  await trust.stop();

  const client = await connect();
  const begin = async (name) => {
    trace("scenario", { name });
    const { thread } = await client.call("thread/start", { cwd: fixture, model: "fixture-v2" });
    names[thread.id] = name;
    trace("thread.start", { name, thread: thread.id });
    await client.call("turn/start", { threadId: thread.id, input: [{ type: "text", text: "Begin." }] });
    await waitFor(() => events(name, "turn/completed").length === 1, `${name}: the prompt's turn completes`);
    view(`${name}: after the prompt`);
    await client.call("thread/goal/set", { threadId: thread.id, origin: "user", objective: "The fixture's scenario is done.", status: "active" });
    return thread.id;
  };

  const leading = await begin("goal");
  await waitFor(() => hooks("goal", "PostModelRequest").some((record) => record.record.reportedTurnId), "the first goal turn is reported");
  view("goal: during the first goal turn");
  await waitFor(() => requests("goal", 4).length, "the third goal turn begins");
  await client.call("thread/goal/set", { threadId: leading, origin: "user", status: "complete" });
  await waitFor(() => events("goal", "turn/completed").length === 4, "the third goal turn completes");
  await waitFor(() => records.some((record) => record.event === "SubagentStop"), "the Sub-agent stops");
  await delay(1000);
  view("goal: after the goal");

  await begin("error");
  await waitFor(() => events("error", "turn/completed", "failed").length === 1, "the goal turn fails");
  await delay(1000);
  view("error: after the failed turn");

  const interrupted = await begin("interrupt");
  await waitFor(() => hooks("interrupt", "PostModelRequest").some((record) => record.record.reportedTurnId), "the goal turn is reported");
  view("interrupt: during the goal turn");
  await client.call("thread/goal/set", { threadId: interrupted, origin: "user", status: "paused" });
  await client.call("turn/interrupt", { threadId: interrupted, turnId: requests("interrupt", 2)[0].turn });
  await waitFor(() => events("interrupt", "turn/completed", "interrupted").length === 1, "the goal turn is interrupted");
  await delay(1500);
  view("interrupt: after the interrupt");
  await client.stop();
  trace("summary", { completed: true });
  console.log("All scenarios completed");
} finally {
  for (const server of servers) if (server.exitCode === null && server.signalCode === null) server.kill("SIGKILL");
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  console.log(`Metadata trace: ${tracePath}`);
}
