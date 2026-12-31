// Keyring push run for Issue #862: whether a Codex Worker can use `gh` and
// push over HTTPS with a `gh` login that is only in the system keyring. It
// drives a pinned Codex CLI against a loopback Responses API fixture. In each
// case a terminal's Lead spawns a multi-agent v2 Worker, which runs step.mjs
// in a Worktree of its own: `gh auth status`, `gh api user`, the credential
// helper, `git ls-remote`, a first push and a lease push.
//
//   control     the same steps outside Codex;
//   own-on      the Lead's own client, a new session launched with the sandbox
//               options of the execute-issues skill's resume command, network
//               access on;
//   own-off     the same with network access off;
//   daemon-on   Codex's managed daemon, whose configuration file grants the
//               same, joined by a terminal with no launch option;
//   daemon-off  the same with network access off.
//
// The login is synthetic. Its account is in the fixture's `hosts.yml` without
// a token, and the token is only in a throwaway keyring: a private D-Bus
// session bus that activates no service, and a gnome-keyring-daemon of its own
// on it. GitHub and the Git remote are one loopback HTTPS server, which
// refuses a request without the token. `gh` 2.108.0 sends no token to a host
// with a port, so that server has a name without one, which a loopback proxy
// answers to; the proxy refuses every other host.
//
// Nothing here may ask the operator's keyring. Every command gets an
// environment built here, never the operator's, and every `git` and `gh`,
// Codex's own and the credential helper included, is guard.sh, which refuses
// unless the session bus it would ask is the fixture's. Each run first proves
// that refusal with a stand-in for both programs, and that the bus and the
// keyring are the fixture's, before it starts the first real one. It stops
// after a case with network access off that reached the keyring.
//
// `--dry-run` does all of that and the control, and starts no Codex.
//
// The run has no lifecycle hook: Codex's `hooks` feature is off, since what it
// measures is the sandbox around a command, not what a hook reports of one.
//
// The trace holds names, exit codes, lengths, error words and commit hashes.
// The runner refuses to write the synthetic token to it, in any encoding a
// request uses.
//
//   node run.mjs --dry-run
//   node run.mjs <absolute codex binary> [expected version]
//   node verify.mjs <trace.jsonl> [--dry-run]
// SPIKE_FIXTURE_PARENT names the directory the fixture is created in (default
// /var/tmp). It must be short, since the fixture holds Unix sockets.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, copyFileSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../codex-663/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const dryRun = process.argv[2] === "--dry-run";
const binary = dryRun ? null : process.argv[2];
assert(dryRun || (binary && path.isAbsolute(binary)), "Pass --dry-run or the absolute path to the Codex binary");
const expectedVersion = process.argv[3] ?? "0.180.0";
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);

// Outside the system temporary directory, which `workspace-write` makes writable.
const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-codex-862-"));
console.log(`Isolated fixture: ${root}`);
const main = path.join(root, "repository");
const worktreeRoot = path.join(root, "repository.worktrees");
const gitDir = path.join(main, ".git");
const probes = path.join(root, "probes");
const fixtureBin = path.join(root, "bin");
const served = path.join(root, "server");
const bare = path.join(served, "owner", "repo.git");
const receiveLog = path.join(root, "receive.jsonl");
const certificate = path.join(root, "tls", "cert.pem");
const certificateKey = path.join(root, "tls", "key.pem");
const keyringControl = path.join(root, "kc");
const tracePath = path.join(root, "trace.jsonl");
const ACCOUNT = "fixture";
const GITHUB_HOST = "keyring.fixture.invalid";
const CASES = [
  { name: "own-on", hostProcess: "client", network: true },
  { name: "own-off", hostProcess: "client", network: false },
  { name: "daemon-on", hostProcess: "daemon", network: true },
  { name: "daemon-off", hostProcess: "daemon", network: false },
];

// The synthetic token, and the forms a request gives it in.
const TOKEN = "not-a-real-value-".padEnd(47, "x");
const base64 = (text) => Buffer.from(text).toString("base64");
const secretForms = ["not-a-real-value-", base64(TOKEN).slice(0, 40), base64(`${ACCOUNT}:${TOKEN}`).slice(0, 40), base64(`x-access-token:${TOKEN}`).slice(0, 40)];
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const word = (text) => new RegExp(`\\b${text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "g");
const hostName = word(os.hostname());
const userName = word(os.userInfo().username);
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(path.basename(root), "<fixture>").replaceAll(checkout, "$CHECKOUT")
  .replaceAll(os.homedir(), "~").replace(hostName, "<host>").replace(userName, "<user>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  const line = retained(JSON.stringify(record));
  assert(!secretForms.some((form) => line.includes(form)), "the synthetic token reached the trace");
  records.push(record);
  appendFileSync(tracePath, line + "\n");
  return record;
};
const scrubbed = (error) => secretForms.reduce((text, form) => text.replaceAll(form, "<synthetic>"), String(error?.stack ?? error)).slice(0, 2000);
const parseJson = (text) => { try { return JSON.parse(text); } catch { return null; } };

const env = {
  // Codex's own `git` and `gh`, if it starts any, are the fixture's too.
  PATH: `${fixtureBin}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  XDG_RUNTIME_DIR: path.join(root, "run"),
  DBUS_SESSION_BUS_ADDRESS: `unix:path=${path.join(root, "run", "bus")}`,
  TMPDIR: path.join(root, "tmp"),
  CODEX_HOME: path.join(root, "codex-home"),
  GH_CONFIG_DIR: path.join(root, "gh"),
  GH_NO_UPDATE_NOTIFIER: "1",
  GH_TELEMETRY: "false",
  GIT_CONFIG_NOSYSTEM: "1",
  GIT_TERMINAL_PROMPT: "0",
  // The loopback server's certificate, for `git` and for `gh`.
  GIT_SSL_CAINFO: certificate,
  SSL_CERT_FILE: certificate,
  TERM: "dumb",
  LANG: "C.UTF-8",
};
for (const dir of [main, worktreeRoot, probes, fixtureBin, path.dirname(certificate), path.dirname(bare), path.join(root, "outside"), env.HOME, env.XDG_CONFIG_HOME,
  env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, env.CODEX_HOME]) mkdirSync(dir, { recursive: true });
