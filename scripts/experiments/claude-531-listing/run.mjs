// Listing experiment for Issue #531: what one run of `claude agents --json`
// costs and changes, how soon it shows a permission prompt and its answer, and
// what it says when it cannot tell.
// Drives a pinned Claude Code binary with an isolated configuration directory
// against a loopback model, with sessions in a terminal and under
// `claude --bg`. It runs in a network namespace that has only loopback, where
// it serves DNS and a stand-in for every HTTPS host itself, so nothing leaves
// the machine, every name looked up is recorded, and a login refresh would
// succeed. Every login is made up here.
// The command runs in two forms: `plain`, with the updater off, and `guarded`,
// with CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 as well. strace says which
// calls changed a file, opened a connection or started a program. From the
// listing the runner retains the session identity and the fields that say what
// a session waits on, never a name or a directory.
//
// Usage: node run.mjs <directory of retained binaries> <version> <older version> [part ...]
// Launch it outside every harness session, in the namespace:
//   setsid -f unshare -Un --map-current-user --keep-caps sh -c '
//     ip link set lo up; echo 0 > /proc/sys/net/ipv4/ip_unprivileged_port_start
//     exec setpriv --ambient-caps=-all --inh-caps=-all --bounding-set=-all node run.mjs ...'
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFile, execFileSync, spawn } from "node:child_process";
import dgram from "node:dgram";
import { once } from "node:events";
import { appendFileSync, chmodSync, copyFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../claude-162/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const shared = path.resolve(here, "..", "claude-162");
const prompts = path.resolve(here, "..", "claude-531");
const checkout = path.resolve(here, "..", "..", "..");
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
const routes = readFileSync("/proc/net/route", "utf8").trim().split("\n").slice(1);
assert.equal(routes.length, 0, "Run this in a network namespace with only loopback");
const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-531l-"));
const runtime = mkdtempSync("/tmp/dp531l-");
console.log(`Isolated fixture: ${root} (runtime ${runtime})`);
const fixture = path.join(root, "repository");
const marks = path.join(root, "marks");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const dashed = (directory) => directory.replace(/[^A-Za-z0-9]/g, "-");
const retained = (text) => text.replaceAll(root, "$ROOT").replaceAll(dashed(root), "$ROOT").replaceAll(runtime, "$RUNTIME").replaceAll(tmpParent, "$TMPDIR")
  .replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const [versions, expectedVersion, olderVersion, ...chosen] = process.argv.slice(2);
assert(versions && path.isAbsolute(versions) && expectedVersion && olderVersion, "Pass the directory of retained binaries, the version and an older one");
const binary = path.join(versions, expectedVersion);
const older = path.join(versions, olderVersion);

const above = ancestry(process.ppid, 64, 1);
const host = above.find((entry) => entry.comm === "claude" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every Claude Code session: pid ${host?.pid} is ${host?.comm}`);
for (const key of ["CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID"]) assert(!process.env[key], `Run this from a scrubbed environment: ${key} is set`);
const launcherDirectory = path.join(root, "bin");
mkdirSync(launcherDirectory);
const launcher = path.join(launcherDirectory, "claude");
symlinkSync(binary, launcher);
const configuration = path.join(root, "claude-config");
// What every process of the fixture gets. The listing's two forms start from
// this too, without the key, so that it is as Dashpot would run it.
const base = {
  PATH: `${launcherDirectory}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  XDG_RUNTIME_DIR: runtime,
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: configuration,
  DISABLE_AUTOUPDATER: "1",
  NODE_EXTRA_CA_CERTS: path.join(root, "ca.pem"),
  TERM: "xterm-256color",
};
const env = {
  ...base,
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
};
const forms = { plain: base, guarded: { ...base, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1" } };
for (const dir of [fixture, marks, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, configuration]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
writeFileSync(path.join(fixture, "README.md"), "Fixture\n");
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");

// Every name looked up here answers with loopback, where the stand-in listens.
const NAMES = ["anthropic.com", "*.anthropic.com", "claude.com", "*.claude.com", "claude.ai", "*.claude.ai"];
const openssl = (...args) => execFileSync("openssl", args, { cwd: root, stdio: "pipe" });
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "2", "-subj", "/CN=Fixture CA");
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "host.key", "-out", "host.csr", "-subj", "/CN=fixture");
writeFileSync(path.join(root, "san.cnf"), `subjectAltName=${NAMES.map((name) => `DNS:${name}`).join(",")}\n`);
openssl("x509", "-req", "-in", "host.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", "host.pem", "-days", "2", "-extfile", "san.cnf");
const resolver = readFileSync("/etc/resolv.conf", "utf8").match(/^nameserver\s+(127\.\S+)/m)?.[1];
assert(resolver, "The stand-in DNS server needs a loopback nameserver to take the place of");
const dns = dgram.createSocket("udp4");
let lookups = [];
let requests = [];
dns.on("message", (query, peer) => {
  const labels = [];
  let at = 12;
  while (query[at]) { labels.push(query.subarray(at + 1, at + 1 + query[at]).toString()); at += query[at] + 1; }
  const type = query.readUInt16BE(at + 1);
  lookups.push(labels.join("."));
  const question = query.subarray(12, at + 5);
  const header = Buffer.from([query[0], query[1], 0x81, 0x80, 0, 1, 0, type === 1 ? 1 : 0, 0, 0, 0, 0]);
  const answer = type === 1 ? Buffer.from([0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 1, 0, 4, 127, 0, 0, 1]) : Buffer.alloc(0);
  dns.send(Buffer.concat([header, question, answer]), peer.port, peer.address);
});
dns.bind(53, resolver);
await once(dns, "listening");
let refreshDelay = 0;
const authority = https.createServer({ key: readFileSync(path.join(root, "host.key")), cert: readFileSync(path.join(root, "host.pem")) }, async (req, res) => {
  for await (const chunk of req) void chunk;
  const url = new URL(req.url, "https://fixture");
  requests.push(`${req.method} ${req.headers.host}${url.pathname}`);
  const refresh = /oauth\/token$/.test(url.pathname);
  if (refresh) await delay(refreshDelay);
  res.writeHead(refresh ? 200 : 404, { "content-type": "application/json" });
  res.end(JSON.stringify(refresh ? { token_type: "Bearer", access_token: "sk-ant-oat01-renewed", refresh_token: "sk-ant-ort01-renewed", expires_in: 28800, scope: "user:inference user:profile" } : { type: "error", error: { type: "not_found_error", message: "fixture" } }));
});
let connections = 0;
authority.on("connection", () => { connections += 1; });
authority.on("tlsClientError", () => {});
authority.listen(443, "127.0.0.1");
await once(authority, "listening");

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
  if (new URL(req.url, "http://fixture").pathname === "/hook") trace("hook", { event: record.event, startedAt: record.startedAt, session: record.payload.session_id, agent: record.payload.agent_id, notification: record.payload.notification_type });
  else trace("command", { label: record.label, phase: record.phase });
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The fixture model of `claude-531/run.mjs`: the latest `SPIKE:<label>` text
// selects a sequence whose steps are answered one by one.
const commandScript = path.join(shared, "command.mjs");
const allowed = (label, hold, background = false) => ({ tool: "Bash", input: { command: `node ${commandScript} ${label} ${hold}`, description: "Fixture step", timeout: 300000, ...(background ? { run_in_background: true } : {}) } });
const ask = (mark) => ({ tool: "Bash", input: { command: `touch ${path.join(marks, mark)}`, description: "Fixture ask" } });
const delegate = (child, background) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: background } });
const steadily = (label, times, each) => Array.from({ length: times }, (_, index) => allowed(`${label}-${index + 1}`, each));
const sequences = {
  "parallel-children": [[delegate("child-quick", false), delegate("child-asking", false)]],
  "child-quick": steadily("child-quick", 3, 8000),
  "child-asking": [ask("parallel-children")],
  "beside-child": [delegate("child-brief", true), ask("beside-child")],
  "child-brief": steadily("child-brief", 3, 8000),
  "two-askers": [delegate("two-askers-child", true), allowed("two-askers-pause", 6000), ask("two-askers-main")],
  "two-askers-child": [ask("two-askers-child")],
  "two-calls": [[ask("two-calls-first"), ask("two-calls-second")]],
};
const planned = (label) => sequences[label] ?? (/^(child-)?ask-/.test(label ?? "") ? [ask(label)] : label?.startsWith("by-child-") ? [delegate(`child-ask-${label.slice(9)}`, true)] : undefined);
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/messages")) {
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
  const answered = messages.slice(latestUser + 1).filter((message) => message.role === "assistant" && Array.isArray(message.content) && message.content.some((part) => part.type === "tool_use")).length;
  const step = tools.includes("Bash") ? planned(label)?.[answered] : undefined;
  const calls = step ? [step].flat() : [];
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

