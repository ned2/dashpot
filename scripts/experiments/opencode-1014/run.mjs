// The Issue #1014 run, OpenCode's half: whether a session whose server is gone
// is told, once another server takes it up, that its Agent Run is orphaned,
// and which model request first carries the message. It drives a pinned
// OpenCode's shared service against a loopback model fixture, with its own
// service, state and configuration, and this checkout's Dashpot installed
// outside every Worktree. Nothing reaches a hosted model, or the operator's
// service, configuration or credentials.
//
// The service is killed while `cut` and `brief` each hold a shell, and started
// again, which resumes both turns. `cut` goes on with more tool calls, and
// `brief` answers at once. `prompted` and `unbound` were idle, and take their
// next turn from a prompt; `unbound` never held an Issue. `queued` was idle too,
// and its next prompt is queued, not steered. `fresh` is made on the second
// server. Then the service is stopped and started once more.
//
//   env -i PATH="$PATH" setsid -f node run.mjs <absolute OpenCode binary> > log 2>&1
//   node verify.mjs <trace.jsonl> [--strict]
// SPIKE_FIXTURE_PARENT names the directory the fixture is created in (default
// /var/tmp); keep it short, since OpenCode puts a Unix socket below it. The
// run is done when it prints the trace's path.
import { refuseInsideHarness } from "../start-guard.mjs";
refuseInsideHarness();

import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, readlinkSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, inFixture } from "../opencode-163/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const [binary] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the OpenCode 2.7.0 binary");
const uv = execFileSync("sh", ["-c", "command -v uv"], { encoding: "utf8" }).trim();

const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dp-oc-1014-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const treeA = path.join(root, "repository.worktrees", "a");
const treeB = path.join(root, "repository.worktrees", "b");
const treeC = path.join(root, "repository.worktrees", "c");
const worktrees = [fixture, treeA, treeB, treeC];
const tracePath = path.join(root, "trace.jsonl");
const gates = path.join(root, "gates");
const records = [];
const sessions = {};
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const retained = (text) => Object.entries(sessions).reduce((kept, [name, id]) => kept.replaceAll(id, `<${name}>`), text)
  .replaceAll(path.dirname(binary), "$BINARY_DIR").replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(50); }
  throw new Error(`Timed out: ${label}`);
};
const sha256 = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const readJson = (file) => { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return null; } };
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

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
  // Nothing but loopback is reachable.
  HTTP_PROXY: "http://127.0.0.1:9", HTTPS_PROXY: "http://127.0.0.1:9", http_proxy: "http://127.0.0.1:9", https_proxy: "http://127.0.0.1:9",
  NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost",
  DASHPOT_STATE_DIR: path.join(root, "dashpot-state"),
};
const bin = path.join(env.HOME, ".opencode", "bin");
const tools = path.join(root, "bin");
const configHome = path.join(env.XDG_CONFIG_HOME, "opencode");
for (const dir of [fixture, gates, tools, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, bin, configHome]) mkdirSync(dir, { recursive: true });
const opencode = path.join(bin, "opencode");
// A copy, so nothing the fixture does reaches the given binary.
copyFileSync(binary, opencode);
chmodSync(opencode, 0o755);
env.PATH = `${bin}:${tools}:${path.dirname(process.execPath)}:/usr/bin:/bin`;
const version = execFileSync(opencode, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, "opencode v2.7.0", `unexpected OpenCode version: ${version}`);

// Dashpot installed outside every Worktree, as a person's installation is.
const dist = path.join(root, "dist");
const venv = path.join(root, "venv");
execFileSync(uv, ["build", "-q", "--wheel", "-o", dist, checkout], { stdio: "pipe" });
execFileSync(uv, ["venv", "-q", "--python", path.join(checkout, ".venv", "bin", "python"), venv], { stdio: "pipe" });
execFileSync(uv, ["pip", "install", "-q", "--offline", "--python", path.join(venv, "bin", "python"), path.join(dist, readdirSync(dist).find((file) => file.endsWith(".whl")))], { stdio: "pipe" });
const dashpot = path.join(venv, "bin", "dashpot");
symlinkSync(dashpot, path.join(tools, "dashpot"));
const installed = execFileSync(path.join(venv, "bin", "python"), ["-c", "import dashpot, os; print(os.path.dirname(dashpot.__file__))"], { encoding: "utf8" }).trim();

