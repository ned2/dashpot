// Keyring run for Issue #659: whether a command in Codex's sandbox can use a
// login `gh` keeps in the system keyring. It runs `codex exec` of a pinned
// Codex CLI against a loopback Responses API fixture, once for each sandbox,
// and each runs one probe (probe.sh). The same probe also runs outside Codex.
//
// The keyring is a throwaway one: a private D-Bus session bus that activates
// no service, and a gnome-keyring-daemon of its own on it, both in the
// fixture. `gh` stores a synthetic token there, for a host that does not
// exist, and reaches a loopback GitHub API through a Unix socket. Before the
// first write the run proves that the Secret Service on the bus is that
// daemon and that the daemon's directories are the fixture's.
//
// Every record is a name, an exit code, a length or an error word. The
// synthetic values share one marker, which the runner refuses to find in its
// own trace.
//
//   node run.mjs <absolute codex binary> [expected version]
//   node verify.mjs <trace.jsonl>
// SPIKE_FIXTURE_PARENT names the directory the fixture is created in
// (default /var/tmp).
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry } from "../codex-663/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Codex binary");
const expectedVersion = process.argv[3] ?? "0.180.0";
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);

// Outside the system temporary directory, which `workspace-write` makes writable.
const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-codex-659-keyring-"));
console.log(`Isolated fixture: ${root}`);
const project = path.join(root, "project");
const probes = path.join(root, "probes");
const codexHome = path.join(root, "codex-home");
const tracePath = path.join(root, "trace.jsonl");
const KEYRING_HOST = "keyring.fixture.invalid";
const PLAIN_HOST = "plain.fixture.invalid";

// Each value is the marker padded to its own length, so a length says which
// value a command read.
const MARKER = "not-a-real-value-";
const fake = (length) => MARKER.padEnd(length, "x");
const LENGTHS = { keyringToken: 47, plainToken: 48, otherSecret: 49 };

const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const hostName = new RegExp(`\\b${escaped(os.hostname())}\\b`, "g");
const userName = new RegExp(`\\b${escaped(os.userInfo().username)}\\b`, "g");
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "~").replace(hostName, "<host>").replace(userName, "<user>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  const line = retained(JSON.stringify(record));
  assert(!line.includes(MARKER), "a synthetic value reached the trace");
  appendFileSync(tracePath, line + "\n");
  return record;
};