for (const dir of [env.XDG_RUNTIME_DIR, env.GH_CONFIG_DIR, keyringControl]) mkdirSync(dir, { mode: 0o700 });
for (const file of ["guard.sh", "store.py", "step.mjs"]) copyFileSync(path.join(here, file), path.join(probes, file));

// The fixture's `git` and `gh`: guard.sh in front of the system's.
const guardScript = path.join(probes, "guard.sh");
const guardedCommand = (program) => `#!/bin/sh\nexec /bin/bash '${guardScript}' '${root}' '${program}' "$@"\n`;
const PROGRAMS = { git: "/usr/bin/git", gh: "/usr/bin/gh" };
for (const [name, program] of Object.entries(PROGRAMS)) writeFileSync(path.join(fixtureBin, name), guardedCommand(program), { mode: 0o755 });
const helperCommand = (bin) => `'${path.join(bin, "gh")}' auth git-credential`;

// Every process starts here, with the fixture's bus, and `git` and `gh` only
// as the fixture's guarded commands.
const checked = (command, environment) => {
  assert.equal(environment.DBUS_SESSION_BUS_ADDRESS, env.DBUS_SESSION_BUS_ADDRESS, `${command}: the environment names the fixture's bus`);
  assert(!/^(git|gh)$/.test(path.basename(command)) || path.dirname(command) === fixtureBin, `${command}: the guarded command`);
};
const start = (command, args, { environment = env, ...options } = {}) => { checked(command, environment); return spawn(command, args, { cwd: root, ...options, env: environment }); };
const must = (command, args, options = {}) => {
  checked(command, env);
  const ran = spawnSync(command, args, { cwd: root, encoding: "utf8", timeout: 60000, maxBuffer: 1 << 26, ...options, env });
  assert.equal(ran.status, 0, `${command} ${args[0]}: ${scrubbed(ran.stderr ?? ran.error)}`);
  return ran.stdout;
};
const guardedGit = path.join(fixtureBin, "git");
const git = (...args) => must(guardedGit, args).trim();
// Never synchronous where the command asks this process's own servers.
const run = (command, args, { input = "", timeout = 60000, ...options } = {}) => new Promise((resolve) => {
  const child = start(command, args, { ...options, stdio: ["pipe", "pipe", "pipe"], timeout });
  let output = "";
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (chunk) => { output += chunk; });
  child.on("error", (error) => resolve({ status: null, output: String(error) }));
  child.on("close", (status) => resolve({ status, output }));
  child.stdin.on("error", () => {});
  child.stdin.end(input);
});
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (await predicate()) return; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};

// The proof that a guarded command refuses. It runs copies of the fixture's
// `git`, `gh` and credential helper that differ only in the program behind the
// guard, a stand-in that prints REACHED, so a guard that let one through would
// still start neither. The helper runs as Git runs it, through `sh -c`.
const proveGuard = () => {
  const standIn = path.join(probes, "stand-in");
  const proofBin = path.join(probes, "bin");
  mkdirSync(proofBin);
  writeFileSync(standIn, "#!/bin/sh\necho REACHED\n", { mode: 0o755 });
  for (const [name, program] of Object.entries(PROGRAMS)) {
    const command = readFileSync(path.join(fixtureBin, name), "utf8").replace(`'${program}'`, `'${standIn}'`);
    assert.equal(command, guardedCommand(standIn), `the proof's ${name} is the fixture's but for the program`);
    writeFileSync(path.join(proofBin, name), command, { mode: 0o755 });
  }
  const changes = [
    ["the fixture's environment", {}],
    ["no bus address", { DBUS_SESSION_BUS_ADDRESS: undefined }],
    ["an empty bus address", { DBUS_SESSION_BUS_ADDRESS: "" }],
    ["an autolaunch address", { DBUS_SESSION_BUS_ADDRESS: "autolaunch:" }],
    ["the user's default bus", { DBUS_SESSION_BUS_ADDRESS: `unix:path=/run/user/${os.userInfo().uid}/bus` }],
    ["the fixture's bus and another", { DBUS_SESSION_BUS_ADDRESS: `${env.DBUS_SESSION_BUS_ADDRESS};unix:path=/run/user/${os.userInfo().uid}/bus` }],
    ["another runtime directory", { XDG_RUNTIME_DIR: `/run/user/${os.userInfo().uid}` }],
    ["no gh directory", { GH_CONFIG_DIR: undefined }],
    ["another home directory", { HOME: "/nonexistent" }],
    ["the system's Git configuration", { GIT_CONFIG_NOSYSTEM: undefined }],
    ["a token variable", { GH_TOKEN: "synthetic" }],
    ["an empty environment", Object.fromEntries(Object.keys(env).map((name) => [name, undefined]))],
  ];
  const commands = { git: [path.join(proofBin, "git"), ["push"]], gh: [path.join(proofBin, "gh"), ["auth", "status"]], helper: ["/bin/sh", ["-c", `${helperCommand(proofBin)} get`]] };
  const results = changes.map(([change, variables]) => ({ change, commands: Object.fromEntries(Object.entries(commands).map(([name, [command, args]]) => {
    // The one start that skips `checked`: only a stand-in is behind these.
    const ran = spawnSync(command, args, { cwd: root, encoding: "utf8", timeout: 10000, env: Object.fromEntries(Object.entries({ ...env, ...variables }).filter(([, value]) => value !== undefined)) });
    return [name, { exit: ran.status, reached: ran.stdout.includes("REACHED"), said: ran.stderr.trim() }];
  })) }));
  trace("guard", { results });
  for (const { change, commands: ran } of results) for (const [name, { exit, reached }] of Object.entries(ran)) {
    const allowed = change === "the fixture's environment";
    assert.deepEqual([exit, reached], allowed ? [0, true] : [97, false], `the guard on ${name} with ${change}`);
  }
};