// A Dashpot Project with Local Issues, and three linked Worktrees.
mkdirSync(path.join(fixture, ".dashpot"));
mkdirSync(path.join(fixture, "issues"));
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
for (const number of [1, 2, 3, 4]) {
  const front = { id: `I_fixture_${number}`, number, reference: `issue-${number}`, state: "open", stateReason: null, labels: [], assignees: [], author: "fixture",
    relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null, createdAt: "2026-12-01T00:00:00Z", updatedAt: "2026-12-01T00:00:00Z", closedAt: null };
  writeFileSync(path.join(fixture, "issues", `issue-${number}.md`), `---\n${JSON.stringify(front)}\n---\n# Title of fixture Issue ${number}\n\nBody.\n`);
}
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "-q", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Disposable fixture");
git("worktree", "add", "-q", "-b", "a", treeA);
git("worktree", "add", "-q", "-b", "b", treeB);
git("worktree", "add", "-q", "-b", "c", treeC);

// The fixture model: the latest `PROBE:<label>` of a user message selects a
// sequence of shell commands, and each assistant message since then took one
// step of it, so a resumed turn goes on after the step that was cut off.
// RECOVER stands for the command the latest message from Dashpot names.
const RECOVER = Symbol("recover");
const hold = (label) => `touch ${path.join(gates, label)}; sleep 600`;
const sequences = {
  "prompted-bind": ["dashpot work start issue-1"],
  "cut-bind": ["dashpot work start issue-2"],
  "brief-bind": ["dashpot work start issue-3"],
  "queued-bind": ["dashpot work start issue-4"],
  "cut-hold": [hold("cut-hold"), "echo resumed", RECOVER, "dashpot work show"],
  "brief-hold": [hold("brief-hold")],
  "prompted-recover": [RECOVER, "dashpot work show"],
};
const text = (message) => typeof message.content === "string" ? message.content : (message.content ?? []).map((part) => part.text ?? "").join("\n");
const probe = (message) => text(message).match(/PROBE:([a-z-]+)/)?.[1];
const model = http.createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  const payload = raw ? JSON.parse(raw) : {};
  const messages = payload.messages ?? [];
  const anchor = messages.findLastIndex((message) => message.role === "user" && probe(message));
  const label = anchor >= 0 ? probe(messages[anchor]) : null;
  const titled = !(payload.tools ?? []).length;
  const since = messages.slice(anchor + 1);
  const step = since.filter((message) => message.role === "assistant").length;
  // Every message that names Dashpot, whoever it is from, and where it is
  // beside the prompt.
  const notices = messages.flatMap((message, index) => message.role !== "tool" && message.role !== "assistant" && /Dashpot: /.test(text(message)) ? [{ role: message.role, after: index - anchor, text: text(message) }] : []);
  const planned = titled ? undefined : sequences[label]?.[step];
  const command = planned === RECOVER ? notices.at(-1)?.text.match(/run '(dashpot work start [^']+)'/)?.[1] : planned;
  if (!titled) trace("model.request", { session: Object.keys(sessions).find((name) => sessions[name] === req.headers["x-opencode-session-id"]) ?? null, label, step, messages: messages.length, notices, command: command ?? null,
    missing: planned !== undefined && command === undefined ? true : undefined,
    results: since.filter((message) => message.role === "tool").map((message) => text(message).slice(0, 400)) });
  res.writeHead(200, { "content-type": "text/event-stream" });
  const chunk = (delta, finish = null) => res.write("data: " + JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture", choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n");
  if (command) chunk({ role: "assistant", tool_calls: [{ index: 0, id: `call_${label}_${step}`, type: "function", function: { name: "shell", arguments: JSON.stringify({ command }) } }] });
  else chunk({ role: "assistant", content: titled ? "Fixture title" : "Fixture complete." });
  chunk({}, command ? "tool_calls" : "stop");
  res.end("data: [DONE]\n\n");
});
model.listen(0, "127.0.0.1");
await once(model, "listening");

const free = net.createServer().listen(0, "127.0.0.1");
await once(free, "listening");
const servicePort = free.address().port;
free.close();
const password = randomUUID();
writeFileSync(path.join(configHome, "service.json"), JSON.stringify({ hostname: "127.0.0.1", port: servicePort, password }));
writeFileSync(path.join(configHome, "opencode.json"), JSON.stringify({
  model: "loop/fixture", update: "disable", share: "disabled", snapshots: false, lsp: false, formatter: false,
  permissions: [{ action: "*", resource: "*", effect: "allow" }],
  providers: { loop: { name: "Loop", package: "aisdk:@ai-sdk/openai-compatible", settings: { baseURL: `http://127.0.0.1:${model.address().port}/v1`, apiKey: "fixture-unused" },
    models: { fixture: { name: "Fixture", capabilities: { tools: true, input: ["text"], output: ["text"] }, limit: { context: 128000, output: 4096 } } } } },
}));