const python = path.join(checkout, ".venv", "bin", "python");
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'timeout': c.hook_timeout}))"], { encoding: "utf8" }));
const handler = { type: "command", command: `${process.execPath} ${path.join(prompts, "hook.mjs")}`, timeout: integration.timeout };
const settings = { env: { ANTHROPIC_BASE_URL: model.url }, permissions: { allow: ["Bash(node:*)", "Agent"] },
  hooks: Object.fromEntries([...new Set([...integration.events, "PermissionRequest", "Notification"])].map((event) => [event, [{ hooks: [handler] }]])) };
const known = { hasCompletedOnboarding: true, theme: "dark", customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] }, projects: { [fixture]: { hasTrustDialogAccepted: true, allowedTools: [] } } };
const configure = (directory) => {
  mkdirSync(directory, { recursive: true });
  writeFileSync(path.join(directory, "settings.json"), JSON.stringify(settings, null, 2));
  writeFileSync(path.join(directory, ".claude.json"), JSON.stringify(known, null, 2));
};
configure(configuration);

const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const sources = ["claude-162/ancestry.mjs", "claude-162/command.mjs", "claude-531/hook.mjs", "claude-531-listing/cost.py", "claude-531-listing/run.mjs", "claude-531-listing/verify.mjs"].map((name) => `scripts/experiments/${name}`);
trace("environment", {
  version, olderVersion, platform: os.platform(), node: process.version, cores: os.cpus().length, binarySHA256: sha(binary),
  forms: Object.fromEntries(Object.entries(forms).map(([form, set]) => [form, Object.keys(set).filter((key) => /^(DISABLE|CLAUDE_CODE|ANTHROPIC)_/.test(key))])),
  sourceSHA256: Object.fromEntries(sources.filter((file) => existsSync(path.join(checkout, file))).map((file) => [file, sha(path.join(checkout, file))])),
});

