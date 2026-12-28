// Terminal evidence run for Issue #770: which evidence says what terminal
// displays a conversation hosted by OpenCode's shared service. It drives a
// pinned OpenCode in panes of a private tmux server against a loopback model
// fixture, isolated as the opencode-423 runner isolates it. Nothing reaches a
// hosted model, or the operator's OpenCode service, configuration, tmux
// server or credentials.
//
// At each step it records, for every pane, the evidence each candidate gives:
// tmux's `pane_title`, the client's argument vector and connections, and what
// the prototype TUI plugin (../session-terminal-770/presence/tui.js) wrote,
// beside what the pane's screen is known to show, and the answer of the
// prototype locator. It then asks the same of `--standalone` clients, beside
// what the terminal of each private server's parent would answer.
//
//   node run.mjs <absolute OpenCode 2.6.7 binary>
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe } from "../codex-663/ancestry.mjs";
import { alive, connectionsTo, delay, environmentOf, onTerminal, privateTmux, terminalOf } from "../session-terminal-770/panes.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const above = [];
for (let pid = process.ppid; pid > 1 && above.length < 64;) { try { const entry = describe(pid); above.push(entry); pid = entry.ppid; } catch { break; } }
const host = above.find((entry) => /^(claude|codex|opencode|opencode2|opencode\.exe)$/.test(entry.comm) || /\/claude\/versions\//.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
const [binary] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the OpenCode 2.6.7 binary");

const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-opencode-770-"));
console.log(`Isolated fixture: ${root}`);
const project = path.join(root, "project");
const presence = path.join(root, "presence");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const hostName = new RegExp(`\\b${os.hostname().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "g");
const userName = new RegExp(`\\b${os.userInfo().username}\\b`, "g");
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "~").replace(hostName, "<host>").replace(userName, "<user>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const sources = ["scripts/experiments/opencode-770/run.mjs", "scripts/experiments/session-terminal-770/panes.mjs", "scripts/experiments/session-terminal-770/locate.py", "scripts/experiments/session-terminal-770/presence/tui.js", "scripts/experiments/codex-663/ancestry.mjs"];
const locator = path.join(checkout, "scripts/experiments/session-terminal-770/locate.py");
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));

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
  SPIKE_PRESENCE_DIR: presence,
  PS1: "ready$ ",
};
const bin = path.join(env.HOME, ".opencode", "bin");
const configHome = path.join(env.XDG_CONFIG_HOME, "opencode");
for (const dir of [project, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, bin, configHome]) mkdirSync(dir, { recursive: true });
copyFileSync(binary, path.join(bin, "opencode"));
chmodSync(path.join(bin, "opencode"), 0o755);
symlinkSync(execFileSync("sh", ["-c", "command -v tmux"], { encoding: "utf8" }).trim(), path.join(bin, "tmux"));
env.PATH = `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`;
process.env.PATH = env.PATH;
execFileSync("git", ["-C", project, "init", "-q", "--initial-branch=main"], { env });
writeFileSync(path.join(project, "README.md"), "Fixture.\n");
execFileSync("git", ["-C", project, "add", "."], { env });
execFileSync("git", ["-C", project, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Fixture"], { env });
const version = execFileSync("opencode", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, "opencode v2.6.7", `unexpected OpenCode version: ${version}`);

const model = http.createServer(async (req, res) => {
  for await (const chunk of req) void chunk;
  const chunk = (delta, finish = null) => res.write("data: " + JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture", choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n");
  res.writeHead(200, { "content-type": "text/event-stream" });
  chunk({ role: "assistant", content: "Fixture complete." });
  chunk({}, "stop");
  res.end("data: [DONE]\n\n");
});
model.listen(0, "127.0.0.1");
await once(model, "listening");
const probe = net.createServer().listen(0, "127.0.0.1");
await once(probe, "listening");
const servicePort = probe.address().port;
probe.close();
const password = randomUUID();
writeFileSync(path.join(configHome, "service.json"), JSON.stringify({ hostname: "127.0.0.1", port: servicePort, password }));
writeFileSync(path.join(configHome, "opencode.json"), JSON.stringify({
  model: "loop/fixture", update: "disable", share: "disabled", snapshots: false, lsp: false, formatter: false,
  providers: { loop: { name: "Loop", package: "aisdk:@ai-sdk/openai-compatible", settings: { baseURL: `http://127.0.0.1:${model.address().port}/v1`, apiKey: "fixture-unused" },
    models: { fixture: { name: "Fixture", capabilities: { tools: true, input: ["text"], output: ["text"] }, limit: { context: 128000, output: 4096 } } } } },
}));