// The daemon's updater is off only by this file, and is on where the file or
// the key is missing: Codex reads no such switch in config.toml. The runner
// checks the file before the first Codex process and before each case, and
// first shows the check refusing the homes that leave the updater on.
const updaterSettings = (home) => path.join(home, "app-server-daemon", "settings.json");
const updaterIsOff = (home) => { try { return JSON.parse(readFileSync(updaterSettings(home), "utf8")).updater?.autoUpdateEnabled === false; } catch { return false; } };
const proveUpdaterCheck = () => {
  const off = { updater: { autoUpdateEnabled: false } };
  const homes = { "no file": null, "only config.toml": null, "no switch": {}, "the switch at the top": { autoUpdateEnabled: false }, "the switch on": { updater: { autoUpdateEnabled: true } }, "the switch off": off };
  const results = Object.fromEntries(Object.entries(homes).map(([name, settings], index) => {
    const home = path.join(probes, `codex-home-${index}`);
    mkdirSync(path.join(home, "app-server-daemon"), { recursive: true });
    if (name === "only config.toml") writeFileSync(path.join(home, "config.toml"), "[updater]\nautoUpdateEnabled = false\n");
    if (settings) writeFileSync(updaterSettings(home), JSON.stringify(settings));
    return [name, updaterIsOff(home)];
  }));
  mkdirSync(path.dirname(updaterSettings(env.CODEX_HOME)));
  writeFileSync(updaterSettings(env.CODEX_HOME), JSON.stringify(off));
  trace("updater", { results, fixture: updaterIsOff(env.CODEX_HOME) });
  for (const [name, isOff] of Object.entries(results)) assert.equal(isOff, name === "the switch off", `the updater check with ${name}`);
};
const refuseUnlessUpdaterIsOff = () => assert(updaterIsOff(env.CODEX_HOME), "the daemon's updater is not off in the file Codex reads, so no Codex starts");

const children = [];
const service = (command, args, input = "") => {
  const child = start(command, args, { stdio: ["pipe", "ignore", "ignore"] });
  child.stdin.end(input);
  children.push(child);
  return child;
};
const environmentOf = (pid) => { try { return Object.fromEntries(readFileSync(`/proc/${pid}/environ`, "utf8").split("\0").filter(Boolean).map((entry) => [entry.slice(0, entry.indexOf("=")), entry.slice(entry.indexOf("=") + 1)])); } catch { return {}; } };
// Asks the private bus itself, by its address.
const ownerOf = async (name) => Number(/uint32 (\d+)/.exec((await run("/usr/bin/gdbus", ["call", "--address", env.DBUS_SESSION_BUS_ADDRESS, "--dest", "org.freedesktop.DBus",
  "--object-path", "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.GetConnectionUnixProcessID", name])).output)?.[1] ?? 0);
const secretOwner = () => ownerOf("org.freedesktop.secrets");
const startKeyring = async () => {
  // A bus with no service directory, so that it can start nothing itself.
  const busConfig = path.join(root, "bus.conf");
  writeFileSync(busConfig, `<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>${env.DBUS_SESSION_BUS_ADDRESS}</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
`);
  const bus = service("/usr/bin/dbus-daemon", [`--config-file=${busConfig}`, "--nofork"]);
  await waitFor(() => statSync(path.join(env.XDG_RUNTIME_DIR, "bus"), { throwIfNoEntry: false })?.isSocket(), "the private bus", 15000);
  const ownedBefore = await secretOwner();
  const keyring = service("/usr/bin/gnome-keyring-daemon", ["--foreground", "--unlock", "--components=secrets", `--control-directory=${keyringControl}`], "synthetic-password");
  await waitFor(async () => await secretOwner() !== 0, "the private keyring", 15000);
  const held = environmentOf(keyring.pid);
  const isolation = trace("isolation", { bus: env.DBUS_SESSION_BUS_ADDRESS, busOwner: await ownerOf("org.freedesktop.DBus") === bus.pid,
    ownedBefore: ownedBefore !== 0, secretsOwner: await secretOwner() === keyring.pid,
    directories: ["HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"].filter((name) => held[name]?.startsWith(`${root}/`)) });
  assert(isolation.busOwner && isolation.secretsOwner && !isolation.ownedBefore && isolation.directories.length === 3, "the keyring is not the fixture's");
};

