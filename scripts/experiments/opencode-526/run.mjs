// What a restart of OpenCode's shared service does to the turns it cuts off,
// and what Dashpot shows of them, for Issue #526 on OpenCode 2.6.7.
// It drives the pinned release against a loopback OpenAI-compatible model
// fixture, in disposable configuration and state, with the background service
// on a private port, so the operator's own OpenCode service is never
// contacted; the runner proves that before it stops anything.
//
// It runs one scenario three times: with the Dashpot this checkout's change
// started from (`before`), and with this checkout's, after `opencode service
// stop` (`after`) and after a SIGKILL (`killed`). In each, session B holds a
// shell, session P holds one beside a background Sub-agent that does, session H
// waits on a permission ask, session I was interrupted and session E is idle
// when the service stops; the service starts again, and B's resumed turn runs
// `dashpot work start` as its first command. The fixture's probe plugin reports what OpenCode
// offers a plugin at setup. The trace is metadata only; the verifier checks it
// against the documented claims.
//
// Usage: TMPDIR=<private dir> setsid -f node run.mjs <opencode 2.6.7> > log 2>&1
// The binary is an absolute path. It is done when it prints "All scenarios
// completed". SPIKE_REMOVE_FIXTURE=1 deletes the fixture afterwards.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, readlinkSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, inFixture } from "./ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
// The revision the `before` round installs: this change's review base.
const BASELINE = "134062b25bdb404547c791e9693db6313b46f6a9";
// A harness above the runner would be an ancestor of every process the run
// starts, and the Host Process Dashpot finds for one it does not recognise,
// so the runner refuses to start below one; `setsid -f` detaches it.
const above = [];
for (let pid = process.ppid; pid > 1 && above.length < 64;) { try { const entry = describe(pid); above.push(entry); pid = entry.ppid; } catch { break; } }
const host = above.find((entry) => /^(claude|codex|opencode|opencode2|opencode\.exe)$/.test(entry.comm) || /\/claude\/versions\//.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
const [binary] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the OpenCode 2.6.7 binary");
const uv = execFileSync("sh", ["-c", "command -v uv"], { encoding: "utf8" }).trim();

const root = mkdtempSync(path.join(os.tmpdir(), "dashpot-opencode-526-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const treeA = path.join(root, "repository.worktrees", "a");
const treeB = path.join(root, "repository.worktrees", "b");
const worktrees = [fixture, treeA, treeB];
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const retained = (text) => text.replaceAll(path.dirname(binary), "$BINARY_DIR").replaceAll(root, "$ROOT").replaceAll(path.dirname(root), "$TMPDIR")
  .replaceAll(here, "$EXPERIMENT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const sha256 = (file) => !existsSync(file) ? null : createHash("sha256").update(readFileSync(file)).digest("hex");

// Dashpot built from a source tree and installed outside every Worktree, as a
// person's installation is; its helper is what the plugin is bound to.
const install = (name, source) => {
  const dist = path.join(root, `dist-${name}`);
  const venv = path.join(root, `venv-${name}`);
  execFileSync(uv, ["build", "-q", "--wheel", "-o", dist, source], { stdio: "pipe" });
  const [wheel] = readdirSync(dist).filter((file) => file.endsWith(".whl"));
  execFileSync(uv, ["venv", "-q", "--python", path.join(checkout, ".venv", "bin", "python"), venv], { stdio: "pipe" });
  execFileSync(uv, ["pip", "install", "-q", "--offline", "--python", path.join(venv, "bin", "python"), path.join(dist, wheel)], { stdio: "pipe" });
  const directory = execFileSync(path.join(venv, "bin", "python"), ["-c", "import dashpot, os; print(os.path.dirname(dashpot.__file__))"], { encoding: "utf8" }).trim();
  return { name, dashpot: path.join(venv, "bin", "dashpot"), directory };
};
const baselineSource = path.join(root, "baseline");
mkdirSync(baselineSource, { recursive: true });
execFileSync("sh", ["-c", 'git -C "$1" archive "$2" | tar -x -C "$3"', "sh", checkout, BASELINE, baselineSource], { stdio: "pipe" });
const installations = { before: install("before", baselineSource), after: install("after", checkout) };
// The Dashpot sources the run exercises; the installed copies must be them.
const exercised = ["plugins/opencode.js", "sessions/opencode_publish.py", "sessions/opencode_publisher_records.py", "sessions/hook_claims.py",
  "sessions/hook_scan.py", "sessions/hook_publish.py", "sessions/hook_records.py", "sessions/harnesses.py", "sessions/session_identity.py",
  "sessions/work.py", "sessions/integrate/opencode_plugin.py", "hook.py"];

const env = {
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  SHELL: "/bin/bash",
  LANG: "C.UTF-8",
  OPENCODE_DISABLE_AUTOUPDATE: "1",
  OPENCODE_DISABLE_MODELS_FETCH: "1",
  OPENCODE_DISABLE_PROJECT_CONFIG: "1",
  // Nothing but loopback is reachable: a model OpenCode chose over the
  // fixture's would otherwise be a hosted one.
  HTTP_PROXY: "http://127.0.0.1:9", HTTPS_PROXY: "http://127.0.0.1:9", http_proxy: "http://127.0.0.1:9", https_proxy: "http://127.0.0.1:9",
  NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost",
  // Sessions outside a configured checkout would publish here.
  DASHPOT_STATE_DIR: path.join(root, "dashpot-state"),
};
const bin = path.join(env.HOME, ".opencode", "bin");
const configHome = path.join(env.XDG_CONFIG_HOME, "opencode");
for (const dir of [fixture, env.HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, bin, path.join(configHome, "plugins")]) mkdirSync(dir, { recursive: true });
const opencode = path.join(bin, "opencode");
// A copy, so the fixture's mode change never reaches the given binary (#701).
copyFileSync(binary, opencode);
chmodSync(opencode, 0o755);
env.PATH = `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`;
const version = execFileSync(opencode, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, "opencode v2.6.7", `unexpected OpenCode version: ${version}`);

// A Dashpot Project with a markdown Issue Source, and two linked Worktrees.
mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"), { recursive: true });
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "fixture",
  repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
for (let number = 1; number <= 15; number++) {
  const front = { id: `I_fixture_${number}`, number, reference: `issue-${number}`, state: "open", stateReason: null, labels: [], assignees: [],
    author: "fixture", relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null,
    createdAt: "2026-10-01T00:00:00Z", updatedAt: "2026-10-01T00:00:00Z", closedAt: null };
  writeFileSync(path.join(fixture, "issues", `issue-${number}.md`), `---\n${JSON.stringify(front)}\n---\n# Fixture Issue ${number}\n\nBody.\n`);
}
writeFileSync(path.join(fixture, "notes.txt"), "Read by session H.\n");
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "a", treeA);
git("worktree", "add", "-b", "b", treeB);

const listen = async (handler) => {
  const server = http.createServer(async (req, res) => {
    try { await handler(req, res); } catch (error) {
      trace("server.error", { path: req.url, error: retained(String(error?.stack ?? error)).slice(0, 1000) });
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
  trace(new URL(req.url, "http://fixture").pathname === "/probe" ? "probe" : "command", await body(req));
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The fixture model: the latest `PROBE:<label>` of a user message selects a
// tool sequence, and each assistant message since then took one step of it, so
// a resumed turn goes on with the step after the one the restart cut off.
const commandScript = path.join(here, "command.mjs");
const shell = (command) => ({ name: "shell", arguments: { command } });
const report = (label, hold = 0) => shell(`node ${commandScript} ${label} ${hold}`);
const work = (label, ...args) => shell(`node ${commandScript} ${label} 0 -- work ${args.join(" ")}`);
const ROUNDS = { before: 0, after: 5, killed: 10 };
const sequences = {};
for (const [round, first] of Object.entries(ROUNDS)) {
  const issue = Object.fromEntries(["b", "p", "h", "i", "e"].map((name, index) => [name, `issue-${first + index + 1}`]));
  for (const name of ["b", "p", "e"]) sequences[`${round}-${name}-bind`] = [work(`${round}-${name}-bind`, "start", issue[name])];
  sequences[`${round}-b-long`] = [report(`${round}-b-cut`, 60000), work(`${round}-b-resumed-start`, "start", issue.b), report(`${round}-b-resumed`, 6000),
    work(`${round}-b-resumed-show`, "show"), report(`${round}-b-reload`, 9000), report(`${round}-b-last`)];
  sequences[`${round}-p-long`] = [{ name: "subagent", arguments: { agent: "general", description: "Fixture child", prompt: `PROBE:${round}-child` } }, report(`${round}-p-cut`, 60000)];
  sequences[`${round}-child`] = [report(`${round}-child-cut`, 60000), report(`${round}-child-resumed`, 3000)];
  sequences[`${round}-h-ask`] = [work(`${round}-h-bind`, "start", issue.h), { name: "read", arguments: { path: "notes.txt" } }, report(`${round}-h-resumed`, 8000)];
  sequences[`${round}-i-hold`] = [work(`${round}-i-bind`, "start", issue.i), report(`${round}-i-cut`, 60000)];
  sequences[`${round}-b-fresh`] = [work(`${round}-b-fresh-start`, "start", issue.b)];
}
const text = (message) => typeof message.content === "string" ? message.content : JSON.stringify(message.content ?? "");
const probes = (message) => [...text(message).matchAll(/PROBE:([a-z0-9-]+)/g)].map((match) => match[1]);
const model = await listen(async (req, res) => {
  const payload = await body(req);
  const messages = payload.messages ?? [];
  const anchor = messages.findLastIndex((message) => message.role === "user" && probes(message).length);
  const label = anchor >= 0 ? probes(messages[anchor]).at(-1) : null;
  const titled = /title generator/i.test(JSON.stringify(messages.filter((message) => message.role === "system"))) || !(payload.tools ?? []).length;
  const step = messages.slice(anchor + 1).filter((message) => message.role === "assistant").length;
  const tool = titled ? undefined : (sequences[label] ?? [])[step];
  const lastAssistant = messages.findLastIndex((message) => message.role === "assistant");
  trace("model.request", { label, step, tool: tool?.name ?? null, titled, sessionID: req.headers["x-opencode-session-id"] ?? null,
    // What the restarted service added to the turn, and what it says of the
    // tool the restart cut off.
    appended: titled ? undefined : messages.slice(anchor + 1).filter((message) => message.role === "user").map((message) => retained(text(message)).slice(0, 300)),
    results: titled ? undefined : messages.slice(lastAssistant + 1).filter((message) => message.role === "tool").map((message) => retained(text(message)).slice(0, 300)) });
  res.writeHead(200, { "content-type": "text/event-stream" });
  const chunk = (delta, finish = null) => res.write("data: " + JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture", choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n");
  if (tool) chunk({ role: "assistant", tool_calls: [{ index: 0, id: `call_${label}_${step}`, type: "function", function: { name: tool.name, arguments: JSON.stringify(tool.arguments) } }] });
  else chunk({ role: "assistant", content: titled ? "Fixture title" : "Fixture complete." });
  chunk({}, tool ? "tool_calls" : "stop");
  res.end("data: [DONE]\n\n");
});

const freePort = async () => {
  const server = net.createServer().listen(0, "127.0.0.1");
  await once(server, "listening");
  const { port } = server.address();
  server.close();
  return port;
};
const servicePort = await freePort();
const password = "fixture-password";
writeFileSync(path.join(configHome, "service.json"), JSON.stringify({ hostname: "127.0.0.1", port: servicePort, password }));
writeFileSync(path.join(configHome, "opencode.json"), JSON.stringify({
  model: "loop/fixture", update: "disable", share: "disabled", snapshots: false, lsp: false, formatter: false,
  providers: { loop: { name: "Loop", package: "aisdk:@ai-sdk/openai-compatible",
    settings: { baseURL: model.url + "/v1", apiKey: "fixture-unused" },
    models: { fixture: { name: "Fixture", capabilities: { tools: true, input: ["text"], output: ["text"] }, limit: { context: 128000, output: 4096 } } } } },
  permissions: [{ action: "*", resource: "*", effect: "allow" }, { action: "read", resource: "*", effect: "ask" }],
}, null, 2));
writeFileSync(path.join(configHome, "plugins", "probe.js"), readFileSync(path.join(here, "probe-plugin.js"), "utf8").replace("__SPIKE_SINK__", sink.url));

// --- Observation -------------------------------------------------------------

const run = (command, args, { cwd = fixture } = {}) => {
  const result = spawnSync(command, args, { cwd, env, encoding: "utf8", timeout: 60000 });
  return { status: result.status, stdout: retained(result.stdout ?? ""), stderr: retained(result.stderr ?? "").slice(-1500) };
};
const cli = (args) => {
  // Every `opencode` command of the run: the fixture's copy, in the fixture's
  // configuration and state.
  assert([env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_STATE_HOME, opencode].every((item) => item.startsWith(root + path.sep)), "the fixture's environment");
  return { args, ...run(opencode, args) };
};
let current = installations.before;
const readJson = (file) => { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return null; } };
const storeOf = (worktree) => path.join(worktree, ".dashpot", "state", "sessions");
const known = {};
const nameOf = (id) => Object.keys(known).find((name) => known[name] === id) ?? id;
// What a person's dashboard reads of each session, beside its hook record.
const observe = (label) => {
  const result = run(current.dashpot, ["--json"]);
  let snapshot = null;
  try { snapshot = JSON.parse(result.stdout); } catch {}
  // A run holding Issue work names its server and its Issue, and each round's
  // Issues are its own; any other run names its session.
  const runs = (snapshot?.agentRuns ?? []).map(({ processOrSession, state, issueId, workingDirectory, orphaned }) =>
    ({ session: String(processOrSession).replace(/^(ses_\w+).*$/, (_, id) => nameOf(id)), state, issue: issueId?.replace("I_fixture_", "issue-") ?? null, workingDirectory, orphaned }));
  const hooks = {};
  for (const worktree of worktrees) for (const [name, id] of Object.entries(known)) {
    const record = readJson(path.join(storeOf(worktree), `${id}.json`));
    if (record) hooks[name] = { state: record.state, event: record.event, pid: record.sessionProcess?.pid ?? null, subagents: (record.liveSubagents ?? []).map(nameOf),
      unobservable: record.sessionProcessUnobservable ?? null };
  }
  return trace("observation", { label, error: snapshot ? null : result.stderr, runs, hooks });
};
// Every helper run the fixture's Dashpot recorded in its Event Log, flattened.
const helperRuns = () => {
  const events = [];
  for (const directory of [...worktrees.map((worktree) => path.join(worktree, ".dashpot", "state", "events")), path.join(env.XDG_STATE_HOME, "dashpot", "events"), path.join(env.DASHPOT_STATE_DIR, "events")]) {
    let names = [];
    try { names = readdirSync(directory); } catch { continue; }
    for (const name of names) for (const line of readFileSync(path.join(directory, name), "utf8").split("\n")) {
      if (!line) continue;
      const flat = {};
      const merge = (value) => { for (const [key, item] of Object.entries(value)) { if (item && typeof item === "object" && !Array.isArray(item)) merge(item); else flat[key] = item; } };
      try { merge(JSON.parse(line)); } catch { continue; }
      if (String(flat["dashpot.process.kind"] ?? "").startsWith("hook:opencode")) events.push(flat);
    }
  }
  return events;
};
const registrations = () => helperRuns().filter((event) => event["event.name"] === "process.end" && event["dashpot.process.kind"] === "hook:opencode:register").length;
const outcomes = (label) => trace("outcomes", { label, outcomes: helperRuns().filter((event) => event["event.name"] === "hook.outcome").map((event) => ({
  time: Date.parse(event.time), kind: event["dashpot.process.kind"], event: event["dashpot.hook.event"] ?? null, result: event["dashpot.outcome.result"],
  reason: event["dashpot.hook.reason"] ?? null, state: event["dashpot.agent_session.state"] ?? null, session: nameOf(event["dashpot.agent_session.id"] ?? null) }))
  .toSorted((one, other) => one.time - other.time) });
const command = (label, phase = "end") => records.find((record) => record.kind === "command" && record.label === label && record.phase === phase);
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (await predicate()) return; await delay(50); }
  throw new Error(`Timed out: ${label}`);
};
const soft = async (predicate, label, timeout) => {
  try { await waitFor(predicate, label, timeout); return true; } catch (error) { trace("missing", { label, error: String(error.message) }); return false; }
};
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && inFixture(name, env.XDG_CONFIG_HOME))
  .flatMap((name) => { try { return [describe(Number(name))]; } catch { return []; } });
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };
const listeningPorts = (pid) => {
  const inodes = new Set();
  for (const fd of readdirSync(`/proc/${pid}/fd`)) {
    try { const inode = readlinkSync(`/proc/${pid}/fd/${fd}`).match(/^socket:\[(\d+)\]$/)?.[1]; if (inode) inodes.add(inode); } catch {}
  }
  return ["tcp", "tcp6"].flatMap((table) => readFileSync(`/proc/net/${table}`, "utf8").trim().split("\n").slice(1).map((line) => line.trim().split(/\s+/))
    .filter((fields) => fields[3] === "0A" && inodes.has(fields[9])).map((fields) => parseInt(fields[1].split(":")[1], 16)));
};

// --- The background service ----------------------------------------------------

const registration = () => readJson(path.join(env.XDG_STATE_HOME, "opencode", "service.json"));
const service = { url: `http://127.0.0.1:${servicePort}`, pid: null };
const authorization = "Basic " + Buffer.from(`opencode:${password}`).toString("base64");
const request = async (method, route, data) => {
  const response = await fetch(service.url + route, { method, headers: { "content-type": "application/json", authorization },
    body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(120000) });
  const raw = await response.text();
  let parsed = null;
  try { parsed = raw ? JSON.parse(raw) : null; } catch { parsed = raw.slice(0, 500); }
  return { status: response.status, body: parsed?.data ?? parsed };
};
const api = async (method, route, data) => {
  const answer = await request(method, route, data);
  assert(answer.status >= 200 && answer.status < 300, `${method} ${route}: ${answer.status} ${JSON.stringify(answer.body).slice(0, 700)}`);
  return answer.body;
};
const startService = async (label) => {
  // The service hands its environment to the shells it runs.
  env.SPIKE_DASHPOT = current.dashpot;
  const startedAt = Date.now();
  const started = cli(["service", "start"]);
  await waitFor(() => registration() && alive(registration().pid), `${label}: service registered`);
  await waitFor(async () => (await request("GET", "/api/info").catch(() => null))?.status === 200, `${label}: service ready`);
  service.pid = registration().pid;
  // The proof that every later stop reaches the fixture's service alone: the
  // registered process has the fixture's environment, runs the fixture's copy
  // of the binary, and listens on the private port.
  const isolated = { environment: inFixture(service.pid, env.XDG_CONFIG_HOME), executable: readlinkSync(`/proc/${service.pid}/exe`) === opencode,
    port: listeningPorts(service.pid).includes(servicePort) };
  trace("service.start", { label, startedAt, ...started, pid: service.pid, isolated });
  assert(Object.values(isolated).every(Boolean), `${label}: the service found is not the fixture's: ${JSON.stringify(isolated)}`);
};
const stopService = async (label, how) => {
  const pid = service.pid;
  assert(pid && inFixture(pid, env.XDG_CONFIG_HOME), "only the fixture's service is stopped");
  const stoppedAt = Date.now();
  const stopped = how === "cli" ? cli(["service", "stop"]) : (process.kill(pid, how), {});
  await waitFor(() => !alive(pid), `${label}: service exit`, 20000);
  // Shells a killed service leaves running are the fixture's own.
  const left = fixtureProcesses().filter((entry) => entry.pid !== process.pid);
  for (const entry of left) try { process.kill(entry.pid, "SIGKILL"); } catch {}
  await delay(1000);
  service.pid = null;
  trace("service.stop", { label, how, pid, stoppedAt, ...stopped, left: left.map((entry) => entry.comm) });
};
const session = async (name, directory) => {
  const made = await api("POST", "/api/session", { title: name, location: { directory }, model: { id: "fixture", providerID: "loop" } });
  known[name] = made.id;
  trace("session", { name, sessionID: made.id, directory });
};
const send = (name, label) => api("POST", `/api/session/${known[name]}/prompt`, { text: `PROBE:${label}` });
const idle = (name) => request("POST", `/api/experimental/session/${known[name]}/wait`, {});
const prompt = async (name, label) => { await send(name, label); await idle(name); };
const asks = async (name) => { const answer = await request("GET", `/api/session/${known[name]}/permission`); return Array.isArray(answer.body) ? answer.body : []; };
// OpenCode's own answers: the sessions it is running, and each session's times.
const sessions = async (label, round) => {
  const active = (await request("GET", "/api/session/active")).body ?? {};
  const found = {};
  for (const [name, id] of Object.entries(known)) {
    if (!name.startsWith(`${round}-`)) continue;
    const item = (await request("GET", `/api/session/${id}`)).body ?? {};
    found[name] = { busy: item.time?.busy ?? null, idle: item.time?.idle ?? null, outcome: item.outcome ?? null, active: id in active, asks: (await asks(name)).length };
  }
  trace("sessions", { label, sessions: found });
};

const scenario = async (round, how) => {
  trace("scenario", { name: round, how, dashpot: current.name, issues: Object.fromEntries(["b", "p", "h", "i", "e"].map((letter, index) => [letter, `issue-${ROUNDS[round] + index + 1}`])) });
  const name = (letter) => `${round}-${letter}`;
  for (const [letter, directory] of [["b", treeA], ["h", treeA], ["i", treeA], ["p", treeB], ["e", treeB]]) await session(name(letter), directory);
  for (const letter of ["b", "p", "e"]) await prompt(name(letter), `${round}-${letter}-bind`);
  await send(name("i"), `${round}-i-hold`);
  await waitFor(() => command(`${round}-i-cut`, "start"), "I holding");
  await api("POST", `/api/session/${known[name("i")]}/interrupt`);
  await idle(name("i"));
  await send(name("h"), `${round}-h-ask`);
  await waitFor(async () => (await asks(name("h"))).length, "H asked");
  await send(name("b"), `${round}-b-long`);
  await send(name("p"), `${round}-p-long`);
  await waitFor(() => ["b", "p", "child"].every((letter) => command(`${round}-${letter}-cut`, "start")), "B, P and P's child holding");
  known[name("child")] = command(`${round}-child-cut`, "start").env.OPENCODE_SESSION_ID;
  await delay(2000);
  await sessions(`${round}-working`, round);
  observe(`${round}-working`);
  await stopService(round, how);
  observe(`${round}-stopped`);
  await startService(`${round}-restarted`);
  if (await soft(() => command(`${round}-b-resumed`, "start"), `${round}: B resumed`, 60000)) {
    await delay(2500);
    await sessions(`${round}-resumed`, round);
    observe(`${round}-resumed`);
  }
  await soft(() => command(`${round}-b-resumed-show`), `${round}: B's resumed work start`, 60000);
  observe(`${round}-bound`);
  // Every instance of the live server set up again while B's turn runs.
  if (await soft(() => command(`${round}-b-reload`, "start"), `${round}: B holding for the reload`, 30000)) {
    const before = registrations();
    trace("reload", { label: round, ...cli(["reload"]) });
    await soft(() => registrations() > before, `${round}: instances registered again`, 15000);
    await delay(2500);
    observe(`${round}-reloaded`);
  }
  for (const letter of ["b", "h", "p"]) await idle(name(letter));
  await delay(2000);
  await sessions(`${round}-ended`, round);
  observe(`${round}-ended`);
  await prompt(name("b"), `${round}-b-fresh`);
  await delay(1000);
  observe(`${round}-fresh`);
  outcomes(round);
};
const integrate = (label) => {
  const result = run(current.dashpot, ["integrate", "opencode"]);
  trace("integrate", { label, status: result.status, stderr: result.stderr, plugin: sha256(path.join(configHome, "plugins", "dashpot.js")) });
  assert.equal(result.status, 0, result.stderr);
};

try {
  const { dashpot: _, directory: installed } = installations.after;
  trace("environment", { version, platform: os.platform(), arch: os.arch(), node: process.version, binarySHA256: sha256(binary), servicePort,
    baseline: BASELINE, baselineSHA256: Object.fromEntries(exercised.map((file) => [`src/dashpot/${file}`, sha256(path.join(installations.before.directory, file))])),
    dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    installedMatchesSource: exercised.every((file) => sha256(path.join(installed, file)) === sha256(path.join(checkout, "src", "dashpot", file))),
    sourceSHA256: Object.fromEntries([
      ...["run.mjs", "verify.mjs", "command.mjs", "probe-plugin.js", "ancestry.mjs"].map((file) => [file, path.join(here, file)]),
      ...exercised.map((file) => [`src/dashpot/${file}`, path.join(checkout, "src", "dashpot", file)]),
    ].map(([name, file]) => [name, sha256(file)])) });
  integrate("before");
  await startService("before");
  await scenario("before", "cli");
  await stopService("between", "cli");
  current = installations.after;
  integrate("after");
  await startService("after");
  await scenario("after", "cli");
  await scenario("killed", "SIGKILL");
  trace("known", { sessions: known });
  trace("done");
  console.log(`All scenarios completed: ${root}`);
} catch (error) {
  trace("failure", { error: retained(String(error?.stack ?? error)) });
  console.error(error);
} finally {
  if (service.pid && alive(service.pid)) try { await stopService("final", "SIGTERM"); } catch {}
  for (const entry of fixtureProcesses()) if (entry.pid !== process.pid) try { process.kill(entry.pid, "SIGKILL"); } catch {}
  await delay(500);
  trace("cleanup", { remaining: fixtureProcesses().filter((entry) => entry.pid !== process.pid).length });
  sink.server.closeAllConnections(); sink.server.close(); model.server.closeAllConnections(); model.server.close();
  console.log(`Metadata trace: ${tracePath}`);
  if (process.env.SPIKE_REMOVE_FIXTURE === "1") rmSync(root, { recursive: true });
  process.exit(0);
}