const tmux = privateTmux(root, env);
const authorization = "Basic " + Buffer.from(`opencode:${password}`).toString("base64");
const request = async (method, route, data) => {
  const response = await fetch(`http://127.0.0.1:${servicePort}${route}`, { method, headers: { "content-type": "application/json", authorization }, body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(30000) });
  const raw = await response.text();
  let body = raw;
  try { body = JSON.parse(raw); } catch {}
  return { status: response.status, body };
};
const servicePid = () => { try { return JSON.parse(readFileSync(path.join(env.XDG_STATE_HOME, "opencode", "service.json"), "utf8")).pid ?? null; } catch { return null; } };
// Every process whose environment names the fixture's state directory.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid && environmentOf(Number(name)).XDG_STATE_HOME === env.XDG_STATE_HOME)
  .map((name) => { try { return describe(Number(name)); } catch { return null; } }).filter(Boolean);
const privateServers = () => fixtureProcesses().filter((entry) => / serve --stdio/.test(entry.cmdline));
const waitFor = async (predicate, label, timeout = 45000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(150); }
  for (const name of Object.keys(tmux.names)) trace("screen", { name, title: tmux.title(name), text: tmux.text(name).trimEnd().slice(-2500) });
  throw new Error(`Timed out: ${label}`);
};
const serves = /\sserve(\s|$)/;
// The client in front, or a stopped one when there is none.
const clientsOf = (name) => onTerminal(tmux.names[name].tty).filter((entry) => /^\S*opencode(\s|$)/.test(entry.args) && !serves.test(entry.args));
const clientOf = (name) => clientsOf(name).find((entry) => entry.foreground) ?? clientsOf(name)[0] ?? null;