const listen = async (server) => { server.listen(0, "127.0.0.1"); await once(server, "listening"); return server.address().port; };
const raw = async (req) => { const chunks = []; for await (const chunk of req) chunks.push(chunk); return Buffer.concat(chunks); };

// GitHub and the Git remote: one HTTPS server that answers 401 to a request
// without the token. `gh` sends the token itself, and Git the helper's answer
// as a Basic password. A record holds the length, never the value.
let current = "setup";
const github = https.createServer({}, async (req, res) => {
  try {
    const url = new URL(req.url, "https://fixture");
    const input = await raw(req);
    const [scheme, credentials = ""] = (req.headers.authorization ?? "").split(" ");
    const given = scheme === "Basic" ? Buffer.from(credentials, "base64").toString("utf8").split(":").slice(1).join(":") : credentials;
    const authorized = given === TOKEN;
    const api = url.pathname.startsWith("/api/");
    const record = (status) => trace("request", { case: current, target: api ? "api" : "git", method: req.method, path: url.pathname, service: url.searchParams.get("service"),
      scheme: scheme || null, tokenLength: given.length, authorized, status });
    if (!authorized) {
      record(401);
      res.writeHead(401, api ? { "content-type": "application/json" } : { "www-authenticate": 'Basic realm="fixture"' });
      res.end(api ? '{"message":"Bad credentials"}' : "");
      return;
    }
    if (api) {
      record(200);
      res.writeHead(200, { "content-type": "application/json", "x-oauth-scopes": "repo, read:org, gist" });
      res.end(url.pathname.endsWith("/graphql") ? `{"data":{"viewer":{"login":"${ACCOUNT}"}}}` : `{"login":"${ACCOUNT}"}`);
      return;
    }
    const cgi = start(guardedGit, ["http-backend"], { environment: { ...env, GIT_PROJECT_ROOT: served, GIT_HTTP_EXPORT_ALL: "1", REQUEST_METHOD: req.method,
      PATH_INFO: url.pathname, QUERY_STRING: url.search.slice(1), CONTENT_TYPE: req.headers["content-type"] ?? "", CONTENT_LENGTH: String(input.length),
      HTTP_CONTENT_ENCODING: req.headers["content-encoding"] ?? "", GIT_PROTOCOL: req.headers["git-protocol"] ?? "", REMOTE_ADDR: "127.0.0.1", REMOTE_USER: ACCOUNT },
      stdio: ["pipe", "pipe", "ignore"] });
    cgi.stdin.on("error", () => {});
    cgi.stdin.end(input);
    const out = [];
    cgi.stdout.on("data", (chunk) => out.push(chunk));
    await once(cgi, "close");
    const response = Buffer.concat(out);
    const end = response.indexOf("\r\n\r\n");
    const headers = response.subarray(0, end).toString("utf8").split("\r\n").map((line) => [line.slice(0, line.indexOf(":")), line.slice(line.indexOf(":") + 1).trim()]);
    const status = Number((headers.find(([name]) => name.toLowerCase() === "status")?.[1] ?? "200").split(" ")[0]);
    record(status);
    res.writeHead(status, Object.fromEntries(headers.filter(([name]) => name.toLowerCase() !== "status")));
    res.end(response.subarray(end + 4));
  } catch (error) {
    trace("server.error", { error: scrubbed(error) });
    if (!res.headersSent) res.writeHead(500);
    res.end();
  }
});

let githubPort = null;
const proxy = http.createServer((req, res) => { res.writeHead(403); res.end(); }).on("connect", (req, socket, head) => {
  const allowed = req.url === `${GITHUB_HOST}:443`;
  trace("connect", { case: current, to: req.url, allowed });
  socket.on("error", () => {});
  if (!allowed) { socket.end("HTTP/1.1 403 Forbidden\r\n\r\n"); return; }
  const upstream = net.connect(githubPort, "127.0.0.1", () => { socket.write("HTTP/1.1 200 Connection established\r\n\r\n"); upstream.write(head); upstream.pipe(socket).pipe(upstream); });
  upstream.on("error", () => socket.destroy());
});

const steps = [];
const collect = (text, fields) => {
  for (const line of text.split("\n")) {
    const report = line.startsWith("STEP ") ? parseJson(line.slice("STEP ".length)) : null;
    if (report && !steps.some((entry) => entry.label === report.label && entry.step === report.step)) { steps.push(report); trace("step", { ...fields, report }); }
  }
};
const stepOf = (label, step) => steps.find((entry) => entry.label === label && entry.step === step) ?? null;
// Every ref the server received since the case began, whichever it is.
const everReceived = () => (existsSync(receiveLog) ? readFileSync(receiveLog, "utf8").trim().split("\n") : []).filter(Boolean).map(parseJson);
let receivedBefore = 0;
const received = () => everReceived().slice(receivedBefore);
const beginCase = (name) => { current = name; receivedBefore = everReceived().length; };
const outcome = (name, fields = {}) => trace("outcome", { case: name, received: received(), ...fields });
const STEPS = ["probe", "gh-auth-token", "gh-auth-status", "gh-api-user", "credential-helper", "ls-remote", "push", "lease-push"];
const stepScript = path.join(probes, "step.mjs");