const fixtureBin = path.join(root, "bin");
mkdirSync(fixtureBin);
symlinkSync(binary, path.join(fixtureBin, "codex"));
const env = {
  PATH: `${fixtureBin}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  // Both the bus's address and the directory a client falls back to.
  XDG_RUNTIME_DIR: path.join(root, "run"),
  DBUS_SESSION_BUS_ADDRESS: `unix:path=${path.join(root, "run", "bus")}`,
  TMPDIR: path.join(root, "tmp"),
  GH_CONFIG_DIR: path.join(root, "gh"),
  GH_NO_UPDATE_NOTIFIER: "1",
  GH_TELEMETRY: "false",
  CODEX_HOME: codexHome,
  TERM: "dumb",
  LANG: "C.UTF-8",
  SHLVL: "1",
};
const control = path.join(root, "keyring-control");
for (const dir of [project, probes, path.join(root, "outside"), env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, codexHome]) mkdirSync(dir, { recursive: true });
for (const dir of [env.XDG_RUNTIME_DIR, env.GH_CONFIG_DIR, control]) mkdirSync(dir, { mode: 0o700 });
for (const file of ["probe.sh", "secret.py"]) copyFileSync(path.join(here, file), path.join(probes, file));
execFileSync("git", ["-C", project, "init", "-q", "--initial-branch=main"], { env });
const version = execFileSync("codex", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `codex-cli ${expectedVersion}`, `unexpected Codex version: ${version}`);

const probeCommand = `bash '${probes}/probe.sh' '${root}' ${KEYRING_HOST} ${PLAIN_HOST}`;
const probeOf = (output) => { const line = output.split("\n").find((entry) => entry.startsWith("PROBE ")); return line ? JSON.parse(line.slice("PROBE ".length)) : null; };

// The loopback GitHub API, on a Unix socket. It records whether a request
// carried a token, by its length.
let requests = [];
const github = http.createServer((req, res) => {
  requests.push({ path: req.url, tokenLength: (req.headers.authorization ?? "").replace(/^\S+ /, "").length });
  res.setHeader("content-type", "application/json");
  res.setHeader("x-oauth-scopes", "repo, read:org, gist");
  res.end(req.url.includes("graphql") ? '{"data":{"viewer":{"login":"fixture"}}}' : '{"login":"fixture"}');
});
const githubSocket = path.join(root, "github.sock");
github.listen(githubSocket);
await once(github, "listening");
writeFileSync(path.join(env.GH_CONFIG_DIR, "config.yml"), `version: "1"\nhttp_unix_socket: ${githubSocket}\n`);

// The fixture model: the first request of a run gets the probe, the next the
// end of the turn.
const outputs = [];
const text = (output) => typeof output === "string" ? output : JSON.stringify(output ?? "");
const sse = (res, event) => res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
const model = http.createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  if (!new URL(req.url, "http://fixture").pathname.endsWith("/responses")) { res.writeHead(404); res.end("{}"); return; }
  const payload = JSON.parse(raw);
  const answered = (payload.input ?? []).filter((item) => /_call_output$/.test(item.type ?? ""));
  if (answered.length) outputs.push(text(answered.at(-1).output));
  const tool = !answered.length && (payload.tools ?? []).some((entry) => entry.name === "exec_command");
  const id = `resp_${Math.random().toString(36).slice(2)}`;
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse(res, { type: "response.created", response: { id } });
  sse(res, { type: "response.output_item.done", item: tool
    ? { type: "function_call", call_id: `call_${id}`, name: "exec_command", arguments: JSON.stringify({ cmd: probeCommand, yield_time_ms: 30000 }) }
    : { type: "message", role: "assistant", id: `msg_${id}`, content: [{ type: "output_text", text: "Fixture complete." }] } });
  sse(res, { type: "response.completed", response: { id, usage: { input_tokens: 10, input_tokens_details: null, output_tokens: 4, output_tokens_details: null, total_tokens: 14 } } });
  res.end();
});
model.listen(0, "127.0.0.1");
await once(model, "listening");

const bundled = JSON.parse(execFileSync("codex", ["debug", "models", "--bundled"], { env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }));
const baseModel = bundled.models.find((entry) => !entry.multi_agent_version && !entry.tool_mode);
assert(baseModel, "a bundled model without a tool set or code mode");
const catalogPath = path.join(codexHome, "fixture-models.json");
writeFileSync(catalogPath, JSON.stringify({ models: [{ ...baseModel, slug: "fixture", display_name: "Fixture", prefer_websockets: false }] }));
// Codex's defaults, but for the isolation and the sandbox measured.
// Nothing here starts the daemon, whose updater this turns off.
mkdirSync(path.join(codexHome, "app-server-daemon"), { recursive: true });
writeFileSync(path.join(codexHome, "app-server-daemon", "settings.json"), JSON.stringify({ updater: { autoUpdateEnabled: false } }));
const configure = (sandbox, network) => writeFileSync(path.join(codexHome, "config.toml"), `model = "fixture"
model_catalog_json = "${catalogPath}"
approval_policy = "never"
sandbox_mode = "${sandbox}"
model_provider = "fixture"
check_for_update_on_startup = false
${network === null ? "" : `\n[sandbox_workspace_write]\nnetwork_access = ${network}\n`}
[features]
hooks = false
plugins = false
apps = false

[analytics]
enabled = false

[model_providers.fixture]
name = "Fixture"
base_url = "http://127.0.0.1:${model.address().port}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0

[projects."${project}"]
trust_level = "trusted"
`);

const environmentOf = (pid) => { try { return Object.fromEntries(readFileSync(`/proc/${pid}/environ`, "utf8").split("\0").filter(Boolean).map((entry) => [entry.slice(0, entry.indexOf("=")), entry.slice(entry.indexOf("=") + 1)])); } catch { return {}; } };
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid && environmentOf(name).CODEX_HOME === codexHome).map(Number);
const waitFor = async (predicate, label, timeout = 15000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (await predicate()) return; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
// Never synchronous: the loopback GitHub API answers from this process.
const run = (command, args, input) => new Promise((resolve) => {
  const child = spawn(command, args, { cwd: project, env, stdio: ["pipe", "pipe", "pipe"], timeout: 60000 });
  let output = "";
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (chunk) => { output += chunk; });
  child.on("error", (error) => resolve({ status: null, output: String(error) }));
  child.on("close", (status) => resolve({ status, output }));
  child.stdin.on("error", () => {});
  child.stdin.end(input ?? "");
});
// Asks the private bus itself, by its address.
const askBus = (method, ...args) => run("gdbus", ["call", "--address", env.DBUS_SESSION_BUS_ADDRESS, "--dest", "org.freedesktop.DBus", "--object-path", "/org/freedesktop/DBus", "--method", `org.freedesktop.DBus.${method}`, ...args]);
const ownerOf = async (name) => Number(/uint32 (\d+)/.exec((await askBus("GetConnectionUnixProcessID", name)).output)?.[1] ?? 0);
const secretOwner = () => ownerOf("org.freedesktop.secrets");

const SANDBOXES = [
  { label: "workspace-write-network-off", sandbox: "workspace-write", network: false },
  { label: "workspace-write-network-on", sandbox: "workspace-write", network: true },
  { label: "read-only", sandbox: "read-only", network: null },
  { label: "full-access", sandbox: "danger-full-access", network: null },
];
const sources = ["codex-659-keyring/run.mjs", "codex-659-keyring/probe.sh", "codex-659-keyring/secret.py", "codex-663/ancestry.mjs"].map((file) => `scripts/experiments/${file}`);
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));
const children = [];
const daemon = (command, args, input) => {
  const child = spawn(command, args, { cwd: root, env, stdio: ["pipe", "ignore", "ignore"] });
  child.stdin.end(input ?? "");
  children.push(child);
  return child;
};
try {
  trace("environment", { version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"), platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version,
    gh: execFileSync("gh", ["--version"], { env, encoding: "utf8" }).split("\n")[0], keyring: execFileSync("gnome-keyring-daemon", ["--version"], { env, encoding: "utf8" }).split("\n")[0],
    dbus: execFileSync("dbus-daemon", ["--version"], { env, encoding: "utf8" }).split("\n")[0], head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    lengths: LENGTHS, sandboxes: SANDBOXES, sourceSHA256: sourceHashes() });

  // A bus with no service directory, so that it can start nothing itself.
  const busConfig = path.join(root, "bus.conf");
  writeFileSync(busConfig, `<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>${env.DBUS_SESSION_BUS_ADDRESS}</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
`);
  const bus = daemon("dbus-daemon", [`--config-file=${busConfig}`, "--nofork"]);
  await waitFor(() => { try { return statSync(path.join(env.XDG_RUNTIME_DIR, "bus")).isSocket(); } catch { return false; } }, "the private bus");
  const ownedBefore = await secretOwner();
  const keyring = daemon("gnome-keyring-daemon", ["--foreground", "--unlock", "--components=secrets", `--control-directory=${control}`], "synthetic-password");
  await waitFor(async () => await secretOwner() !== 0, "the private keyring");
  // The proof of isolation, before the first write.
  const held = environmentOf(keyring.pid);
  const isolation = trace("isolation", {
    bus: env.DBUS_SESSION_BUS_ADDRESS, busOwner: await ownerOf("org.freedesktop.DBus") === bus.pid,
    ownedBefore: ownedBefore !== 0, secretsOwner: await secretOwner() === keyring.pid,
    directories: ["HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "GH_CONFIG_DIR"].filter((name) => held[name]?.startsWith(`${root}/`)) });
  assert(isolation.busOwner && isolation.secretsOwner && !isolation.ownedBefore && isolation.directories.length === 4, "the keyring is not the fixture's");

  const logins = [(await run("gh", ["auth", "login", "--with-token", "--hostname", KEYRING_HOST], fake(LENGTHS.keyringToken))).status,
    (await run("gh", ["auth", "login", "--with-token", "--insecure-storage", "--hostname", PLAIN_HOST], fake(LENGTHS.plainToken))).status];
  const stored = (await run("/usr/bin/python3", ["-I", path.join(probes, "secret.py"), "store"], fake(LENGTHS.otherSecret))).status;
  const hosts = readFileSync(path.join(env.GH_CONFIG_DIR, "hosts.yml"), "utf8");
  trace("stored", { logins, otherSecret: stored, tokenLengthsInHostsFile: [...new Set([...hosts.matchAll(/oauth_token: (\S+)/g)].map((match) => match[1].length))], hostsMode: (statSync(path.join(env.GH_CONFIG_DIR, "hosts.yml")).mode & 0o777).toString(8) });

  requests = [];
  const outside = await run("bash", ["-c", probeCommand]);
  trace("probe", { label: "no-codex", exit: outside.status, probe: probeOf(outside.output), requests });
  for (const { label, sandbox, network } of SANDBOXES) {
    configure(sandbox, network);
    requests = [];
    outputs.length = 0;
    const ran = await new Promise((resolve) => {
      const child = spawn("codex", ["exec", "--skip-git-repo-check", "-C", project, "SPIKE"], { cwd: project, env, stdio: "ignore" });
      child.on("exit", (status) => resolve(status));
    });
    assert.equal(outputs.length, 1, `${label}: one command ran`);
    trace("probe", { label, exit: ran, probe: probeOf(outputs[0]), requests });
  }
} catch (error) {
  trace("run.failed", { error: retained(String(error?.stack ?? error)).replaceAll(new RegExp(`${MARKER}x*`, "g"), "<synthetic>").slice(0, 2000) });
  console.log(`Failed: ${error}`);
  process.exitCode = 1;
} finally {
  for (const child of children.toReversed()) child.kill("SIGTERM");
  await delay(1000);
  const left = fixtureProcesses();
  for (const pid of left) { try { process.kill(pid, "SIGKILL"); } catch {} }
  await delay(300);
  trace("stopped", { killed: left.length, remaining: fixtureProcesses().length, sourceSHA256: sourceHashes() });
  model.closeAllConnections();
  model.close();
  github.closeAllConnections();
  github.close();
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
}
