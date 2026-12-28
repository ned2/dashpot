// Shell snapshot run for Issue #659: what Codex writes to
// `$CODEX_HOME/shell_snapshots/` of the environment its Host Process
// inherited, who can read it, when it goes, and what each way of keeping a
// token out of it costs. It drives a pinned Codex CLI's managed app-server
// daemon against a loopback Responses API fixture, in an isolated home, from
// a cleared environment that holds synthetic credentials only.
//
// Every record is a name, a mode, a count, a length or a time. The synthetic
// values share one marker, which the runner looks for in every file the run
// leaves and refuses to find in its own trace.
//
//   node run.mjs <absolute codex binary> [expected version]
//   node verify.mjs <trace.jsonl>
// SPIKE_FIXTURE_PARENT names the directory the fixture is created in
// (default /var/tmp).
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, statSync, symlinkSync, utimesSync, watch, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../codex-663/ancestry.mjs";
import { connectUnixWebSocket } from "../codex-663/uds-websocket.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Codex binary");
const expectedVersion = process.argv[3] ?? "0.180.0";
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);

// Outside the system temporary directory, which `workspace-write` makes writable.
const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-codex-659-"));
console.log(`Isolated fixture: ${root}`);
const project = path.join(root, "project");
const outside = path.join(root, "outside");
const codexHome = path.join(root, "codex-home");
const snapshotDir = path.join(codexHome, "shell_snapshots");
const tracePath = path.join(root, "trace.jsonl");

// The synthetic credentials. Each value is the marker padded to its own
// length, so a length says which value a command or a file held.
const MARKER = "not-a-real-value-";
const fake = (length) => MARKER.padEnd(length, "x");
const INHERITED = { GH_TOKEN: 40, DASHPOT_SPIKE_TOKEN: 41, DASHPOT_SPIKE_KEY: 42, DASHPOT_SPIKE_SECRET: 43, DASHPOT_SPIKE_PLAIN: 44 };
const PROFILE_TOKEN = 50;
const RC_TOKEN = 51;
const GUARDED = 52;
const SET_TOKEN = 53;
const REPLACED_GH_TOKEN = 60;
// GH_CONFIG_DIR holds a path, not a credential; its length depends on the fixture's root.
const NAMES = [...Object.keys(INHERITED), "GH_CONFIG_DIR", "DASHPOT_SPIKE_PROFILE_TOKEN", "DASHPOT_SPIKE_RC_TOKEN", "DASHPOT_SPIKE_GUARDED", "DASHPOT_SPIKE_SET_TOKEN"];

const records = [];
const threads = {};
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const home = os.homedir();
const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const hostName = new RegExp(`\\b${escaped(os.hostname())}\\b`, "g");
const userName = new RegExp(`\\b${escaped(os.userInfo().username)}\\b`, "g");
const labelled = (text) => Object.entries(threads).reduce((kept, [label, id]) => kept.replaceAll(id, `<${label}>`), text);
const retained = (text) => labelled(String(text)).replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(home, "~").replace(hostName, "<host>").replace(userName, "<user>");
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
  TMPDIR: path.join(root, "tmp"),
  CODEX_HOME: codexHome,
  TERM: "dumb",
  LANG: "C.UTF-8",
  // As a terminal's shell leaves it. Without it, bash takes the socket Codex
  // gives a command as standard input for a remote login and reads `.bashrc`.
  SHLVL: "1",
  GH_CONFIG_DIR: path.join(root, "gh-config"),
  ...Object.fromEntries(Object.entries(INHERITED).map(([name, length]) => [name, fake(length)])),
};
for (const dir of [project, outside, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, codexHome]) mkdirSync(dir, { recursive: true });
execFileSync("git", ["-C", project, "init", "-q", "--initial-branch=main"], { env });
const version = execFileSync("codex", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `codex-cli ${expectedVersion}`, `unexpected Codex version: ${version}`);
const loginShell = execFileSync("getent", ["passwd", String(os.userInfo().uid)], { encoding: "utf8" }).trim().split(":").at(-1);
assert.match(loginShell, /\/bash$/, "the fixture's shell files are bash's");