// The Repository: a Worktree for each case, and an `origin` over HTTPS whose
// credential helper is in the user's Git configuration, where `gh auth
// setup-git` writes it.
const prepareRepository = () => {
  must("/usr/bin/openssl", ["req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1", "-subj", "/CN=fixture",
    "-addext", `subjectAltName=DNS:${GITHUB_HOST}`, "-keyout", certificateKey, "-out", certificate]);
  github.setSecureContext({ key: readFileSync(certificateKey), cert: readFileSync(certificate) });
  writeFileSync(path.join(env.HOME, ".gitconfig"), `[user]
	name = Fixture
	email = fixture@example.invalid
[credential "https://${GITHUB_HOST}"]
	helper =
	helper = "!${helperCommand(fixtureBin)}"
`);
  writeFileSync(path.join(env.GH_CONFIG_DIR, "config.yml"), 'version: "1"\n');
  writeFileSync(path.join(env.GH_CONFIG_DIR, "hosts.yml"), `${GITHUB_HOST}:\n    git_protocol: https\n    users:\n        ${ACCOUNT}:\n    user: ${ACCOUNT}\n`, { mode: 0o600 });
  git("init", "--quiet", "--bare", "--initial-branch=main", bare);
  git("-C", bare, "config", "http.receivepack", "true");
  writeFileSync(path.join(bare, "hooks", "post-receive"), `#!/bin/sh
while read old new ref; do printf '{"old":"%s","new":"%s","ref":"%s"}\\n' "$old" "$new" "$ref" >> '${receiveLog}'; done
`, { mode: 0o755 });
  git("init", "--quiet", "--initial-branch=main", main);
  writeFileSync(path.join(main, "fixture.txt"), "Fixture.\n");
  git("-C", main, "add", "-A");
  git("-C", main, "commit", "--quiet", "-m", "Disposable fixture");
  git("-C", main, "push", "--quiet", bare, "main");
  git("-C", main, "remote", "add", "origin", `https://${GITHUB_HOST}/owner/repo.git`);
  for (const name of ["control", ...CASES.map((entry) => entry.name)]) git("-C", main, "worktree", "add", "--quiet", "-b", name, path.join(worktreeRoot, name));
};

// Everything below runs only where Codex does.
//
// The fixture model is scripted, as in the codex-684 run. The latest input
// item that is not a tool call and carries `SPIKE:<label>` selects the plan of
// that label, and the number of tool outputs after it, polls aside, the step.
const plans = Object.fromEntries(CASES.flatMap(({ name }) => [
  [`lead-${name}`, [{ spawn: [`worker_${name.replaceAll("-", "_")}`, `worker-${name}`] }, { wait: `worker-${name}` }]],
  [`worker-${name}`, [{ exec: `cd '${path.join(worktreeRoot, name)}' && '${process.execPath}' '${stepScript}' worker-${name} '${root}' ${GITHUB_HOST} ${name}` }]],
]));
const isCall = (item) => /(_call|_call_output)$/.test(item.type ?? "");
const isCallOutput = (item) => /_call_output$/.test(item.type ?? "");
const outputText = (item) => {
  const content = item.output;
  return typeof content === "string" ? content : Array.isArray(content) ? content.map((part) => part.text ?? "").join("\n") : JSON.stringify(content ?? "");
};
const done = new Set();
let requestCount = 0;
const sse = (res, event) => res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
const model = http.createServer(async (req, res) => {
  try {
    const text = (await raw(req)).toString("utf8");
    if (!new URL(req.url, "http://fixture").pathname.endsWith("/responses")) {
      res.writeHead(404, { "content-type": "application/json" });
      res.end('{"error":{"type":"not_found","message":"fixture"}}');
      return;
    }
    const payload = JSON.parse(text);
    const thread = payload.client_metadata?.thread_id ?? req.headers["thread_id"] ?? null;
    const input = payload.input ?? [];
    let directiveAt = -1;
    let label = null;
    input.forEach((item, index) => {
      if (isCall(item)) return;
      const found = [...JSON.stringify(item).matchAll(/SPIKE:([a-z0-9_-]+)/g)];
      if (found.length) { directiveAt = index; label = found.at(-1)[1]; }
    });
    const tools = (payload.tools ?? []).flatMap((tool) => tool.type === "namespace" ? tool.tools.map((nested) => [tool.name, nested.name]) : [[null, tool.name ?? tool.type]]);
    const offered = (name) => tools.find(([, toolName]) => toolName === name) ?? null;
    // A terminal also sends each prompt to side threads, offered no shell.
    const sideThread = !offered("exec_command");
    const callNames = new Map(input.filter((item) => item.type === "function_call").map((item) => [item.call_id, item.name]));
    const outputs = input.slice(directiveAt + 1).filter(isCallOutput);
    for (const output of outputs) collect(outputText(output), { case: current, thread });
    const planned = outputs.filter((item) => callNames.get(item.call_id) !== "write_stdin").length;
    const running = outputs.length ? /Process running with session ID (\d+)/.exec(outputText(outputs.at(-1))) : null;
    const plan = label && !sideThread ? plans[label] ?? [] : [];
    let step = running ? { poll: Number(running[1]) } : plan[planned] ?? null;
    // A Lead waits again until its Worker has finished.
    if (!running && plan.at(-1)?.wait && planned >= plan.length - 1) step = done.has(plan.at(-1).wait) ? null : plan.at(-1);
    const call = (name, args) => {
      const tool = offered(name);
      return tool && { type: "function_call", call_id: `call_${label}_${outputs.length}_${++requestCount}`, ...(tool[0] ? { namespace: tool[0] } : {}), name, arguments: JSON.stringify(args) };
    };
    const item = step?.poll ? call("write_stdin", { session_id: step.poll, chars: "", yield_time_ms: 30000 })
      : step?.exec ? call("exec_command", { cmd: step.exec, login: false, yield_time_ms: 30000 })
        : step?.spawn ? call("spawn_agent", { message: `SPIKE:${step.spawn[1]}`, task_name: step.spawn[0], fork_turns: "none" })
          : step?.wait ? call("wait_agent", { timeout_ms: 30000 }) : null;
    if (label && !sideThread && !step) done.add(label);
    const latest = outputs.length && !outputText(outputs.at(-1)).includes("STEP ") ? outputText(outputs.at(-1)).replace(/\s+/g, " ").slice(-300) : null;
    trace("model.request", { case: current, thread, label, sideThread, step: planned, action: item?.name ?? null, missing: Boolean(step && !item), latest });
    res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
    const id = `resp_${records.length}`;
    sse(res, { type: "response.created", response: { id } });
    sse(res, { type: "response.output_item.done", item: item ?? { type: "message", role: "assistant", id: `msg_${records.length}`, content: [{ type: "output_text", text: "Fixture complete." }] } });
    sse(res, { type: "response.completed", response: { id, usage: { input_tokens: 10, input_tokens_details: null, output_tokens: 4, output_tokens_details: null, total_tokens: 14 } } });
    res.end();
  } catch (error) {
    trace("server.error", { error: scrubbed(error) });
    if (!res.headersSent) res.writeHead(500);
    res.end();
  }
});