const sessions = {};
const showing = {};
const parentOf = (pid) => { try { return describe(pid).ppid; } catch { return null; } };
const labelled = (text) => Object.entries(sessions).reduce((kept, [label, id]) => kept.replaceAll(id, `<${label}>`), text);
const presenceRecords = () => { try { return readdirSync(presence).filter((name) => name.endsWith(".json")).map((name) => JSON.parse(readFileSync(path.join(presence, name), "utf8"))); } catch { return []; } };
const locate = (label, ...extra) => {
  const ran = spawnSync("python3", ["-I", locator, "--socket", tmux.socket, "--presence", presence, ...extra, "opencode", sessions[label]], { encoding: "utf8", env: tmux.env });
  return { status: ran.status, pane: ran.status === 0 ? tmux.nameOf(JSON.parse(ran.stdout).pane) : null, reason: ran.status === 0 ? null : ran.stderr.trim() };
};
// The private server hosting each `--standalone` session, its Host Process.
const hosts = {};
// What the service answers about its sessions, and whether it names a client.
const serviceSays = async () => {
  const pids = Object.keys(tmux.names).flatMap((name) => clientsOf(name)).map((entry) => entry.pid);
  const answers = {};
  for (const route of ["/api/session", `/api/session/${sessions.alpha}`, `/api/session/${sessions.alpha}/message`, "/api/session/active"]) {
    const answer = await request("GET", route);
    answers[route.replace(sessions.alpha, "<alpha>")] = { status: answer.status, namesAClient: pids.some((pid) => new RegExp(`\\b${pid}\\b`).test(JSON.stringify(answer.body))) };
  }
  return answers;
};
const snapshot = async (step) => {
  const panes = {};
  const api = await serviceSays();
  const written = presenceRecords();
  for (const [name, { id, tty }] of Object.entries(tmux.names)) {
    const client = clientOf(name);
    const said = client && written.find((entry) => entry.pid === client.pid);
    panes[name] = {
      shows: showing[name] ?? null, id, tty, title: labelled(tmux.title(name)), command: tmux.command(name),
      client: client && { pid: client.pid, foreground: client.foreground, args: labelled(client.args), serviceConnections: connectionsTo(client.pid, servicePort) },
      presence: said ? JSON.parse(labelled(JSON.stringify(said))) : null,
    };
  }
  const service = servicePid();
  const running = service !== null && alive(service);
  trace("snapshot", { step, panes, api, service: running ? { pid: service, terminal: terminalOf(service) } : null,
    presenceFiles: written.length, presenceLive: written.filter((entry) => alive(entry.pid)).length,
    // Each record as it stands on disk, for the steps that make writing fail.
    recorded: written.map((entry) => ({ pid: entry.pid, session: labelled(String(entry.sessionID)) })),
    hosts: Object.fromEntries(Object.entries(hosts).map(([label, pid]) => [label, { pid, alive: alive(pid), parentIsClient: Object.keys(tmux.names).some((name) => clientsOf(name).some((entry) => entry.pid === parentOf(pid))) }])),
    located: Object.fromEntries(Object.keys(sessions).map((label) => [label, locate(label)])),
    byParent: Object.fromEntries(Object.entries(hosts).map(([label, pid]) => [label, locate(label, "--server", String(pid))])) });
};
const settled = () => delay(2500);
const shellReady = (name) => waitFor(() => /ready\$ *$/.test(tmux.text(name).trimEnd()), `${name}'s shell`);
const start = async (name, ...args) => {
  if (!tmux.names[name]) tmux.open(name, project);
  await shellReady(name);
  await tmux.type(name, ["opencode", ...args].join(" "));
  await waitFor(() => clientOf(name)?.foreground, `${name}'s client`);
  await delay(4000);
};
const create = async (label, title) => {
  const made = await request("POST", "/api/session", { title, location: { directory: project }, model: { id: "fixture", providerID: "loop" } });
  assert.equal(made.status, 200, JSON.stringify(made.body));
  sessions[label] = (made.body.data ?? made.body).id;
  await request("POST", `/api/session/${sessions[label]}/prompt`, { text: `SPIKE:${label}` });
};
// The id of a session a terminal just made, as the service lists it: the one
// not known yet, so the plugin's record is never what names it.
const learn = async (label) => {
  const all = await request("GET", "/api/session");
  const known = new Set(Object.values(sessions));
  const found = (all.body.data ?? all.body).filter((entry) => !entry.parentID).map((entry) => entry.id).filter((id) => !known.has(id));
  assert.equal(found.length, 1, `one new session for ${label}`);
  [sessions[label]] = found;
};
// A first prompt, once the client has loaded the fixture's model: before that
// it would ask a hosted one, which the fixture cannot reach. The tab strip
// holds earlier answers, so only one below the prompt counts.
const ask = async (name, label) => {
  await waitFor(async () => {
    const text = tmux.text(name);
    // The release notes, which a new home screen shows once.
    if (/ok enter/.test(text)) { tmux.key(name, "Enter"); await delay(1000); return false; }
    return /Fixture Loop/.test(text);
  }, `${name}'s model`);
  await tmux.type(name, `SPIKE:${label}`);
  await waitFor(() => new RegExp(`SPIKE:${label}[\\s\\S]*Fixture complete`).test(tmux.text(name)), `${label}'s answer`);
};
// Shows another session through the client's own session list.
const choose = async (name, label, title) => {
  await tmux.type(name, "/sessions");
  await delay(1500);
  tmux.key(name, "-l", title);
  await delay(1500);
  tmux.key(name, "Enter");
  await waitFor(() => tmux.text(name).includes(`SPIKE:${label}`), `${name} to show ${label}`);
  await settled();
  showing[name] = label;
};
const end = async (name, signal, { sharing = false } = {}) => {
  const client = clientOf(name);
  if (signal) process.kill(client.pid, signal); else { tmux.key(name, "C-c"); await delay(400); if (clientOf(name)) tmux.key(name, "C-c"); }
  await waitFor(() => (sharing ? !clientOf(name)?.foreground : !clientOf(name)), `${name}'s end`);
  showing[name] = null;
  await delay(1000);
  if (signal) { await tmux.type(name, "stty sane; clear"); await delay(500); }
};