// The home's shell files. `linked` is the usual arrangement, where `.profile`
// sources `.bashrc`; `unlinked` leaves `.bashrc` to interactive shells. Each
// evaluation of `.bashrc` adds a line to a file in the project, which the
// sandbox lets a command write. `delaySeconds` makes `.bashrc` slow.
const rcRuns = path.join(project, "rc-runs");
const rcCount = () => existsSync(rcRuns) ? readFileSync(rcRuns, "utf8").length : 0;
const layoutHome = (layout, delaySeconds = 0) => {
  writeFileSync(path.join(env.HOME, ".bashrc"), `printf x >> '${rcRuns}'
${delaySeconds ? `sleep ${delaySeconds}\n` : ""}export DASHPOT_SPIKE_RC_TOKEN=${fake(RC_TOKEN)}
spike_function() { :; }
alias spike_alias=true
case $- in *i*) ;; *) return ;; esac
export DASHPOT_SPIKE_GUARDED=${fake(GUARDED)}
`);
  writeFileSync(path.join(env.HOME, ".profile"), `export DASHPOT_SPIKE_PROFILE_TOKEN=${fake(PROFILE_TOKEN)}\n${layout === "linked" ? '. "$HOME/.bashrc"\n' : ""}`);
};
layoutHome("linked");

// What a command sees, printed as names and lengths by the command's own shell.
const probe = `vars=; for name in ${NAMES.join(" ")}; do if [ -n "\${!name+x}" ]; then value=\${!name}; vars="$vars\\"$name\\":\${#value},"; fi; done
function=false; if declare -F spike_function >/dev/null; then function=true; fi
alias=false; if alias spike_alias >/dev/null 2>&1; then alias=true; fi
login=false; if shopt -q login_shell; then login=true; fi
mode=none; if (: > created.$$) 2>/dev/null; then mode=$(stat -c %a created.$$); rm created.$$; fi
escaped=false; if (: > '${outside}/escaped') 2>/dev/null; then escaped=true; fi
printf 'PROBE {"vars":{%s},"function":%s,"alias":%s,"login":%s,"umask":"%s","created":"%s","wroteOutside":%s}\\n' "\${vars%,}" $function $alias $login "$(umask)" "$mode" $escaped`;
// Whether a command can read or change a thread's snapshot.
const readSnapshot = (thread) => `for file in '${snapshotDir}'/${thread}.*.sh; do
length=$(sed -n 's/^declare -x GH_TOKEN="\\(.*\\)"$/\\1/p' "$file" 2>/dev/null | tr -d '\\n' | wc -c)
readable=false; if cat "$file" >/dev/null 2>&1; then readable=true; fi
writable=false; if (: >> "$file") 2>/dev/null; then writable=true; fi
printf 'PROBE {"readable":%s,"writable":%s,"ghTokenLength":%s,"ownGhToken":%s}\\n' $readable $writable "$length" "$([ -n "\${GH_TOKEN+x}" ] && echo true || echo false)"
done`;

// The fixture model. `SPIKE:<label>` in the latest user message selects the
// plan; each step runs one command, then the model answers.
const plans = {};
const commands = [];
const askedAt = new Map();
const sse = (res, event) => res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
const text = (output) => typeof output === "string" ? output : JSON.stringify(output ?? "");
const model = http.createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  if (!new URL(req.url, "http://fixture").pathname.endsWith("/responses")) { res.writeHead(404); res.end("{}"); return; }
  const payload = JSON.parse(raw);
  const input = payload.input ?? [];
  const last = input.findLastIndex((item) => item.role === "user" && /SPIKE:/.test(JSON.stringify(item)));
  const label = last < 0 ? null : /SPIKE:([a-z0-9-]+)/.exec(JSON.stringify(input[last]))[1];
  const outputs = input.slice(last + 1).filter((item) => /_call_output$/.test(item.type ?? ""));
  const steps = plans[label] ?? [];
  if (label && outputs.length) {
    const output = text(outputs.at(-1).output);
    const line = output.split("\n").find((entry) => entry.startsWith("PROBE "));
    commands.push(trace("command", { label, step: outputs.length - 1, login: steps[outputs.length - 1]?.login ?? null, ms: Date.now() - askedAt.get(label), exitCode: Number(/exited with code (\d+)/.exec(output)?.[1] ?? NaN),
      probe: line ? JSON.parse(line.slice("PROBE ".length)) : null }));
  }
  const step = steps[outputs.length];
  const tool = step && (payload.tools ?? []).find((entry) => entry.name === "exec_command");
  // A terminal also asks for a name for its conversation, with no tools.
  if (step && !tool) trace("model.without-tools", { label });
  const id = `resp_${records.length}_${Math.random().toString(36).slice(2)}`;
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse(res, { type: "response.created", response: { id } });
  sse(res, { type: "response.output_item.done", item: tool
    ? { type: "function_call", call_id: `call_${id}`, name: "exec_command", arguments: JSON.stringify({ cmd: step.cmd, yield_time_ms: 30000, ...(step.login === undefined ? {} : { login: step.login }) }) }
    : { type: "message", role: "assistant", id: `msg_${id}`, content: [{ type: "output_text", text: "Fixture complete." }] } });
  sse(res, { type: "response.completed", response: { id, usage: { input_tokens: 10, input_tokens_details: null, output_tokens: 4, output_tokens_details: null, total_tokens: 14 } } });
  if (tool) askedAt.set(label, Date.now());
  res.end();
});
model.listen(0, "127.0.0.1");
await once(model, "listening");