// --- The service ---------------------------------------------------------------
const authorization = "Basic " + Buffer.from(`opencode:${password}`).toString("base64");
const api = async (method, route, data) => {
  const response = await fetch(`http://127.0.0.1:${servicePort}${route}`, { method, headers: { "content-type": "application/json", authorization }, body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(120000) });
  const raw = await response.text();
  assert(response.ok, `${method} ${route}: ${response.status} ${raw.slice(0, 300)}`);
  const parsed = raw ? JSON.parse(raw) : null;
  return parsed?.data ?? parsed;
};
const registration = () => readJson(path.join(env.XDG_STATE_HOME, "opencode", "service.json"));
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid && inFixture(name, env.XDG_CONFIG_HOME))
  .flatMap((name) => { try { return [describe(Number(name))]; } catch { return []; } });
let servicePid = null;
const startService = async (label) => {
  execFileSync(opencode, ["service", "start"], { env, stdio: "pipe", timeout: 60000 });
  await waitFor(async () => { const found = registration(); if (!found || !alive(found.pid)) return false; try { await api("GET", "/api/info"); return true; } catch { return false; } }, `${label}: the service`);
  servicePid = registration().pid;
  // The proof that every later stop reaches the fixture's service alone.
  const isolated = inFixture(servicePid, env.XDG_CONFIG_HOME) && readlinkSync(`/proc/${servicePid}/exe`) === opencode;
  trace("service.start", { label, pid: servicePid, isolated });
  assert(isolated, "the service is not the fixture's");
};
const stopService = async (label, how) => {
  const pid = servicePid;
  assert(pid && inFixture(pid, env.XDG_CONFIG_HOME), "only the fixture's service is stopped");
  if (how === "SIGKILL") process.kill(pid, how);
  else execFileSync(opencode, ["service", "stop"], { env, stdio: "pipe", timeout: 60000 });
  await waitFor(() => !alive(pid), `${label}: the service's end`);
  // The shells a killed service leaves are the fixture's own.
  for (const entry of fixtureProcesses()) try { process.kill(entry.pid, "SIGKILL"); } catch {}
  await delay(1000);
  servicePid = null;
  trace("service.stop", { label, how, pid });
};
const create = async (name, directory) => {
  sessions[name] = (await api("POST", "/api/session", { title: name, location: { directory }, model: { id: "fixture", providerID: "loop" } })).id;
  trace("session", { name, directory });
};
const send = async (name, label, delivery = "steer") => { trace("prompt", { session: name, label, delivery }); await api("POST", `/api/session/${sessions[name]}/prompt`, { text: `PROBE:${label}`, delivery }); };
const idle = (name) => api("POST", `/api/experimental/session/${sessions[name]}/wait`, {});
const turn = async (name, label, delivery) => { await send(name, label, delivery); await idle(name); trace("turn.end", { session: name, label }); };