let failure = null;
try {
  trace("environment", { version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"), tmux: tmux.tmux("-V"), node: process.version, platform: `${os.platform()} ${os.arch()}`, sourceSHA256: sourceHashes() });
  execFileSync("opencode", ["service", "start"], { env, stdio: "pipe", timeout: 60000 });
  await waitFor(async () => { try { return (await request("GET", "/api/session")).status === 200; } catch { return false; } }, "the service");

  // Two sessions of one title, as nothing stops them having.
  await create("alpha", "Same title");
  await create("beta", "Same title");
  await create("gamma", "Another title");
  await settled();

  // Without the plugin; then with it installed while client and service run.
  await start("one", "--session", sessions.alpha);
  showing.one = "alpha";
  await snapshot("without-plugin");
  const plugins = path.join(configHome, "plugins", "dashpot-presence");
  mkdirSync(plugins, { recursive: true });
  copyFileSync(path.join(checkout, "scripts/experiments/session-terminal-770/presence/tui.js"), path.join(plugins, "tui.js"));
  await delay(8000);
  await snapshot("plugin-added-while-running");
  const listed = await request("GET", "/api/plugin");
  trace("plugins", { status: listed.status, body: JSON.stringify(listed.body).slice(0, 1500) });
  if (!presenceRecords().length) { await end("one"); await start("one", "--session", sessions.alpha); showing.one = "alpha"; }
  await snapshot("one-terminal");

  // Two terminals on different sessions, then two on the same one.
  await start("two", "--session", sessions.beta);
  showing.two = "beta";
  await snapshot("two-terminals");
  await start("three", "--session", sessions.alpha);
  showing.three = "alpha";
  await snapshot("same-session-twice");

  const spec = await request("GET", "/openapi.json");
  trace("api", { clientRoutes: Object.keys(spec.body?.paths ?? {}).filter((route) => /client|presence|attach|connection|view/i.test(route)), routes: Object.keys(spec.body?.paths ?? {}).length });

  // A terminal that switches session: a tab, a new session, the session list.
  await start("four", "--session", sessions.gamma);
  showing.four = "gamma";
  await snapshot("before-switch");
  await tmux.type("four", "/new");
  await settled();
  showing.four = null;
  await snapshot("home-screen");
  await ask("four", "delta");
  await settled();
  await learn("delta");
  showing.four = "delta";
  await snapshot("switched-to-new");
  await choose("four", "gamma", "Another title");
  await snapshot("switched-by-list");

  // Stopped with job control: the shell is in front, not the client.
  tmux.key("two", "C-z");
  await delay(1500);
  await snapshot("suspended");
  if (!clientOf("two").foreground) await tmux.type("two", "fg");
  await settled();
  await snapshot("resumed-to-foreground");

  // The prototype shows a session's pane to a person's own tmux client.
  await end("three");
  await snapshot("exited");
  tmux.open("dashboard", project);
  const person = await tmux.attach("dashboard");
  for (const label of ["alpha", "beta", "gamma"]) {
    const before = tmux.nameOf(tmux.clientPane(person.name));
    const located = locate(label, "--client", person.name);
    trace("switch", { label, before, located, after: tmux.nameOf(tmux.clientPane(person.name)) });
    tmux.tmux("switch-client", "-c", person.name, "-t", "=dashboard:");
  }
  person.child.kill("SIGTERM");

  // A killed client leaves its record; the next one in that terminal is another.
  await end("one", "SIGKILL");
  await snapshot("killed");
  await start("one", "--session", sessions.beta);
  showing.one = "beta";
  await snapshot("restarted-after-kill");
  await end("one", "SIGTERM");
  await snapshot("terminated");
  tmux.tmux("kill-pane", "-t", tmux.names.two.id);
  delete tmux.names.two;
  await delay(1500);
  await snapshot("pane-closed");

  // A child session's view, which belongs to its root's Agent Session.
  const child = await request("POST", "/api/session", { title: "Child", parentID: sessions.alpha });
  assert.equal(child.status, 200, JSON.stringify(child.body));
  sessions.child = (child.body.data ?? child.body).id;
  await start("one", "--session", sessions.child);
  showing.one = "child";
  await snapshot("child-session");
  await end("one");
  // A record whose pid now belongs to another process: only the start time says so.
  const other = clientOf("four").pid;
  writeFileSync(path.join(presence, "reused.json"), JSON.stringify({ pid: other, startedAt: "Thu Jan 1 00:00:00 2026", sessionID: sessions.alpha, rootID: sessions.alpha, tabs: null }));
  await snapshot("reused-pid");
  rmSync(path.join(presence, "reused.json"));

  // Two clients on one terminal: the second is killed while the first is
  // stopped, and the first comes back.
  await start("shared", "--session", sessions.alpha);
  tmux.key("shared", "C-z");
  await waitFor(() => !clientOf("shared").foreground, "shared's client to stop");
  await tmux.type("shared", "stty sane; clear");
  await delay(500);
  await start("shared", "--session", sessions.delta);
  showing.shared = "delta";
  await snapshot("second-client");
  await end("shared", "SIGKILL", { sharing: true });
  await tmux.type("shared", "fg");
  await waitFor(() => clientOf("shared")?.foreground, "shared's first client");
  await settled();
  showing.shared = "alpha";
  await snapshot("second-killed-first-back");
  await end("shared");

  // A record that cannot be written after a switch. First only the writing
  // fails, so the old record is removed; then nothing in the directory can
  // change, so the old record stays and goes stale.
  const record = path.join(presence, `${clientOf("four").pid}.json`);
  mkdirSync(`${record}.tmp`);
  await choose("four", "delta", "Fixture complete");
  await snapshot("write-fails");
  rmSync(`${record}.tmp`, { recursive: true });
  await settled();
  await snapshot("write-works-again");
  chmodSync(presence, 0o500);
  await choose("four", "gamma", "Another title");
  await snapshot("write-and-removal-fail");
  chmodSync(presence, 0o700);
  await settled();
  await snapshot("directory-writable-again");

  // Standalone clients: one, two, one that switches, and closed ones.
  const standalone = async (name, label) => {
    const before = new Set(privateServers().map((entry) => entry.pid));
    await start(name, "--standalone");
    await ask(name, label);
    await settled();
    await learn(label);
    showing[name] = label;
    const servers = privateServers().filter((entry) => !before.has(entry.pid));
    const client = clientOf(name);
    hosts[label] = servers[0]?.pid;
    trace("standalone", { client: { pid: client.pid, terminal: terminalOf(client.pid) }, pane: tmux.names[name].tty,
      servers: servers.map((entry) => ({ pid: entry.pid, childOfClient: entry.ppid === client.pid, terminal: terminalOf(entry.pid), args: entry.cmdline })) });
  };
  await tmux.type("three", "clear");
  await standalone("three", "own");
  await snapshot("standalone-one");
  await standalone("one", "second");
  await snapshot("standalone-two");
  await tmux.type("three", "/new");
  await settled();
  showing.three = null;
  await snapshot("standalone-home");
  await ask("three", "later");
  await settled();
  await learn("later");
  hosts.later = hosts.own;
  showing.three = "later";
  await snapshot("standalone-switched");
  await end("three");
  await delay(1500);
  await snapshot("standalone-exited");
  await end("one", "SIGKILL");
  await delay(1500);
  await snapshot("standalone-killed");
} catch (error) {
  failure = error;
  trace("run.failed", { error: String(error?.stack ?? error).slice(0, 2000) });
} finally {
  tmux.stop();
  await delay(1000);
  const stopped = spawnSync("opencode", ["service", "stop"], { env, encoding: "utf8", timeout: 30000 });
  await delay(1000);
  // Only processes started with the fixture's own state directory.
  const left = fixtureProcesses();
  for (const entry of left) { try { process.kill(entry.pid, "SIGTERM"); } catch {} }
  await delay(1500);
  trace("stopped", { serviceStop: stopped.status, terminated: left.map((entry) => entry.comm), remaining: left.filter((entry) => alive(entry.pid)).length, sourceSHA256: sourceHashes() });
  model.closeAllConnections();
  model.close();
  // The copied release is large; the trace stays.
  rmSync(path.join(bin, "opencode"), { force: true });
}
console.log(failure ? `FAILED: ${failure.message}` : "Run complete");
console.log(`Trace: ${tracePath}`);
process.exit(failure ? 1 : 0);