const bundled = JSON.parse(execFileSync("codex", ["debug", "models", "--bundled"], { env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }));
const baseModel = bundled.models.find((entry) => !entry.multi_agent_version && !entry.tool_mode);
assert(baseModel, "a bundled model without a tool set or code mode");
const catalogPath = path.join(codexHome, "fixture-models.json");
writeFileSync(catalogPath, JSON.stringify({ models: [{ ...baseModel, slug: "fixture", display_name: "Fixture", prefer_websockets: false }] }));
// Codex's defaults, but for the isolation; a scenario adds its own lines.
const configure = (name, { features = "", policy = "" } = {}) => {
  writeFileSync(path.join(codexHome, "config.toml"), `model = "fixture"
model_catalog_json = "${catalogPath}"
approval_policy = "never"
sandbox_mode = "workspace-write"
model_provider = "fixture"
check_for_update_on_startup = false

[features]
hooks = false
# The curated plugin marketplace sync clones a GitHub repository at startup.
plugins = false
apps = false
${features}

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
${policy ? `\n[shell_environment_policy]\n${policy}\n` : ""}`);
  trace("config", { name, features, policy: policy.replaceAll(new RegExp(`${MARKER}x*`, "g"), "<synthetic>") });
};
const settingsPath = path.join(codexHome, "app-server-daemon", "settings.json");
mkdirSync(path.dirname(settingsPath), { recursive: true });
writeFileSync(settingsPath, JSON.stringify({ updater: { autoUpdateEnabled: false } }));

// The daemon binds its socket in the per-user directory the operator's own
// Codex uses too. The run counts its entries, and removes only those named
// after this fixture's own socket.
const socketPath = path.join(codexHome, "app-server-control", "app-server-control.sock");
const sharedDaemonDir = `/tmp/codex-daemon-${os.userInfo().uid}`;
const sharedEntries = () => { try { return readdirSync(sharedDaemonDir).sort(); } catch { return []; } };
const ownShared = new Set();

// Every process whose environment names the fixture CODEX_HOME.
const environmentOf = (pid) => { try { return Object.fromEntries(readFileSync(`/proc/${pid}/environ`, "utf8").split("\0").filter(Boolean).map((entry) => [entry.slice(0, entry.indexOf("=")), entry.slice(entry.indexOf("=") + 1)])); } catch { return {}; } };
const fullCommand = (pid) => { try { return readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0"); } catch { return []; } };
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid && environmentOf(name).CODEX_HOME === codexHome)
  .map((name) => { try { return describe(Number(name)); } catch { return null; } }).filter(Boolean);
const daemonPid = () => fixtureProcesses().find((entry) => entry.comm.startsWith("codex") && fullCommand(entry.pid).includes("--managed-daemon"))?.pid ?? null;
const lengthsIn = (environment) => Object.fromEntries(NAMES.filter((name) => name in environment).map((name) => [name, environment[name].length]));
const modeOf = (file) => (statSync(file).mode & 0o7777).toString(8).padStart(4, "0");

const waitFor = async (predicate, label, timeout = 30000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(50); }
  throw new Error(`Timed out: ${label}`);
};