// --- Observation ---------------------------------------------------------------
// What a person's dashboard reads of each run that holds an Issue.
const observe = (label) => {
  const ran = spawnSync(dashpot, ["--compact-json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 });
  trace("observation", { label, status: ran.status, runs: (readJsonText(ran.stdout)?.agentRuns ?? []).filter((run) => run.issueId)
    .map(({ processOrSession, state, issueId, workingDirectory, orphaned }) => ({ processOrSession, state, issueId, workingDirectory, orphaned })) });
};
const readJsonText = (value) => { try { return JSON.parse(value); } catch { return null; } };
// Each question the plugin asked, from the Event Log of the helper it ran.
const asked = (label) => {
  const found = [];
  for (const directory of [...worktrees.map((worktree) => path.join(worktree, ".dashpot", "state", "events")), path.join(env.XDG_STATE_HOME, "dashpot", "events"), path.join(env.DASHPOT_STATE_DIR, "events")]) {
    if (!existsSync(directory)) continue;
    for (const name of readdirSync(directory)) for (const line of readFileSync(path.join(directory, name), "utf8").split("\n").filter(Boolean)) {
      const flat = {};
      const merge = (value) => { for (const [key, item] of Object.entries(value)) { if (item && typeof item === "object" && !Array.isArray(item)) merge(item); else flat[key] = item; } };
      merge(JSON.parse(line));
      if (flat["event.name"] === "hook.outcome" && String(flat["dashpot.process.kind"]).startsWith("hook:opencode")) found.push({ time: Date.parse(flat.time), request: flat["dashpot.process.kind"].split(":")[2] ?? null, session: flat["dashpot.agent_session.id"] ?? null, result: flat["dashpot.outcome.result"] });
    }
  }
  trace("helper.outcomes", { label, outcomes: found.toSorted((one, other) => one.time - other.time) });
};

const sources = ["scripts/experiments/opencode-1014/run.mjs", "scripts/experiments/opencode-163/ancestry.mjs", "scripts/experiments/start-guard.mjs", "scripts/experiments/codex-663/ancestry.mjs"];
const exercised = ["hook.py", "plugins/opencode.js", "sessions/opencode_publish.py", "sessions/orphaned_runs.py", "sessions/hook_publish.py", "sessions/session_identity.py", "sessions/work.py", "sessions/work_store.py", "sessions/liveness.py", "sessions/processes.py"];
const sourceHashes = () => Object.fromEntries([...sources, ...exercised.map((file) => `src/dashpot/${file}`)].map((file) => [file, sha256(path.join(checkout, file))]));

let failure = null;
try {
  trace("environment", { version, binarySHA256: sha256(binary), node: process.version, platform: `${os.platform()} ${os.arch()}`, dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    installedMatchesSource: exercised.every((file) => sha256(path.join(installed, file)) === sha256(path.join(checkout, "src", "dashpot", file))), sourceSHA256: sourceHashes() });
  const directories = [...execFileSync(opencode, ["debug", "paths"], { env, encoding: "utf8", timeout: 20000 }).matchAll(/(\/\S*)/g)].map((match) => match[1]);
  trace("isolation", { directories, service: registration() });
  assert(directories.length > 3 && directories.every((name) => name.startsWith(`${root}/`)), "OpenCode would leave the fixture");
  execFileSync(dashpot, ["integrate", "opencode"], { cwd: fixture, env, stdio: "pipe", timeout: 60000 });

  await startService("first");
  for (const [name, directory] of [["prompted", fixture], ["unbound", fixture], ["cut", treeA], ["brief", treeB], ["queued", treeC]]) await create(name, directory);
  for (const name of ["prompted", "cut", "brief", "queued"]) await turn(name, `${name}-bind`);
  await turn("unbound", "unbound-before");
  for (const name of ["cut", "brief"]) { await send(name, `${name}-hold`); await waitFor(() => existsSync(path.join(gates, `${name}-hold`)), `${name} holding`); }
  await delay(1000);
  observe("working");
  asked("first");

  await stopService("first", "SIGKILL");
  observe("killed");
  await startService("second");
  // Both turns are resumed by the service itself, with no prompt.
  await waitFor(() => records.some((record) => record.kind === "model.request" && record.label === "cut-hold" && record.step === 4), "cut's resumed turn", 90000);
  await waitFor(() => records.some((record) => record.kind === "model.request" && record.label === "brief-hold" && record.step === 1), "brief's resumed turn", 90000);
  for (const name of ["cut", "brief"]) await idle(name);
  await delay(1000);
  observe("resumed");
  for (const label of ["first", "second"]) await turn("prompted", `prompted-${label}`);
  observe("told");
  await turn("prompted", "prompted-recover");
  observe("recovered");
  await turn("prompted", "prompted-after");
  await turn("brief", "brief-after");
  await turn("unbound", "unbound-after");
  await turn("queued", "queued-first", "queue");
  await turn("queued", "queued-second");
  await create("fresh", fixture);
  await turn("fresh", "fresh-first");
  asked("second");

  await stopService("second", "service stop");
  await startService("third");
  for (const label of ["third", "fourth"]) await turn("brief", `brief-${label}`);
  asked("third");
  await stopService("third", "service stop");
  trace("completed");
} catch (error) {
  failure = error;
  trace("run.failed", { error: String(error?.stack ?? error).slice(0, 2000) });
} finally {
  for (const signal of ["SIGTERM", "SIGKILL"]) { for (const entry of fixtureProcesses()) try { process.kill(entry.pid, signal); } catch {} await delay(1000); }
  trace("stopped", { remaining: fixtureProcesses().length, sourceSHA256: sourceHashes() });
  model.closeAllConnections();
  model.close();
  // The copied release and the installation are large; the trace stays.
  for (const large of [bin, venv, dist]) rmSync(large, { recursive: true, force: true });
}
console.log(failure ? `FAILED: ${failure.message}` : "Run complete");
console.log(`Trace: ${tracePath}`);
