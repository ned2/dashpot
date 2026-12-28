// What a pending permission ask looks like from inside OpenCode 2.6.7, and
// what Dashpot shows of it, for Issue #527. It drives the pinned release
// against a loopback OpenAI-compatible model fixture, in disposable
// configuration and state, with the background service on a private port, so
// the operator's own OpenCode service is never contacted; the runner proves
// that before it stops anything.
//
// Each scenario is one root session, or one beside its Sub-agent, whose
// `read` (or `glob`) the fixture's configuration has OpenCode ask about. The
// scenarios answer an ask each way OpenCode allows, hold two at once,
// interrupt one, prompt over one, hold a Sub-agent's while its root works and
// after the root's turn ended, delete the asking session, reload the plugins
// over one, and stop and kill the service over one. One asks the person a
// question instead. The fixture's probe plugin reports the events and what
// `ctx.permission.list` answers. The trace is metadata only; the verifier
// checks it against the documented claims.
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

const root = mkdtempSync(path.join(os.tmpdir(), "dashpot-opencode-527-"));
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
const install = (source) => {
  const dist = path.join(root, "dist");
  const venv = path.join(root, "venv");
  execFileSync(uv, ["build", "-q", "--wheel", "-o", dist, source], { stdio: "pipe" });
  const [wheel] = readdirSync(dist).filter((file) => file.endsWith(".whl"));
  execFileSync(uv, ["venv", "-q", "--python", path.join(checkout, ".venv", "bin", "python"), venv], { stdio: "pipe" });
  execFileSync(uv, ["pip", "install", "-q", "--offline", "--python", path.join(venv, "bin", "python"), path.join(dist, wheel)], { stdio: "pipe" });
  const directory = execFileSync(path.join(venv, "bin", "python"), ["-c", "import dashpot, os; print(os.path.dirname(dashpot.__file__))"], { encoding: "utf8" }).trim();
  return { dashpot: path.join(venv, "bin", "dashpot"), directory };
};
const installation = install(checkout);
// The Dashpot sources the run exercises; the installed copies must be them.
const exercised = ["plugins/opencode.js", "sessions/opencode_publish.py", "sessions/opencode_publisher_records.py", "sessions/hook_claims.py",
  "sessions/hook_scan.py", "sessions/hook_publish.py", "sessions/hook_records.py", "sessions/harnesses.py", "sessions/session_identity.py",
  "sessions/work.py", "sessions/agent_runs.py", "sessions/integrate/opencode_plugin.py", "hook.py"];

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
for (let number = 1; number <= 5; number++) {
  const front = { id: `I_fixture_${number}`, number, reference: `issue-${number}`, state: "open", stateReason: null, labels: [], assignees: [],
    author: "fixture", relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null,
    createdAt: "2026-10-01T00:00:00Z", updatedAt: "2026-10-01T00:00:00Z", closedAt: null };
  writeFileSync(path.join(fixture, "issues", `issue-${number}.md`), `---\n${JSON.stringify(front)}\n---\n# Fixture Issue ${number}\n\nBody.\n`);
}
writeFileSync(path.join(fixture, "notes.txt"), "Read by the sessions.\n");
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
writeFileSync(path.join(fixture, "other.txt"), "Read by the sessions.\n");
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
const read = (file = "notes.txt") => ({ name: "read", arguments: { path: file } });
const subagent = (child) => ({ name: "subagent", arguments: { agent: "general", description: "Fixture child", prompt: `PROBE:${child}` } });
// One step is one tool call, or a list of calls the model makes at once.
const sequences = {
  "once": [work("once-bind", "start", "issue-1"), read(), report("once-after", 5000)],
  "reject": [read(), report("reject-after", 3000)],
  "two": [[read(), read("other.txt")], report("two-after", 4000)],
  "tworeject": [[read(), read("other.txt")], report("tworeject-after", 3000)],
  "interrupt": [read()],
  "again": [report("again-after", 3000)],
  "over": [read(), report("over-after", 3000)],
  "over-more": [],
  "kid": [subagent("kid-child"), report("kid-root", 7000)],
  "kid-child": [read(), report("kid-child-after", 5000)],
  "kidstop": [subagent("kidstop-child"), report("kidstop-root", 60000)],
  "kidstop-child": [read()],
  "both": [subagent("both-child"), read("other.txt"), report("both-after", 9000)],
  "both-child": [read(), report("both-child-after", 3000)],
  "question": [{ name: "question", arguments: { questions: [{ question: "Which?", header: "Which", options: [{ label: "One", description: "The first" }, { label: "Two", description: "The second" }] }] } }, report("question-after", 3000)],
  "idle": [],
  "delete": [read()],
  "always": [{ name: "glob", arguments: { pattern: "*.txt" } }, report("always-after", 3000)],
  "twoalways": [[read(), read("other.txt")], report("twoalways-after", 3000)],
};
for (const round of ["reloadone", "reloadtwo", "stop", "kill"]) {
  sequences[round] = [read(), report(`${round}-after`, 12000)];
  sequences[`${round}-parent`] = [subagent(`${round}-child`)];
  sequences[`${round}-child`] = [read(), report(`${round}-child-after`, 12000)];
}
// The roots a restart cuts off hold Issue work, so observing between the stop
// and the start prunes neither's record; the resumed one opts in again, and
// then asks again.
const bound = { stop: ["issue-2", "issue-3"], kill: ["issue-4", "issue-5"] };
// A run that holds Issue work names its process, so its session is known by it.
const holders = { "issue-1": "once", "issue-2": "stop", "issue-3": "stop-parent", "issue-4": "kill", "issue-5": "kill-parent" };
for (const [round, [issue, parents]] of Object.entries(bound)) {
  sequences[round] = [work(`${round}-bind`, "start", issue), read(), work(`${round}-rebind`, "start", issue), report(`${round}-after`, 12000), read()];
  sequences[`${round}-parent`].unshift(work(`${round}-parent-bind`, "start", parents));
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
  const tools = titled ? [] : [(sequences[label] ?? [])[step] ?? []].flat();
  const lastAssistant = messages.findLastIndex((message) => message.role === "assistant");
  trace("model.request", { label, step, tools: tools.map((tool) => tool.name), titled, sessionID: req.headers["x-opencode-session-id"] ?? null,
    // What OpenCode added to the turn, and what it says of the tool that asked.
    appended: titled ? undefined : messages.slice(anchor + 1).filter((message) => message.role === "user").map((message) => retained(text(message)).slice(0, 300)),
    results: titled ? undefined : messages.slice(lastAssistant + 1).filter((message) => message.role === "tool").map((message) => retained(text(message)).slice(0, 300)) });
  res.writeHead(200, { "content-type": "text/event-stream" });
  const chunk = (delta, finish = null) => res.write("data: " + JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture", choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n");
  if (tools.length) chunk({ role: "assistant", tool_calls: tools.map((tool, index) => ({ index, id: `call_${label}_${step}_${index}`, type: "function", function: { name: tool.name, arguments: JSON.stringify(tool.arguments) } })) });
  else chunk({ role: "assistant", content: titled ? "Fixture title" : "Fixture complete." });
  chunk({}, tools.length ? "tool_calls" : "stop");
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
  permissions: [{ action: "*", resource: "*", effect: "allow" }, { action: "read", resource: "*", effect: "ask" }, { action: "glob", resource: "*", effect: "ask" }],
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
const readJson = (file) => { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return null; } };
const storeOf = (worktree) => path.join(worktree, ".dashpot", "state", "sessions");
const known = {};
const nameOf = (id) => Object.keys(known).find((name) => known[name] === id) ?? id;
// What a person's dashboard reads of each session, beside its hook record.
const observe = (label) => {
  const result = run(installation.dashpot, ["--json"]);
  let snapshot = null;
  try { snapshot = JSON.parse(result.stdout); } catch {}
  const runs = (snapshot?.agentRuns ?? []).map(({ processOrSession, state, issueId, turnStartedAt, askedAt, orphaned }) => {
    const issue = issueId?.replace("I_fixture_", "issue-") ?? null;
    return { session: holders[issue] ?? nameOf(processOrSession.split(" ")[0]), state, issue, turnStartedAt, askedAt, orphaned };
  });
  const hooks = {};
  for (const worktree of worktrees) for (const [name, id] of Object.entries(known)) {
    const record = readJson(path.join(storeOf(worktree), `${id}.json`));
    if (record) hooks[name] = { state: record.state, event: record.event, pid: record.sessionProcess?.pid ?? null, subagents: (record.liveSubagents ?? []).map(nameOf),
      asks: Object.entries(record.permissionAsks ?? {}).map(([id, ask]) => ({ id, agent: ask.agentId ? nameOf(ask.agentId) : null })),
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
  env.SPIKE_DASHPOT = installation.dashpot;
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
const reply = async (name, requestID, decision) => {
  const answer = await request("POST", `/api/session/${known[name]}/permission/${requestID}/reply`, { decision });
  trace("reply", { name, requestID, decision, status: answer.status });
  assert.equal(answer.status, 204, JSON.stringify(answer.body));
};
const asked = async (name, count = 1) => {
  await waitFor(async () => (await asks(name)).length === count, `${name}: ${count} asks`);
  return (await asks(name)).map((ask) => ask.id);
};
// The Sub-agent a scenario starts, from the model request its prompt makes.
const childOf = async (name) => {
  const found = () => records.find((record) => record.kind === "model.request" && record.label === name && !record.titled)?.sessionID;
  await waitFor(found, `${name} started`);
  known[name] = found();
  trace("session", { name, sessionID: known[name], child: true });
};
// What Dashpot shows, beside OpenCode's own answers for the sessions named.
const look = async (label, ...names) => {
  await delay(1500);
  // A loaded machine's helpers can be slower than that. This waits a little for
  // the hook records to hold the asks OpenCode does, and observes either way.
  const agreed = async () => {
    const open = (await Promise.all(names.map((name) => asks(name)))).flat().map((ask) => ask.id);
    const kept = worktrees.flatMap((worktree) => names.flatMap((name) => Object.keys(readJson(path.join(storeOf(worktree), `${known[name]}.json`))?.permissionAsks ?? {})));
    return JSON.stringify(open.toSorted()) === JSON.stringify(kept.toSorted());
  };
  await waitFor(agreed, label, 5000).catch(() => {});
  const active = (await request("GET", "/api/session/active")).body ?? {};
  const sessions = {};
  for (const name of names) sessions[name] = { active: known[name] in active, asks: (await asks(name)).map((ask) => ask.id) };
  trace("sessions", { label, sessions });
  observe(label);
};
const settled = async (...names) => { for (const name of names) await idle(name); await look(`${names[0]}-ended`, ...names); };
const interrupt = (name) => api("POST", `/api/session/${known[name]}/interrupt`);

const scenarios = {
  async once() {
    await session("once", treeA);
    await send("once", "once");
    const [ask] = await asked("once");
    await look("once-asked", "once");
    await reply("once", ask, "once");
    await waitFor(() => command("once-after", "start"), "once goes on");
    await look("once-replied", "once");
    await settled("once");
  },
  async reject() {
    await session("reject", treeA);
    await send("reject", "reject");
    const [ask] = await asked("reject");
    await look("reject-asked", "reject");
    await reply("reject", ask, "reject");
    await settled("reject");
  },
  async two() {
    await session("two", treeA);
    await send("two", "two");
    const [first, second] = await asked("two", 2);
    await look("two-asked", "two");
    await reply("two", first, "once");
    await look("two-one-left", "two");
    await reply("two", second, "once");
    await waitFor(() => command("two-after", "start"), "two goes on");
    await look("two-replied", "two");
    await settled("two");
  },
  async tworeject() {
    await session("tworeject", treeA);
    await send("tworeject", "tworeject");
    const [first] = await asked("tworeject", 2);
    await look("tworeject-asked", "tworeject");
    await reply("tworeject", first, "reject");
    await settled("tworeject");
  },
  async interrupt() {
    await session("interrupt", treeA);
    await send("interrupt", "interrupt");
    await asked("interrupt");
    await look("interrupt-asked", "interrupt");
    await interrupt("interrupt");
    await settled("interrupt");
    await send("interrupt", "again");
    await waitFor(() => command("again-after", "start"), "the interrupted session works again");
    await look("interrupt-again", "interrupt");
    await idle("interrupt");
  },
  // A person types a prompt while the ask waits.
  async over() {
    await session("over", treeA);
    await send("over", "over");
    const [ask] = await asked("over");
    await send("over", "over-more");
    await look("over-prompted", "over");
    for (const { id } of await asks("over")) await reply("over", id, "once");
    trace("over", { ask });
    await settled("over");
  },
  async kid() {
    await session("kid", treeA);
    await send("kid", "kid");
    await childOf("kid-child");
    const [ask] = await asked("kid-child");
    await waitFor(() => command("kid-root", "start"), "the root works on");
    await look("kid-root-working", "kid", "kid-child");
    await waitFor(() => command("kid-root"), "the root's command ends");
    await idle("kid");
    await look("kid-root-ended", "kid", "kid-child");
    await reply("kid-child", ask, "once");
    await waitFor(() => command("kid-child-after", "start"), "the Sub-agent goes on");
    await look("kid-replied", "kid", "kid-child");
    await idle("kid-child");
    await delay(1000);
    await settled("kid", "kid-child");
  },
  // The root is interrupted, and then its Sub-agent, while the latter asks.
  async kidstop() {
    await session("kidstop", treeA);
    await send("kidstop", "kidstop");
    await childOf("kidstop-child");
    await asked("kidstop-child");
    await waitFor(() => command("kidstop-root", "start"), "the root works on");
    await interrupt("kidstop");
    await idle("kidstop");
    await look("kidstop-root-interrupted", "kidstop", "kidstop-child");
    await interrupt("kidstop-child");
    await idle("kidstop-child");
    await look("kidstop-child-interrupted", "kidstop", "kidstop-child");
    await settled("kidstop", "kidstop-child");
  },
  async both() {
    await session("both", treeA);
    await send("both", "both");
    await childOf("both-child");
    const [childs] = await asked("both-child");
    const [roots] = await asked("both");
    await look("both-asked", "both", "both-child");
    await reply("both", roots, "once");
    await waitFor(() => command("both-after", "start"), "the root goes on");
    await look("both-child-left", "both", "both-child");
    await reply("both-child", childs, "once");
    await waitFor(() => command("both-child-after", "start"), "the Sub-agent goes on");
    await look("both-replied", "both", "both-child");
    await idle("both-child");
    await delay(1000);
    await settled("both", "both-child");
  },
  async question() {
    await session("question", treeA);
    for (const how of ["answered", "cancelled"]) {
      await send("question", "question");
      const forms = async () => (await request("GET", `/api/session/${known.question}/form`)).body;
      await waitFor(async () => (await forms())?.length === 1, "the question is asked");
      const [form] = await forms();
      await look(`question-${how}-asked`, "question");
      const route = `/api/session/${known.question}/form/${form.id}`;
      const answer = how === "answered" ? await request("POST", `${route}/reply`, { answer: { q0: "One" } }) : await request("DELETE", route);
      trace("form", { how, formID: form.id, status: answer.status });
      await idle("question");
    }
    await settled("question");
  },
  // An ask a client opens over HTTP, in a session with no turn running.
  async idle() {
    await session("idle", treeA);
    await prompt("idle", "idle");
    const waiting = request("POST", `/api/session/${known.idle}/permission`, { action: "read", resources: ["notes.txt"] }).catch(() => null);
    await Promise.race([waiting, delay(3000)]);
    const open = await asks("idle");
    await look("idle-asked", "idle");
    trace("idle", { asks: open.length });
    for (const { id } of open) await reply("idle", id, "once");
    await settled("idle");
  },
  async delete() {
    await session("delete", treeA);
    await send("delete", "delete");
    await asked("delete");
    await look("delete-asked", "delete");
    trace("deleted", { status: (await request("DELETE", `/api/session/${known.delete}`)).status });
    await delay(1500);
    observe("delete-deleted");
  },
  async always() {
    await session("always", treeA);
    await send("always", "always");
    const [ask] = await asked("always");
    await look("always-asked", "always");
    await reply("always", ask, "always");
    await waitFor(() => command("always-after", "start"), "always goes on");
    await look("always-replied", "always");
    await settled("always");
  },
  async twoalways() {
    await session("twoalways", treeA);
    await send("twoalways", "twoalways");
    const [first] = await asked("twoalways", 2);
    await look("twoalways-asked", "twoalways");
    await reply("twoalways", first, "always");
    await waitFor(() => command("twoalways-after", "start"), "twoalways goes on");
    await look("twoalways-replied", "twoalways");
    await settled("twoalways");
  },
};
// A root's ask and a Sub-agent's whose root's turn has ended, both open when
// the plugins reload or the service goes.
const open = async (round, directory) => {
  await session(round, directory);
  await session(`${round}-parent`, directory);
  await send(`${round}-parent`, `${round}-parent`);
  await childOf(`${round}-child`);
  await asked(`${round}-child`);
  await idle(`${round}-parent`);
  await send(round, round);
  await asked(round);
  await look(`${round}-asked`, round, `${round}-parent`, `${round}-child`);
};
const reload = async (round, directory) => {
  trace("scenario", { name: round });
  await open(round, directory);
  const before = registrations();
  trace("reload", { label: round, ...cli(["reload"]) });
  await soft(() => registrations() > before, `${round}: instances registered again`, 15000);
  await delay(2500);
  await look(`${round}-reloaded`, round, `${round}-parent`, `${round}-child`);
  for (const name of [round, `${round}-child`]) for (const { id } of await asks(name)) await reply(name, id, "once");
  await look(`${round}-replied`, round, `${round}-parent`, `${round}-child`);
  await idle(`${round}-child`);
  await delay(1000);
  await settled(round, `${round}-parent`, `${round}-child`);
};
const restart = async (round, how) => {
  trace("scenario", { name: round, how });
  await open(round, treeB);
  await stopService(round, how);
  observe(`${round}-stopped`);
  await startService(`${round}-restarted`);
  // OpenCode loads a location when something asks for one of its sessions.
  await soft(() => command(`${round}-after`, "start"), `${round}: the asking turn goes on`, 30000);
  await look(`${round}-resumed`, round, `${round}-parent`, `${round}-child`);
  const [again] = await asked(round);
  await look(`${round}-asked-again`, round);
  await reply(round, again, "once");
  await idle(`${round}-child`);
  await delay(1000);
  await settled(round, `${round}-parent`, `${round}-child`);
};
const integrate = () => {
  const result = run(installation.dashpot, ["integrate", "opencode"]);
  trace("integrate", { status: result.status, stderr: result.stderr, plugin: sha256(path.join(configHome, "plugins", "dashpot.js")) });
  assert.equal(result.status, 0, result.stderr);
};

try {
  const { directory: installed } = installation;
  trace("environment", { version, platform: os.platform(), arch: os.arch(), node: process.version, binarySHA256: sha256(binary), servicePort,
    dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    installedMatchesSource: exercised.every((file) => sha256(path.join(installed, file)) === sha256(path.join(checkout, "src", "dashpot", file))),
    sourceSHA256: Object.fromEntries([
      ...["run.mjs", "verify.mjs", "command.mjs", "probe-plugin.js", "ancestry.mjs"].map((file) => [file, path.join(here, file)]),
      ...exercised.map((file) => [`src/dashpot/${file}`, path.join(checkout, "src", "dashpot", file)]),
    ].map(([name, file]) => [name, sha256(file)])) });
  integrate();
  await startService("first");
  // One location is loaded for the first reload, and two for the second.
  await reload("reloadone", treeA);
  await reload("reloadtwo", treeB);
  for (const [name, play] of Object.entries(scenarios)) {
    if (["always", "twoalways"].includes(name)) continue;
    trace("scenario", { name });
    await play();
  }
  await restart("stop", "cli");
  await restart("kill", "SIGKILL");
  // Last, since the rule an `always` saves answers every later ask of its kind.
  for (const name of ["always", "twoalways"]) {
    trace("scenario", { name });
    await scenarios[name]();
  }
  outcomes("all");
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