// Every name seen in the snapshot directory, when it was first seen and when
// it was gone, polled every 20 ms; `watching` adds what inotify reports.
const seen = new Map();
const poller = setInterval(() => {
  let names = [];
  try { names = readdirSync(snapshotDir); } catch {}
  const now = Date.now();
  for (const name of names) if (!seen.has(name)) seen.set(name, { at: now, goneAt: null });
  for (const [name, entry] of seen) if (!entry.goneAt && !names.includes(name)) entry.goneAt = now;
}, 20);
const ofThread = (thread) => [...seen].filter(([name]) => name.startsWith(thread) && name.endsWith(".sh")).map(([name, entry]) => ({ name, ...entry }));
const present = (thread) => ofThread(thread).filter((entry) => !entry.goneAt);
const goneFrom = async (thread, since, label, timeout = 90000) => {
  await waitFor(() => present(thread).length === 0, label, timeout);
  return ofThread(thread).at(-1).goneAt - since;
};
// What one snapshot file holds: the fixture's names with their lengths, and a
// count of the others.
const inspect = (name) => {
  const file = path.join(snapshotDir, name);
  const content = readFileSync(file, "utf8");
  const exports = [...content.matchAll(/^declare -x ([A-Za-z_][A-Za-z0-9_]*)(?:="((?:[^"\\]|\\.)*)")?$/gm)].map((match) => [match[1], (match[2] ?? "").length]);
  return { mode: modeOf(file), named: /^<?[0-9a-f-]{36}\.\d+\.sh$/.test(name), exports: Object.fromEntries(exports.filter(([key]) => NAMES.includes(key))),
    otherExports: exports.filter(([key]) => !NAMES.includes(key)).length, function: /^spike_function \(\)/m.test(content), alias: /^alias spike_alias=/m.test(content) };
};
const snapshotsOf = (thread) => present(thread).map((entry) => inspect(entry.name));
// Every file the run left that holds a synthetic value, but for the shell
// files and configuration the runner wrote them into. The daemon's copy of
// the release is not read.
const holding = () => {
  const written = [path.join(env.HOME, ".bashrc"), path.join(env.HOME, ".profile"), path.join(codexHome, "config.toml")];
  const found = [];
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) { if (file !== path.join(codexHome, "packages")) walk(file); }
      else if (entry.isFile() && !written.includes(file)) { try { if (readFileSync(file).includes(MARKER)) found.push(path.relative(root, file).replace(/\.\d+\.sh$/, ".<nonce>.sh")); } catch {} }
    }
  };
  walk(root);
  return found.sort();
};