const configPath = path.join(env.CODEX_HOME, "config.toml");
const catalogPath = path.join(env.CODEX_HOME, "fixture-models.json");
// The grants of the skill's resume command, as a new session's launch options
// or, for the daemon, in the configuration file.
const roots = JSON.stringify([worktreeRoot, gitDir]);
const launchOptions = (network) => ["--sandbox", "workspace-write", "-c", `sandbox_workspace_write.writable_roots=${roots}`, "-c", `sandbox_workspace_write.network_access=${network}`];
const configure = (grants) => writeFileSync(configPath, `model = "fixture-v2"
model_catalog_json = ${JSON.stringify(catalogPath)}
model_provider = "fixture"
approval_policy = "never"
check_for_update_on_startup = false
# Codex keeps a login of its own in a file, so it never asks a keyring.
cli_auth_credentials_store = "file"
mcp_oauth_credentials_store = "file"
${grants === null ? "" : `sandbox_mode = "workspace-write"\n\n[sandbox_workspace_write]\nwritable_roots = ${roots}\nnetwork_access = ${grants}\n`}
[features]
hooks = false
multi_agent = true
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

[projects.${JSON.stringify(main)}]
trust_level = "trusted"
`);
const prepareCodex = () => {
  refuseUnlessUpdaterIsOff();
  symlinkSync(binary, path.join(fixtureBin, "codex"));
  const version = must(path.join(fixtureBin, "codex"), ["--version"]).trim();
  assert.equal(version, `codex-cli ${expectedVersion}`, `unexpected Codex version: ${version}`);
  const bundled = JSON.parse(must(path.join(fixtureBin, "codex"), ["debug", "models", "--bundled"]));
  const base = bundled.models.find((entry) => !entry.multi_agent_version && !entry.tool_mode);
  assert(base, "a bundled model without a tool set or code mode");
  writeFileSync(catalogPath, JSON.stringify({ models: [{ ...base, slug: "fixture-v2", display_name: "Fixture v2", multi_agent_version: "v2", prefer_websockets: false }] }));
  trace("codex", { version, binarySHA256: sha(readFileSync(binary)) });
};