// Every process whose environment names the fixture, so the operator's own
// Claude Code sessions are never observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`HOME=${root}`) ? [describe(Number(name))] : []; } catch { return []; }
});
const supervisors = () => fixtureProcesses().filter((entry) => /\bdaemon run\b/.test(entry.cmdline));
const socketsRoot = `/tmp/cc-daemon-${process.getuid()}`;
const filesBelow = (directory) => existsSync(directory) ? readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
  const target = path.join(directory, entry.name);
  return entry.isDirectory() ? [target, ...filesBelow(target)] : [target];
}) : [];
// Each path the command could have written below, with its time, size and
// content. A file that goes while it is read counts as absent.
const snapshot = (directories = [env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, configuration, runtime]) => {
  const state = new Map();
  for (const file of [...directories.flatMap(filesBelow), ...(existsSync(socketsRoot) ? readdirSync(socketsRoot).map((name) => path.join(socketsRoot, name)) : [])]) {
    try { const stat = statSync(file); state.set(file, stat.isFile() ? `${stat.mtimeMs}/${stat.size}/${stat.size < 5e6 ? sha(file) : ""}` : stat.isDirectory() ? "directory" : "other"); } catch {}
  }
  return state;
};
const difference = (before, after) => [...new Set([...before.keys(), ...after.keys()])].filter((file) => before.get(file) !== after.get(file)).map((file) => `${before.has(file) ? after.has(file) ? "changed" : "removed" : "added"} ${file}`).sort();

const run = (file, args, options) => new Promise((resolve) => execFile(file, args, { cwd: fixture, maxBuffer: 1 << 26, ...options }, (error, stdout) => resolve({ error, stdout })));
const read = (stdout) => {
  try {
    const listed = JSON.parse(stdout);
    return Array.isArray(listed) ? listed.map(({ sessionId, kind, status, state, waitingFor, pid }) => ({ session: sessionId, kind, status, state, waitingFor, live: pid !== undefined })) : "unreadable";
  } catch { return "unreadable"; }
};
const command = [launcher, "agents", "--json"];