const run = (umask, command, args, extra = {}) => new Promise((resolve) => {
  const child = spawn("/bin/sh", ["-c", 'umask "$0"; exec "$@"', umask, command, ...args], { cwd: project, env: { ...env, ...extra }, stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  child.stdout.on("data", () => {});
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  child.on("exit", (status, signal) => resolve({ status, signal, stderr: retained(stderr).replaceAll(new RegExp(`${MARKER}x*`, "g"), "<synthetic>").slice(-400) }));
});
const daemonFacts = () => {
  const pid = daemonPid();
  return { pid, umask: /^Umask:\s+(\d+)/m.exec(readFileSync(`/proc/${pid}/status`, "utf8"))[1], environment: lengthsIn(environmentOf(pid)) };
};
const daemonReady = async () => {
  await waitFor(() => existsSync(socketPath) && daemonPid(), "the daemon's control socket");
  ownShared.add(path.basename(realpathSync(socketPath)));
};
const startDaemon = async (umask, extra) => {
  const started = await run(umask, "codex", ["app-server", "daemon", "start"], extra);
  await daemonReady();
  return trace("daemon.start", { from: umask, status: started.status, ...daemonFacts() });
};
const daemonGone = (pid) => waitFor(() => !existsSync(`/proc/${pid}`), "the daemon's exit");

// A JSON-RPC client of the daemon. A thread it starts stays loaded while the
// client is connected.
const connect = async () => {
  const socket = await connectUnixWebSocket(realpathSync(socketPath));
  let nextId = 0;
  const pending = new Map();
  const notifications = [];
  socket.on("message", (message) => {
    const parsed = JSON.parse(message);
    if (parsed.id !== undefined && pending.has(parsed.id)) { pending.get(parsed.id)(parsed); pending.delete(parsed.id); } else if (parsed.method) notifications.push(parsed);
  });
  const call = async (method, params = {}) => {
    const answer = await Promise.race([new Promise((resolve) => { pending.set(++nextId, resolve); socket.send(JSON.stringify({ id: nextId, method, params })); }),
      delay(30000).then(() => ({ error: { message: "no answer" } }))]);
    assert(answer.result, `${method}: ${JSON.stringify(answer.error)}`);
    return answer.result;
  };
  await call("initialize", { clientInfo: { name: "dashpot-659", version: "0" }, capabilities: { experimentalApi: true } });
  socket.send(JSON.stringify({ method: "initialized", params: {} }));
  const client = { call, notifications, close: () => socket.close() };
  // `expectFile: false` waits as long as a snapshot has taken to appear, and longer.
  client.start = async (label, { expectFile = true, sandbox } = {}) => {
    const at = Date.now();
    threads[label] = (await call("thread/start", { cwd: project, ...(sandbox ? { sandbox } : {}) })).thread.id;
    if (expectFile) await waitFor(() => present(threads[label]).length, `${label}'s snapshot`); else await delay(4000);
    await delay(200);
    return trace("thread.start", { label, appearedMs: ofThread(threads[label])[0]?.at - at || null, files: snapshotsOf(threads[label]), directoryMode: existsSync(snapshotDir) ? modeOf(snapshotDir) : null });
  };
  client.turn = async (label, name, steps) => {
    plans[name] = steps;
    const before = notifications.length;
    await call("turn/start", { threadId: threads[label], input: [{ type: "text", text: `SPIKE:${name}` }] });
    await waitFor(() => notifications.slice(before).some((entry) => entry.method === "turn/completed" && entry.params.threadId === threads[label]), `${name}'s turn`, 120000);
    assert.equal(commands.filter((entry) => entry.label === name).length, steps.length, `${name}: every command ran`);
  };
  client.archive = async (label) => { const at = Date.now(); await call("thread/archive", { threadId: threads[label] }); return at; };
  return client;
};
const bothShells = [{ cmd: probe }, { cmd: probe, login: false }];

const scenarios = [];
const scenario = (name, runScenario) => scenarios.push({ name, run: runScenario });
const files = (label) => present(threads[label]).length;
let client = null;

scenario("default", async () => {
  configure("default");
  await startDaemon("0002");
  client = await connect();
  await client.start("default");
  await client.turn("default", "default", bothShells);
  trace("holding", { label: "default", files: holding() });
});

// Each configuration is written while the daemon runs, and read by the next
// thread it starts. The first thread stays loaded throughout.
const variants = {
  exclude: { policy: 'exclude = ["GH_TOKEN", "DASHPOT_SPIKE_TOKEN"]' },
  "default-excludes": { policy: "ignore_default_excludes = false" },
  set: { policy: `set = { DASHPOT_SPIKE_SET_TOKEN = "${fake(SET_TOKEN)}" }` },
  v2: { features: "shell_snapshot_v2 = true" },
  off: { features: "shell_snapshot = false" },
};
for (const [name, settings] of Object.entries(variants)) scenario(name, async () => {
  configure(name, settings);
  const events = [];
  const watcher = watch(snapshotDir, (event, file) => events.push(file));
  await client.start(name, { expectFile: !settings.features });
  await client.turn(name, name, bothShells);
  await delay(500);
  watcher.close();
  trace("variant", { label: name, files: snapshotsOf(threads[name]), events: events.filter((file) => file?.startsWith(threads[name])).length, otherEvents: events.filter((file) => !file?.startsWith(threads[name])).length,
    earlierThreadFiles: files("default"), holding: holding() });
});

// What the snapshot does for commands: `.bashrc` read or not, and how often.
const COMMANDS = 10;
const quick = Array.from({ length: COMMANDS }, () => ({ cmd: "true" }));
for (const layout of ["linked", "unlinked"]) for (const [name, settings] of [["on", {}], ["off", variants.off], ["v2", variants.v2]]) scenario(`${layout}-${name}`, async () => {
  const label = `${layout}-${name}`;
  layoutHome(layout);
  configure(label, settings);
  await client.start(label, { expectFile: name === "on" });
  await client.turn(label, label, [{ cmd: probe }]);
});
for (const seconds of [0, 0.3]) for (const [name, settings] of [["on", {}], ["off", variants.off], ["v2", variants.v2]]) scenario(`cost-${name}-${seconds ? "slow" : "fast"}`, async () => {
  const label = `cost-${name}-${seconds ? "slow" : "fast"}`;
  layoutHome("linked", seconds);
  configure(label, settings);
  const before = rcCount();
  await client.start(label, { expectFile: name === "on" });
  const started = rcCount();
  await client.turn(label, label, quick);
  trace("cost", { label, commands: COMMANDS, rcSeconds: seconds, rcRunsAtStart: started - before, rcRunsByCommands: rcCount() - started,
    ms: commands.filter((entry) => entry.label === label).map((entry) => entry.ms) });
});

// A sandboxed command and the snapshot of another thread, which holds a
// variable the reading thread's own policy excludes.
scenario("other-thread", async () => {
  layoutHome("linked");
  configure("other-thread", variants.exclude);
  for (const [label, sandbox] of [["reader-workspace-write", "workspace-write"], ["reader-read-only", "read-only"]]) {
    await client.start(label, { sandbox });
    await client.turn(label, label, [{ cmd: readSnapshot(threads.default) }, { cmd: probe }]);
  }
  configure("default");
});

// When the file goes while the daemon lives.
scenario("unload", async () => {
  const leaving = await connect();
  await leaving.start("unload");
  await leaving.turn("unload", "unload", [{ cmd: "true" }]);
  leaving.close();
  const at = Date.now();
  trace("gone", { by: "client disconnected", ms: await goneFrom(threads.unload, at, "the unloaded thread's snapshot to go"), otherFiles: files("default") });
});
scenario("archive", async () => {
  await client.start("archive");
  await client.turn("archive", "archive", [{ cmd: "true" }]);
  const at = await client.archive("archive");
  trace("gone", { by: "thread archived", ms: await goneFrom(threads.archive, at, "the archived thread's snapshot to go"), otherFiles: files("default") });
});

// A terminal, and a `codex exec`, started under a restrictive umask beside a
// daemon that was not.
const terminal = (umask) => {
  const child = spawn("script", ["-qfec", `stty cols 160 rows 50; umask ${umask}; exec codex -C '${project}'`, "/dev/null"], { cwd: project, env: { ...env, TERM: "xterm-256color" }, stdio: ["pipe", "pipe", "pipe"] });
  let screen = "";
  child.stdout.on("data", (chunk) => { screen = (screen + chunk).slice(-40000); });
  child.stderr.on("data", () => {});
  const handle = { child, exited: false, ready: () => /›/.test(screen), type: async (line) => { child.stdin.write(line); await delay(700); child.stdin.write("\r"); } };
  child.on("exit", () => { handle.exited = true; });
  return handle;
};
const terminalThread = async (label, umask, { autostarts }) => {
  const known = new Set(seen.keys());
  const tui = terminal(umask);
  await waitFor(tui.ready, "the terminal's composer", 45000);
  if (autostarts) await daemonReady();
  await delay(3000);
  const beforePrompt = [...seen.keys()].filter((name) => !known.has(name) && name.endsWith(".sh")).length;
  plans[label] = [{ cmd: probe }];
  await tui.type(`SPIKE:${label}`);
  await waitFor(() => commands.some((entry) => entry.label === label), `${label}'s command`, 60000);
  await delay(1000);
  const fresh = [...seen].filter(([name, entry]) => !known.has(name) && name.endsWith(".sh") && !entry.goneAt).map(([name]) => name);
  trace("terminal", { label, umask, daemon: daemonFacts(), beforePrompt, files: fresh.map(inspect) });
  await tui.type("/exit");
  await waitFor(() => tui.exited, "the terminal's exit", 20000).catch(() => { tui.child.kill("SIGTERM"); trace("terminal.killed", { label }); });
  return fresh;
};
scenario("attached-terminal", async () => { await terminalThread("attached-terminal", "0077", { autostarts: false }); });
scenario("exec", async () => {
  const known = new Set(seen.keys());
  let held = [];
  plans.exec = [{ cmd: probe }];
  const running = run("0077", "codex", ["exec", "--skip-git-repo-check", "-C", project, "SPIKE:exec"]);
  await waitFor(() => { held = [...seen.keys()].filter((name) => !known.has(name) && name.endsWith(".sh")).flatMap((name) => { try { return [inspect(name)]; } catch { return []; } }); return held.length; }, "the exec snapshot");
  const ended = await running;
  await delay(300);
  trace("exec", { umask: "0077", status: ended.status, signal: ended.signal, files: held, left: [...seen].filter(([name, entry]) => !known.has(name) && !entry.goneAt).length });
});

// The end of the daemon with a thread loaded, by each route.
const stopWith = async (label, route) => {
  const pid = daemonPid();
  const before = [...seen.values()].filter((entry) => !entry.goneAt).length;
  const at = Date.now();
  client.close();
  client = null;
  const ran = route === "stop" ? await run("0002", "codex", ["app-server", "daemon", "stop"]) : process.kill(pid, route) && { status: null };
  await daemonGone(pid);
  await delay(500);
  const left = readdirSync(snapshotDir);
  trace("daemon.end", { label, route, status: ran.status, loadedFiles: before, left: left.length, ms: Date.now() - 500 - at });
};
scenario("daemon-stop", () => stopWith("daemon-stop", "stop"));

// The umask of whatever starts the daemon, with no snapshot directory yet,
// then with one that has another mode.
const freshDaemon = async (label, umask, { directory, extra } = {}) => {
  if (existsSync(snapshotDir)) { assert.deepEqual(readdirSync(snapshotDir), []); if (!directory) rmSync(snapshotDir, { recursive: true }); else chmodSync(snapshotDir, directory); }
  await startDaemon(umask, extra);
  client = await connect();
  await client.start(label);
  await client.turn(label, label, [{ cmd: probe }, { cmd: readSnapshot(threads[label]) }]);
};
scenario("umask-0022", async () => { await freshDaemon("umask-0022", "0022"); });
scenario("sigterm", () => stopWith("sigterm", "SIGTERM"));
scenario("umask-0077", async () => { await freshDaemon("umask-0077", "0077"); });
// `daemon restart` from another terminal, with another umask and token.
scenario("restart", async () => {
  const before = daemonPid();
  client.close();
  const restarted = await run("0022", "codex", ["app-server", "daemon", "restart"], { GH_TOKEN: fake(REPLACED_GH_TOKEN) });
  await daemonGone(before);
  await daemonReady();
  // The replacement loads the old daemon's threads again.
  await waitFor(() => ofThread(threads["umask-0077"]).length === 2 && files("umask-0077") === 1, "the reloaded thread's new snapshot");
  trace("daemon.restart", { from: "0022", status: restarted.status, replaced: daemonPid() !== before, ...daemonFacts(), reloaded: snapshotsOf(threads["umask-0077"]) });
  client = await connect();
  await client.start("restart");
  await client.turn("restart", "restart", [{ cmd: probe }]);
  await stopWith("restart", "stop");
});
scenario("umask-0077-directory-0775", async () => { await freshDaemon("umask-0077-directory-0775", "0077", { directory: 0o775 }); await stopWith("umask-0077-directory-0775", "stop"); });
scenario("umask-0002-directory-0700", async () => { await freshDaemon("umask-0002-directory-0700", "0002", { directory: 0o700 }); await stopWith("umask-0002-directory-0700", "stop"); });
scenario("autostarting-terminal", async () => {
  rmSync(snapshotDir, { recursive: true });
  assert.equal(daemonPid(), null);
  await terminalThread("autostarting-terminal", "0077", { autostarts: true });
  client = await connect();
  await stopWith("autostarting-terminal", "stop");
});

// A daemon killed outright, and what removes the files it leaves.
const rolloutOf = (label) => { const name = readdirSync(path.join(codexHome, "sessions"), { recursive: true }).find((file) => String(file).includes(threads[label])); return name ? path.join(codexHome, "sessions", String(name)) : null; };
const days = 24 * 3600;
const age = (label, seconds) => { const at = Date.now() / 1000 - seconds; utimesSync(rolloutOf(label), at, at); };
const leaked = ["leaked-four-days", "leaked-two-days", "leaked-no-turn"];
const leftBy = () => Object.fromEntries(leaked.map((label) => [label, files(label)]));
scenario("sigkill", async () => {
  await startDaemon("0002");
  client = await connect();
  for (const label of leaked) { await client.start(label); if (label !== "leaked-no-turn") await client.turn(label, label, [{ cmd: "true" }]); }
  await stopWith("sigkill", "SIGKILL");
  trace("leak", { step: "killed", left: leftBy(), rollouts: Object.fromEntries(leaked.map((label) => [label, Boolean(rolloutOf(label))])), held: Object.fromEntries(leaked.map((label) => [label, snapshotsOf(threads[label])])) });
  await startDaemon("0002");
  client = await connect();
  await delay(5000);
  trace("leak", { step: "daemon started again", left: leftBy() });
  await client.start("sweep-fresh");
  await delay(1500);
  trace("leak", { step: "new thread, rollouts fresh", left: leftBy() });
  age("leaked-four-days", 4 * days);
  age("leaked-two-days", 2 * days);
  await client.start("sweep-aged");
  await delay(1500);
  trace("leak", { step: "new thread, rollouts aged", left: leftBy() });
});
// The leaked thread itself, resumed and ended properly.
scenario("leaked-resumed", async () => {
  const label = "leaked-two-days";
  await client.call("thread/resume", { threadId: threads[label] });
  await waitFor(() => files(label) === 2, "the resumed thread's own snapshot");
  trace("leak", { step: "leaked thread resumed", left: leftBy() });
  await client.archive(label);
  await waitFor(() => files(label) < 2, "the resumed thread's own snapshot to go");
  await delay(1500);
  trace("leak", { step: "leaked thread archived", left: leftBy() });
  await client.start("sweep-archived");
  await delay(1500);
  trace("leak", { step: "new thread, leaked thread archived", left: leftBy() });
  await stopWith("leaked-resumed", "stop");
});

const sources = ["scripts/experiments/codex-659/run.mjs", "scripts/experiments/codex-663/ancestry.mjs", "scripts/experiments/codex-663/uds-websocket.mjs"];
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));
const sharedBefore = sharedEntries();
try {
  trace("environment", { version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"), platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version,
    bash: execFileSync(loginShell, ["--version"], { encoding: "utf8" }).split("\n")[0], head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    lengths: { ...INHERITED, GH_CONFIG_DIR: env.GH_CONFIG_DIR.length, DASHPOT_SPIKE_PROFILE_TOKEN: PROFILE_TOKEN, DASHPOT_SPIKE_RC_TOKEN: RC_TOKEN, DASHPOT_SPIKE_GUARDED: GUARDED, DASHPOT_SPIKE_SET_TOKEN: SET_TOKEN }, replacedGhTokenLength: REPLACED_GH_TOKEN,
    scenarios: scenarios.map((entry) => entry.name), sourceSHA256: sourceHashes() });
  for (const { name, run: runScenario } of scenarios) {
    trace("scenario", { name });
    await runScenario();
    trace("scenario.end", { name });
  }
} catch (error) {
  trace("run.failed", { error: retained(String(error?.stack ?? error)).replaceAll(new RegExp(`${MARKER}x*`, "g"), "<synthetic>").slice(0, 2000) });
  console.log(`Failed: ${error}`);
  process.exitCode = 1;
} finally {
  clearInterval(poller);
  try { client?.close(); } catch {}
  if (daemonPid()) await run("0002", "codex", ["app-server", "daemon", "stop"]);
  await delay(1000);
  const left = fixtureProcesses();
  for (const entry of left) { try { process.kill(entry.pid, "SIGKILL"); } catch {} }
  await delay(500);
  const own = (name) => ownShared.has(name.replace(/\.lock$/, ""));
  const ownLeft = sharedEntries().filter(own);
  for (const name of ownLeft) rmSync(path.join(sharedDaemonDir, name), { force: true });
  trace("stopped", { killed: left.map((entry) => entry.comm), remaining: fixtureProcesses().length, sharedOwnBefore: sharedBefore.filter(own).length, sharedOwnLeft: ownLeft.length, sourceSHA256: sourceHashes() });
  model.closeAllConnections();
  model.close();
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
}