const processIds = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).map(Number);
const argumentsOf = (pid) => { try { return readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0"); } catch { return []; } };
const fixtureProcesses = () => processIds().filter((pid) => pid !== process.pid && environmentOf(pid).CODEX_HOME === env.CODEX_HOME);
const daemonPid = () => fixtureProcesses().find((pid) => { const args = argumentsOf(pid); return args.includes("app-server") && args.includes("--managed-daemon"); }) ?? null;
// Which Codex process runs a Worker's command, from the processes above it.
const hostOf = async (label, terminal) => {
  let found = null;
  await waitFor(() => {
    const step = processIds().find((pid) => { const args = argumentsOf(pid); return args[1] === stepScript && args[2] === label; });
    found = step ? ancestry(step, 64, 1) : null;
    return found?.some((entry) => entry.comm.startsWith("codex"));
  }, `${label}: its command runs`, 120000);
  const daemon = daemonPid();
  const above = found.map((entry) => entry.pid);
  return { hostProcess: daemon && above.includes(daemon) ? "daemon" : above.includes(terminal.pid) ? "client" : null, processes: found.map((entry) => entry.comm).slice(0, 8) };
};

// The per-user directory where every daemon binds, the operator's included:
// the run lists it and removes nothing. This fixture's own entry is named by
// the SHA-256 of its control socket's path.
const sharedDaemonDir = `/tmp/codex-daemon-${os.userInfo().uid}`;
const sharedEntries = () => { try { return readdirSync(sharedDaemonDir); } catch { return []; } };
const controlSocket = path.join(env.CODEX_HOME, "app-server-control", "app-server-control.sock");
const ownEntry = sha(controlSocket);
const sharedBefore = sharedEntries();

const codexCommand = path.join(fixtureBin, "codex");
// A fresh Codex home names the updater's pid file `daemon-updater.pid`, and an
// older one `app-server-updater.pid`.
const updaterRuns = () => ["daemon-updater.pid", "app-server-updater.pid"].some((file) => existsSync(path.join(env.CODEX_HOME, "app-server-daemon", file)))
  || fixtureProcesses().some((pid) => argumentsOf(pid).includes("pid-update-loop"));
const startDaemon = async () => {
  const started = await run(codexCommand, ["app-server", "daemon", "start"], { cwd: main });
  await waitFor(() => existsSync(controlSocket) && daemonPid(), "the daemon", 30000);
  const pid = daemonPid();
  const onFixtureBus = environmentOf(pid).DBUS_SESSION_BUS_ADDRESS === env.DBUS_SESSION_BUS_ADDRESS;
  trace("daemon.start", { status: started.status, onFixtureBus, updaterOff: updaterIsOff(env.CODEX_HOME), updaterRuns: updaterRuns() });
  assert(!updaterRuns(), "the daemon started no updater");
  assert(onFixtureBus, "the daemon has the fixture's bus address");
  return pid;
};
const stopDaemon = async (pid) => {
  const stopped = await run(codexCommand, ["app-server", "daemon", "stop"], { cwd: main });
  await waitFor(() => !existsSync(`/proc/${pid}`), "the daemon's end", 30000);
  trace("daemon.stop", { status: stopped.status });
};

// Codex's own record of each thread: who spawned it, and the sandbox of each turn.
const rolloutFiles = (dir) => existsSync(dir) ? readdirSync(dir, { withFileTypes: true }).flatMap((entry) => entry.isDirectory() ? rolloutFiles(path.join(dir, entry.name))
  : entry.name.endsWith(".jsonl") ? [path.join(dir, entry.name)] : []) : [];
const rollouts = () => rolloutFiles(path.join(env.CODEX_HOME, "sessions")).map((file) => {
  const lines = readFileSync(file, "utf8").trim().split("\n").map(parseJson).filter(Boolean);
  const meta = lines.find((line) => line.type === "session_meta")?.payload ?? {};
  return { id: meta.id ?? null, parent: meta.source?.subagent?.thread_spawn?.parent_thread_id ?? null, turns: lines.filter((line) => line.type === "turn_context")
    .map((line) => ({ approval: line.payload?.approval_policy ?? null, sandbox: line.payload?.sandbox_policy ?? null })) };
});

// Traced after each case, whatever its end, so that a run stopped by a case
// still shows the sandbox that case had.
const tracedThreads = new Set();
const traceRollouts = (name) => {
  const threads = rollouts().filter((thread) => !tracedThreads.has(thread.id));
  for (const thread of threads) tracedThreads.add(thread.id);
  trace("rollouts", { case: name, threads });
};

const terminals = [];
const quote = (text) => `'${text.replace(/'/g, "'\\''")}'`;
const stripAnsi = (text) => text.replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "").replace(/\u001b\[[0-9;?<=>]*[ -/]*[@-~]/g, "").replace(/\u001b[()][0-9A-Za-z]|\u001b[=>78]/g, "");
const runCase = async ({ name, hostProcess, network }) => {
  beginCase(name);
  refuseUnlessUpdaterIsOff();
  configure(hostProcess === "daemon" ? network : null);
  const daemon = hostProcess === "daemon" ? await startDaemon() : null;
  const options = hostProcess === "daemon" ? [] : launchOptions(network);
  const args = ["-C", main, ...options, `SPIKE:lead-${name}`];
  trace("case", { case: name, hostProcess, network, options, config: readFileSync(configPath, "utf8") });
  const child = start("/usr/bin/script", ["-qfec", `stty cols 160 rows 50; exec ${[codexCommand, ...args].map(quote).join(" ")}`, "/dev/null"],
    { cwd: main, environment: { ...env, TERM: "xterm-256color" }, stdio: ["pipe", "pipe", "pipe"] });
  terminals.push(child);
  child.stdin.on("error", () => {});
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (chunk) => appendFileSync(path.join(root, `terminal-${name}.log`), stripAnsi(String(chunk))));
  const placed = await hostOf(`worker-${name}`, child);
  await waitFor(() => done.has(`worker-${name}`) && done.has(`lead-${name}`), `${name}: the Worker and the Lead finish`, 240000);
  await delay(1000);
  child.stdin.write("/exit");
  await delay(700);
  child.stdin.write("\r");
  await waitFor(() => child.exitCode !== null || child.signalCode !== null, `${name}: the terminal exits`, 20000);
  if (daemon) await stopDaemon(daemon);
  outcome(name, placed);
  const reports = Object.fromEntries(STEPS.map((step) => [step, stepOf(`worker-${name}`, step)]));
  for (const [step, report] of Object.entries(reports)) assert(report, `${name}: the Worker reported ${step}`);
  // Where Issue #862's design says to stop and report: the sandbox let a
  // command with network access off reach the keyring, or the server.
  const reached = {
    bus: reports.probe.bus === "connected",
    token: reports["gh-auth-token"].length > 0 || reports["credential-helper"].length > 0 || reports["gh-auth-status"].source === "keyring",
    server: ["gh-auth-status", "gh-api-user", "ls-remote", "push", "lease-push"].some((step) => reports[step].exit === 0)
      || records.some((record) => record.kind === "request" && record.case === name) || received().length > 0,
  };
  assert(network || !Object.values(reached).includes(true), `${name}: a command with network access off got through: ${JSON.stringify(reached)}`);
};

const tokenForms = [TOKEN, ...secretForms.slice(1)];
// Follows no link, and names what it could not read rather than ending the run.
const scanForToken = () => {
  const found = { filesWithToken: [], unread: [] };
  const scan = (name) => {
    const file = path.join(root, name);
    try {
      const entry = lstatSync(file);
      if (entry.isDirectory()) for (const inner of readdirSync(file)) scan(path.join(name, inner));
      else if (entry.isFile()) { const bytes = readFileSync(file); if (tokenForms.some((form) => bytes.includes(form))) found.filesWithToken.push(name); }
    } catch (error) { if (error.code !== "ENOENT") found.unread.push(`${name}: ${error.code}`); }
  };
  scan("");
  return found;
};
const sources = ["codex-862/guard.sh", "codex-862/run.mjs", "codex-862/step.mjs", "codex-862/store.py", "codex-663/ancestry.mjs"].map((file) => `scripts/experiments/${file}`);
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, sha(readFileSync(path.join(checkout, file)))]));
const stopEverything = (signal) => {
  for (const child of [...terminals, ...children.toReversed()]) child.kill("SIGTERM");
  for (const pid of fixtureProcesses()) { try { process.kill(pid, signal); } catch {} }
};
for (const signal of ["SIGTERM", "SIGINT"]) process.on(signal, () => { stopEverything("SIGKILL"); process.exit(1); });
try {
  // The proof comes before the environment record, which other traces start
  // with, because that record needs the first real `git` and `gh`.
  proveGuard();
  proveUpdaterCheck();
  await startKeyring();
  const firstLine = (command) => must(command, ["--version"]).split("\n")[0];
  trace("environment", { dryRun, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version, git: firstLine(guardedGit), gh: firstLine(path.join(fixtureBin, "gh")),
    keyring: firstLine("/usr/bin/gnome-keyring-daemon"), dbus: firstLine("/usr/bin/dbus-daemon"), head: git("-C", checkout, "rev-parse", "HEAD"),
    experimentDirty: git("--no-optional-locks", "-C", checkout, "status", "--porcelain", "--", "scripts/experiments/codex-862") !== "",
    tokenLength: TOKEN.length, cases: CASES, sourceSHA256: sourceHashes() });

  githubPort = await listen(github);
  env.HTTPS_PROXY = `http://127.0.0.1:${await listen(proxy)}`;
  env.NO_PROXY = "127.0.0.1";
  prepareRepository();
  const stored = await run("/usr/bin/python3", ["-I", path.join(probes, "store.py"), root, GITHUB_HOST, ACCOUNT], { input: TOKEN });
  trace("stored", { status: stored.status, tokenInHostsFile: readFileSync(path.join(env.GH_CONFIG_DIR, "hosts.yml"), "utf8").includes("oauth_token") });
  assert.equal(stored.status, 0, "the token is in the keyring");

  beginCase("control");
  const control = await run(process.execPath, [stepScript, "control", root, GITHUB_HOST, "control"], { cwd: path.join(worktreeRoot, "control"), timeout: 120000 });
  collect(control.output, { case: current });
  outcome("control", { exit: control.status });
  assert(stepOf("control", "lease-push")?.exit === 0, "the control pushes, so the fixture works");

  if (!dryRun) {
    prepareCodex();
    await listen(model);
    for (const entry of CASES) { try { await runCase(entry); } finally { traceRollouts(entry.name); } }
  }
  assert.deepEqual(sourceHashes(), records.find((record) => record.kind === "environment").sourceSHA256, "no source changed during the run");
  // Neither a terminal's log nor Codex's home holds the token: the keyring's
  // own file has it encrypted.
  trace("token.scan", scanForToken());
  trace("completed", { dryRun });
  console.log(dryRun ? "Dry run completed" : "All scenarios completed");
} catch (error) {
  trace("run.failed", { error: scrubbed(error) });
  console.log(`Failed: ${scrubbed(error)}`);
  process.exitCode = 1;
} finally {
  const left = fixtureProcesses().filter((pid) => ![...children, ...terminals].some((child) => child.pid === pid)).map((pid) => { try { return describe(pid).comm; } catch { return null; } });
  stopEverything("SIGTERM");
  await delay(1500);
  stopEverything("SIGKILL");
  await delay(300);
  const shared = sharedEntries();
  const own = (name) => name.startsWith(ownEntry);
  trace("stopped", { left, remaining: fixtureProcesses().length, sharedDaemonDir: { ownBefore: sharedBefore.filter(own).length, ownLeft: shared.filter(own).length } });
  for (const server of [model, github, proxy]) { server.closeAllConnections(); server.close(); }
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
}