// Calls that changed something, joined where strace split them, by outcome.
const MUTATIONS = /^(mkdir|mkdirat|rmdir|unlink|unlinkat|rename|renameat|renameat2|link|linkat|symlink|symlinkat|chmod|fchmodat|utimensat|truncate|mknod|mknodat|creat)\(/;
const calls = (text) => {
  const pending = new Map();
  const joined = [];
  for (const line of text.split("\n")) {
    const [, pid, call] = line.match(/^(\d+)\s+(.*)$/) ?? [];
    if (!call) continue;
    const open = call.match(/^(.*?)\s*<unfinished \.\.\.>$/);
    const resumed = call.match(/^<\.\.\. (\w+) resumed>(.*)$/);
    if (open) pending.set(pid, open[1]);
    else if (resumed) { joined.push((pending.get(pid) ?? `${resumed[1]}(`) + resumed[2]); pending.delete(pid); }
    else joined.push(call);
  }
  return [...joined, ...pending.values()];
};
const effects = (text) => {
  const found = { wrote: [], refused: [], connected: [], started: [], signalled: [] };
  for (const call of calls(text)) {
    const failed = call.match(/= -1 (E\w+)/)?.[1];
    const quoted = [...call.matchAll(/"([^"]*)"/g)].map((match) => match[1].replace(/\d{6,}(\.[0-9a-f]+)?/g, "N"));
    const name = call.slice(0, call.indexOf("("));
    if (MUTATIONS.test(call) || (/^open(at)?\(/.test(call) && /O_WRONLY|O_RDWR|O_CREAT|O_TRUNC/.test(call))) {
      if (/^\/(dev|proc)\//.test(quoted[0] ?? "")) continue;
      (failed ? found.refused : found.wrote).push(`${name} ${quoted.join(" ")}${failed ? ` ${failed}` : ""}`);
    } else if (name === "connect") {
      const port = call.match(/htons\((\d+)\)/)?.[1];
      const address = call.match(/inet_addr\("([^"]+)"\)|inet_pton\(AF_INET6, "([^"]+)"/);
      found.connected.push(port ? `${address?.[1] ?? address?.[2]}:${port}` : `unix ${call.match(/sun_path=@?"([^"]*)"/)?.[1]}${failed ? ` ${failed}` : ""}`);
    } else if (/^execve/.test(name) && !failed) found.started.push(quoted[0]);
    else if (/^t?g?kill$/.test(name)) found.signalled.push(name);
  }
  found.started.shift();
  return found;
};
const tally = (lists) => {
  const count = {};
  for (const list of lists) for (const item of new Set(list)) count[item] = (count[item] ?? 0) + 1;
  return count;
};
// `times` runs of one form, traced or not, and what they changed together.
const observe = async (label, form, times, { traced = true, overrides = {}, executable = launcher, directories, extra = {} } = {}) => {
  const set = { ...forms[form], ...overrides };
  for (const key of Object.keys(set)) if (set[key] === undefined) delete set[key];
  const before = snapshot(directories);
  const processes = fixtureProcesses().length;
  const running = supervisors().length;
  const from = records.length;
  lookups = []; requests = []; connections = 0;
  const seen = [];
  const answers = {};
  for (let index = 0; index < times; index += 1) {
    const log = path.join(root, "strace.txt");
    const args = [executable, "agents", "--json"];
    const { error, stdout } = traced
      ? await run("strace", ["-f", "-qq", "-s", "400", "-e", "trace=%file,%network,%process,kill,tgkill", "-o", log, ...args], { env: set, timeout: 60000 })
      : await run(args[0], args.slice(1), { env: set, timeout: 60000 });
    if (traced) seen.push(effects(readFileSync(log, "utf8")));
    const answer = read(stdout);
    const key = JSON.stringify({ exit: error?.code ?? 0, listed: answer === "unreadable" ? answer : answer.map(({ kind, status, state, waitingFor }) => [kind, status, state, waitingFor].filter(Boolean).join(" ")).sort() });
    answers[key] = (answers[key] ?? 0) + 1;
  }
  await delay(500);
  return trace("effects", {
    label, form, runs: times, traced, ...extra,
    ...(traced ? { wrote: tally(seen.map((run) => run.wrote)), refused: tally(seen.map((run) => run.refused)), connected: tally(seen.map((run) => run.connected)), started: tally(seen.map((run) => run.started)), signalled: tally(seen.map((run) => run.signalled)) } : {}),
    lookups: tally(lookups.map((name) => [name])), requests: tally(requests.map((request) => [request])), connections,
    files: difference(before, snapshot(directories)), processes: [processes, fixtureProcesses().length], supervisors: [running, supervisors().length],
    hooks: records.slice(from).filter((record) => record.kind === "hook").map((record) => record.event), answers,
  });
};
// The same snapshots over the same time with no command, for what a session or
// the supervisor changes by itself.
const control = async (label, ms) => {
  const before = snapshot();
  const from = records.length;
  await delay(ms);
  trace("control", { label, ms, files: difference(before, snapshot()), hooks: records.slice(from).filter((record) => record.kind === "hook").map((record) => record.event) });
};
const cold = path.join(root, "cold-claude");
const cost = async (label, form, times, { evict = false } = {}) => {
  const samples = [];
  for (let index = 0; index < times; index += 1) {
    const { stdout } = await run(python, [path.join(here, "cost.py"), ...(evict ? ["--evict", cold, cold, ...command.slice(1)] : command)], { env: forms[form] });
    const { stdout: answer, ...sample } = JSON.parse(stdout);
    samples.push({ ...sample, listed: read(answer).length });
  }
  trace("cost", { label, form, evict, load: os.loadavg()[0], samples });
};

const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = await predicate(); if (found) return found; await delay(50); }
  throw new Error(`Timed out: ${label}`);
};
const list = async (overrides = {}) => read((await run(launcher, ["agents", "--json"], { env: { ...forms.guarded, ...overrides }, timeout: 30000 })).stdout);
const told = (session, since = 0) => records.slice(since).filter((record) => record.kind === "hook" && record.session === session && (record.event === "PermissionRequest" || record.notification === "permission_prompt"));
const stripAnsi = (text) => text.replace(/\u001b\[[0-9;?>]*[ -\/]*[@-~]/g, " ").replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "");
const terminals = [];
const terminal = (args, set = env) => {
  const child = spawn("script", ["-qfec", `stty cols 120 rows 40; exec ${launcher} ${args.join(" ")}`, "/dev/null"], { cwd: fixture, env: set, stdio: ["pipe", "pipe", "ignore"] });
  const state = { child, output: "" };
  child.stdout.on("data", (chunk) => { state.output += chunk; });
  state.screen = (from = 0) => stripAnsi(state.output.slice(from)).replace(/\s+/g, " ");
  state.key = (text) => child.stdin.write(text);
  state.close = async () => {
    child.kill("SIGTERM");
    if (child.exitCode === null && child.signalCode === null) await Promise.race([once(child, "exit"), delay(10000)]);
  };
  terminals.push(state);
  return state;
};
const keyFor = (answer, screen) => {
  if (answer === "escaped") return "\u001b";
  const option = [...screen.matchAll(answer === "denied" ? /(\d)\. ?No\b/g : /(\d)\. ?Yes\b/g)];
  return (answer === "denied" ? option.at(-1) : option[0])?.[1];
};
const type = async (client, label) => {
  client.key(`SPIKE:${label}`);
  await delay(400);
  client.key("\r");
};
const open = async (set = env) => {
  const session = randomUUID();
  const client = terminal(["--session-id", session, "--permission-mode", "manual", "--model", "fixture-model"], set);
  await waitFor(() => records.some((record) => record.kind === "hook" && record.session === session && record.event === "SessionStart"), "SessionStart");
  await delay(3000);
  return { session, client };
};
const background = async (label) => {
  await run(launcher, ["--bg", "--name", label, "--permission-mode", "manual", "--model", "fixture-model", `SPIKE:${label}`], { env });
  return waitFor(async () => {
    const { stdout } = await run(launcher, ["agents", "--json"], { env: forms.guarded });
    try { const entry = JSON.parse(stdout).find((agent) => agent.name === label); return entry?.pid && { session: entry.sessionId, id: entry.id, pid: entry.pid }; } catch { return null; }
  }, `${label} listed`);
};
// One listing after another: when each began and ended, and what it said.
const polling = (session, every = 0) => {
  const polls = [];
  let going = true;
  const loop = (async () => {
    while (going) {
      const began = Date.now();
      const listed = await list();
      const entry = listed === "unreadable" ? null : listed.find((agent) => agent.session === session);
      polls.push([began, Date.now(), listed === "unreadable" ? "unreadable" : entry ? entry.waitingFor ?? entry.status ?? entry.state : "absent"]);
      await delay(every);
    }
  })();
  return { polls, stop: async () => { going = false; await loop; return polls; } };
};
const marked = (name) => existsSync(path.join(marks, name));

const parts = {
  // What the command does to a configuration, with no session running.
  async configurations() {
    const now = Date.now();
    const login = (expiresAt) => ({ claudeAiOauth: { accessToken: "sk-ant-oat01-fixture", refreshToken: "sk-ant-ort01-fixture", expiresAt, scopes: ["user:inference", "user:profile"], subscriptionType: "max" } });
    const seeded = path.join(root, "seeded");
    // A configuration a session of this release has used, without the fixture's
    // gateway, so that each login below meets the network's stand-in.
    const { client } = await open();
    await delay(3000);
    await client.close();
    cpSync(configuration, seeded, { recursive: true });
    writeFileSync(path.join(seeded, "settings.json"), "{}");
    const state = JSON.parse(readFileSync(path.join(seeded, ".claude.json"), "utf8"));
    delete state.customApiKeyResponses;
    writeFileSync(path.join(seeded, ".claude.json"), JSON.stringify(state, null, 2));
    const prepare = (name, credentials) => {
      const directory = path.join(root, `config-${name}`);
      rmSync(directory, { recursive: true, force: true });
      cpSync(seeded, directory, { recursive: true });
      if (credentials) { writeFileSync(path.join(directory, ".credentials.json"), JSON.stringify(credentials)); chmodSync(path.join(directory, ".credentials.json"), 0o600); }
      return directory;
    };
    const renewed = (directory) => { try { return readFileSync(path.join(directory, ".credentials.json"), "utf8").includes("renewed"); } catch { return null; } };
    const logins = { "signed-out": () => null, "login-expired": () => login(now - 3600e3), "login-near-expiry": () => login(Date.now() + 120e3), "login-valid": () => login(now + 7 * 3600e3) };
    for (const [name, credentials] of Object.entries(logins)) for (const [form, traced, times, wait] of [["plain", true, 20, 0], ["plain", true, 20, 300], ["plain", false, 20, 0], ["guarded", true, 100, 0], ["guarded", false, 100, 0]]) {
      refreshDelay = wait;
      const directory = prepare(name, credentials());
      await observe(name, form, times, { traced, overrides: { CLAUDE_CONFIG_DIR: directory }, directories: [directory, env.HOME, env.TMPDIR], extra: { refreshDelay: wait } });
      trace("login", { label: name, form, traced, refreshDelay: wait, renewed: renewed(directory) });
    }
    refreshDelay = 0;
    // Settings that name programs of the user's, and an expired login.
    const helpers = prepare("helpers", login(now - 3600e3));
    const note = path.join(root, "helper.sh");
    writeFileSync(note, `#!/bin/sh\necho "$1" >> ${path.join(root, "helpers-ran")}\necho fixture\n`);
    chmodSync(note, 0o755);
    const hook = (name) => [{ hooks: [{ type: "command", command: `${note} ${name}` }] }];
    writeFileSync(path.join(helpers, "settings.json"), JSON.stringify({ apiKeyHelper: `${note} key`, statusLine: { type: "command", command: `${note} status` }, hooks: Object.fromEntries(["SessionStart", "SessionEnd", "Notification", "Setup"].map((event) => [event, hook(event)])) }));
    writeFileSync(path.join(helpers, ".claude.json"), JSON.stringify({ ...state, mcpServers: { fixture: { type: "stdio", command: note, args: ["mcp"] } } }));
    await observe("helpers", "guarded", 50, { overrides: { CLAUDE_CONFIG_DIR: helpers }, directories: [helpers, env.HOME, env.TMPDIR] });
    trace("helpers", { ran: existsSync(path.join(root, "helpers-ran")) });
    // A configuration last used by an older release, and one never used.
    const upgraded = path.join(root, "config-upgraded");
    mkdirSync(upgraded);
    await run(older, ["agents", "--json"], { env: { ...forms.plain, CLAUDE_CONFIG_DIR: upgraded } });
    await delay(500);
    await observe("older-release-configuration", "guarded", 10, { overrides: { CLAUDE_CONFIG_DIR: upgraded }, directories: [upgraded] });
    const unused = path.join(root, "config-unused");
    mkdirSync(unused);
    await observe("unused-configuration", "guarded", 3, { overrides: { CLAUDE_CONFIG_DIR: unused }, directories: [unused] });
    // The default directory keeps `.claude.json` beside it, in the home.
    const home = path.join(root, "home-default");
    cpSync(seeded, path.join(home, ".claude"), { recursive: true });
    copyFileSync(path.join(home, ".claude", ".claude.json"), path.join(home, ".claude.json"));
    rmSync(path.join(home, ".claude", ".claude.json"));
    await observe("default-configuration", "guarded", 20, { overrides: { HOME: home, CLAUDE_CONFIG_DIR: undefined }, directories: [home] });
    await observe("default-configuration-named", "guarded", 3, { overrides: { HOME: home, CLAUDE_CONFIG_DIR: path.join(home, ".claude") }, directories: [home] });
    // Runs killed part of the way, as a timeout would, with an expired login.
    for (const signal of ["SIGKILL", "SIGTERM"]) {
      const directory = prepare(`killed-${signal}`, login(now - 3600e3));
      const directories = [directory, env.HOME, env.TMPDIR, runtime];
      const before = snapshot(directories);
      lookups = []; requests = []; connections = 0;
      let cut = 0;
      for (let index = 0; index < 100; index += 1) {
        const child = spawn(launcher, ["agents", "--json"], { cwd: fixture, env: { ...forms.guarded, CLAUDE_CONFIG_DIR: directory }, stdio: "ignore" });
        const exited = once(child, "exit");
        await delay(1 + index * 0.6);
        child.kill(signal);
        if ((await exited)[1] === signal) cut += 1;
      }
      await delay(500);
      trace("killed", { signal, runs: 100, cut, files: difference(before, snapshot(directories)), lookups, requests, connections, processes: fixtureProcesses().length });
    }
  },
  async cost() {
    copyFileSync(binary, cold);
    chmodSync(cold, 0o755);
    for (const form of ["guarded", "plain"]) { await cost("no session", form, 6, { evict: true }); await cost("no session", form, 40); }
  },
  // Sessions at a prompt with no supervisor, then with one.
  async prompts() {
    const first = await open();
    await type(first.client, "ask-prompt-terminal");
    await waitFor(() => told(first.session).length, "terminal prompt");
    await delay(15000);
    await control("terminal session at a prompt", 15000);
    const entry = async (session) => (await list()).find((agent) => agent.session === session);
    await observe("terminal session at a prompt", "guarded", 100, { extra: { supervisor: false } });
    await observe("terminal session at a prompt", "guarded", 100, { traced: false, extra: { supervisor: false } });
    await observe("terminal session at a prompt", "plain", 20, { extra: { supervisor: false } });
    await observe("older executable", "guarded", 20, { executable: older });
    await cost("one session at a prompt", "guarded", 40);
    const other = path.join(root, "config-other");
    configure(other);
    const elsewhere = await open({ ...env, CLAUDE_CONFIG_DIR: other });
    await delay(2000);
    await elsewhere.client.close();
    trace("elsewhere", { session: first.session, here: await entry(first.session), other: await list({ CLAUDE_CONFIG_DIR: other }) });
    trace("undisturbed", { label: "terminal", open: !marked("ask-prompt-terminal"), listed: await entry(first.session) });
    const second = await background("ask-prompt-bg");
    await waitFor(() => told(second.session).length, "background prompt");
    await delay(15000);
    await control("with a supervisor", 15000);
    await observe("with a supervisor", "guarded", 100, { extra: { supervisor: true } });
    await observe("with a supervisor", "guarded", 100, { traced: false, extra: { supervisor: true } });
    // A supervisor that does not answer.
    const daemon = supervisors()[0];
    process.kill(daemon.pid, "SIGSTOP");
    const began = Date.now();
    const { error, stdout } = await run(launcher, ["agents", "--json"], { env: forms.guarded, timeout: 30000 });
    trace("supervisor.stopped", { ms: Date.now() - began, killed: Boolean(error?.killed), listed: read(stdout) });
    process.kill(daemon.pid, "SIGCONT");
    await delay(2000);
    // Up to ten sessions in all, as memory allows.
    const crowd = [];
    while (crowd.length < 8 && Number(readFileSync("/proc/meminfo", "utf8").match(/MemAvailable:\s+(\d+)/)[1]) > 2.5e6) crowd.push(await open());
    await delay(3000);
    await cost(`${crowd.length + 2} sessions`, "guarded", 40);
    await observe(`${crowd.length + 2} sessions`, "guarded", 50);
    for (const { client } of crowd) await client.close();
    // Both prompts still take an answer.
    trace("undisturbed", { label: "terminal", open: !marked("ask-prompt-terminal"), listed: await entry(first.session) });
    first.client.key(keyFor("answered", first.client.screen()));
    trace("undisturbed", { label: "terminal", answered: Boolean(await waitFor(() => marked("ask-prompt-terminal"), "terminal answered")) });
    await first.client.close();
    const attached = terminal(["attach", second.id]);
    await delay(6000);
    trace("undisturbed", { label: "bg", open: !marked("ask-prompt-bg"), listed: await entry(second.session) });
    attached.key(keyFor("answered", attached.screen()));
    trace("undisturbed", { label: "bg", answered: Boolean(await waitFor(() => marked("ask-prompt-bg"), "bg answered")) });
    await attached.close();
    await run(launcher, ["stop", second.id], { env });
  },
  // How soon the listing shows an ask, and stops showing it.
  async latency() {
    for (let turn = 1; turn <= 4; turn += 1) for (const asker of ["main", "child"]) for (const answer of ["answered", "denied", "escaped"]) {
      const name = `${answer}-${turn}`;
      const label = asker === "main" ? `ask-${name}` : `by-child-${name}`;
      const { session, client } = await open();
      const poll = polling(session);
      await type(client, label);
      const asked = await waitFor(() => told(session)[0], `${label} prompt`);
      await delay(4000);
      const key = keyFor(answer, client.screen());
      const at = Date.now();
      client.key(key);
      await delay(5000);
      trace("latency", { asker, answer, session, askedAt: asked.startedAt, answeredAt: at, ran: marked(asker === "main" ? label : `child-ask-${name}`), polls: await poll.stop() });
      await client.close();
    }
  },
  // Whether the listing holds while the prompt is open and other work goes on.
  async steady() {
    for (const label of ["parallel-children", "beside-child"]) {
      const { session, client } = await open();
      const poll = polling(session, 100);
      await type(client, label);
      const asked = await waitFor(() => told(session)[0], `${label} prompt`);
      await delay(45000);
      trace("steady", { label, session, askedAt: asked.startedAt, until: Date.now(), open: !marked(label), polls: await poll.stop() });
      await client.close();
    }
    // Two prompts of one session, answered one after the other.
    for (const [label, first, second] of [["two-askers", "two-askers-child", "two-askers-main"], ["two-calls", "two-calls-first", "two-calls-second"]]) {
      const { session, client } = await open();
      const poll = polling(session);
      await type(client, label);
      await waitFor(() => told(session)[0], `${label} prompt`);
      await delay(18000);
      const asks = () => told(session).map((record) => [record.startedAt, record.event, Boolean(record.agent)]);
      const before = asks();
      const answers = [];
      for (let index = 0; index < 2; index += 1) {
        const from = client.output.length;
        const waiting = [first, second].filter((mark) => !marked(mark));
        answers.push({ at: Date.now(), waiting });
        client.key("1");
        await delay(7000);
        void from;
      }
      trace("two", { label, session, asksBefore: before, asks: asks(), answers, ran: [first, second].filter(marked), polls: await poll.stop() });
      await client.close();
    }
  },
  // A session whose process dies at a prompt.
  async crashed() {
    const { session, client } = await open();
    await type(client, "ask-crash-terminal");
    await waitFor(() => told(session).length, "crash prompt");
    await delay(8000);
    const poll = polling(session, 200);
    await delay(1000);
    const victim = fixtureProcesses().filter((entry) => entry.cmdline.includes(session) && !/^(script|sh)\b/.test(entry.comm)).at(-1);
    process.kill(victim.pid, "SIGKILL");
    const at = Date.now();
    await delay(8000);
    trace("crashed", { label: "terminal", comm: victim.comm, session, killedAt: at, polls: await poll.stop() });
    await client.close();
    const second = await background("ask-crash-bg");
    await waitFor(() => told(second.session).length, "crash prompt under a supervisor");
    await delay(8000);
    const again = polling(second.session, 500);
    await delay(1000);
    process.kill(second.pid, "SIGKILL");
    const killedAt = Date.now();
    const from = records.length;
    await delay(40000);
    trace("crashed", { label: "bg", session: second.session, killedAt, hooks: records.slice(from).filter((record) => record.kind === "hook").map((record) => [record.startedAt, record.event]), polls: await again.stop() });
    await run(launcher, ["stop", second.id], { env });
  },
};
assert(chosen.every((name) => name in parts), `Parts: ${Object.keys(parts).join(", ")}`);
try {
  for (const [name, part] of Object.entries(parts)) {
    if (chosen.length && !chosen.includes(name)) continue;
    trace("part", { part: name });
    try { await part(); } catch (error) { trace("part.failed", { part: name, error: String(error.stack ?? error).slice(0, 600) }); }
  }
  trace("complete");
} finally {
  for (const state of terminals) { writeFileSync(path.join(root, `terminal-${terminals.indexOf(state)}.txt`), state.screen()); await state.close(); }
  await delay(1000);
  for (const signal of ["SIGTERM", "SIGKILL"]) {
    for (const entry of fixtureProcesses()) try { process.kill(entry.pid, signal); } catch {}
    await delay(2000);
  }
  trace("cleanup.remaining", { count: fixtureProcesses().length });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  authority.closeAllConnections(); authority.close(); dns.close();
  rmSync(runtime, { recursive: true, force: true });
  rmSync(cold, { force: true });
  console.log(`Metadata trace: ${tracePath}`);
}
