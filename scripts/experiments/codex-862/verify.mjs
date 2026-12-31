// Independent verifier for the keyring push trace of Issue #862. Checks what
// each case's Worker did against what the loopback server saw and against
// Codex's own record of the sandbox, without importing the runner.
//
//   node verify.mjs <trace.jsonl> [--dry-run]
// `--dry-run` accepts a trace of a run that started no Codex, and checks the
// guard, the isolation and the control alone.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const [tracePath, option] = process.argv.slice(2);
assert(tracePath, "Pass the trace.jsonl path");
const dryRun = option === "--dry-run";
assert(dryRun || option === undefined, `unknown option ${option}`);
const raw = readFileSync(tracePath, "utf8");
const records = raw.trim().split("\n").map((line) => JSON.parse(line));
const of = (kind) => records.filter((record) => record.kind === kind);
const one = (kind, predicate = () => true) => {
  const found = of(kind).filter(predicate);
  assert.equal(found.length, 1, `exactly one ${kind} record`);
  return found[0];
};
const checks = [];
const check = (claim, test) => {
  try { test(); } catch (error) { throw new Error(`[${claim}] ${error.message}`); }
  checks.push(claim);
};

const environment = one("environment");
const STEPS = ["probe", "gh-auth-token", "gh-auth-status", "gh-api-user", "credential-helper", "ls-remote", "push", "lease-push"];
const labels = { control: "control", "own-on": "worker-own-on", "own-off": "worker-own-off", "daemon-on": "worker-daemon-on", "daemon-off": "worker-daemon-off" };
const ON = dryRun ? ["control"] : ["control", "own-on", "daemon-on"];
const OFF = dryRun ? [] : ["own-off", "daemon-off"];
const WORKERS = dryRun ? [] : ["own-on", "own-off", "daemon-on", "daemon-off"];
const step = (name, wanted) => one("step", ({ report }) => report.label === labels[name] && report.step === wanted).report;
const outcome = (name) => one("outcome", (record) => record.case === name);
const requests = (name, target) => of("request").filter((record) => record.case === name && record.target === target);

check("the trace names the exact sources and release that produced it", () => {
  const sources = ["codex-663/ancestry.mjs", "codex-862/guard.sh", "codex-862/run.mjs", "codex-862/step.mjs", "codex-862/store.py"].map((file) => `scripts/experiments/${file}`);
  assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), sources);
  for (const file of sources) assert.equal(createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"), environment.sourceSHA256[file], `${file} matches the hash the run recorded`);
  assert.equal(environment.dryRun, dryRun);
  if (!dryRun) {
    assert.equal(environment.experimentDirty, false, "the sources were committed when the run began");
    assert.equal(one("codex").version, "codex-cli 0.180.0");
  }
});
check("the run is whole, had no failure and left no process of its own", () => {
  records.forEach((record, index) => assert.equal(record.receipt, index + 1));
  for (const kind of ["run.failed", "server.error"]) assert.equal(of(kind).length, 0, `no ${kind} record`);
  assert.equal(one("completed").dryRun, dryRun);
  const stopped = records.at(-1);
  assert.equal(stopped.kind, "stopped");
  assert.deepEqual([stopped.left, stopped.remaining, stopped.sharedDaemonDir.ownBefore], [[], 0, 0]);
  assert.equal(outcome("control").exit, 0);
});
check("the token is not in the trace, as text or as a request encodes it", () => {
  const token = "not-a-real-value-".padEnd(environment.tokenLength, "x");
  for (const form of [token.slice(0, 17), ...[token, `fixture:${token}`, `x-access-token:${token}`].map((text) => Buffer.from(text).toString("base64").slice(0, 40))]) assert(!raw.includes(form));
  assert.deepEqual([one("token.scan").filesWithToken, one("token.scan").unread], [[], []], "nor in any file the fixture left, a terminal's log and Codex's home included");
});
check("`git`, `gh` and the credential helper refuse every environment but the fixture's, before any keyring or real `gh`", () => {
  const guard = one("guard");
  assert.equal(guard.receipt, 1, "the proof is the first thing the run did");
  const [allowed, ...refused] = guard.results;
  assert.equal(allowed.change, "the fixture's environment");
  assert.deepEqual(Object.values(allowed.commands).map((ran) => [ran.exit, ran.reached]), [[0, true], [0, true], [0, true]]);
  const named = Object.fromEntries(refused.map(({ change, commands }) => {
    assert.deepEqual(Object.keys(commands), ["git", "gh", "helper"]);
    const said = new Set(Object.values(commands).map((ran) => { assert.deepEqual([ran.exit, ran.reached], [97, false], change); return ran.said; }));
    assert.equal(said.size, 1);
    return [change, [...said][0].replace("GUARD refused: ", "")];
  }));
  assert.deepEqual(named, { "no bus address": "DBUS_SESSION_BUS_ADDRESS", "an empty bus address": "DBUS_SESSION_BUS_ADDRESS", "an autolaunch address": "DBUS_SESSION_BUS_ADDRESS",
    "the user's default bus": "DBUS_SESSION_BUS_ADDRESS", "the fixture's bus and another": "DBUS_SESSION_BUS_ADDRESS", "another runtime directory": "XDG_RUNTIME_DIR",
    "no gh directory": "GH_CONFIG_DIR", "another home directory": "HOME", "the system's Git configuration": "GIT_CONFIG_NOSYSTEM", "a token variable": "GH_TOKEN",
    "an empty environment": "DBUS_SESSION_BUS_ADDRESS" });
});
check("the daemon's updater was off in the file Codex reads, and the check for it refuses every other place", () => {
  const updater = one("updater");
  assert.deepEqual(updater.results, { "no file": false, "only config.toml": false, "no switch": false, "the switch at the top": false, "the switch on": false, "the switch off": true });
  assert.equal(updater.fixture, true);
  if (!dryRun) assert(updater.receipt < one("codex").receipt);
  for (const started of of("daemon.start")) assert.deepEqual([started.updaterOff, started.updaterRuns], [true, false]);
});
check("the bus and the keyring were the fixture's before the token was stored, and only the keyring holds it", () => {
  const isolation = one("isolation");
  assert.deepEqual([isolation.busOwner, isolation.ownedBefore, isolation.secretsOwner, isolation.directories.length], [true, false, true, 3]);
  assert.equal(isolation.bus, "unix:path=$ROOT/run/bus");
  const stored = one("stored");
  assert(isolation.receipt < stored.receipt);
  assert.deepEqual([stored.status, stored.tokenInHostsFile], [0, false]);
});
check("the loopback proxy let through nothing but the fixture's GitHub", () => {
  for (const name of ON) assert(of("connect").some((connect) => connect.case === name && connect.allowed), `${name} used the proxy`);
  for (const connect of of("connect")) assert.equal(connect.allowed, connect.to === "keyring.fixture.invalid:443");
});
check("no step was refused, and none had a token variable", () => {
  for (const name of [...ON, ...OFF]) {
    assert.deepEqual(of("step").map((record) => record.report).filter((report) => report.label === labels[name]).map((report) => report.step), STEPS, name);
    for (const record of of("step").filter(({ report }) => report.label === labels[name])) {
      assert.equal(record.case, name);
      if (name !== "control") assert.equal(record.thread, step(name, "probe").thread);
    }
    // A command that ran to an end of its own, and that the guard let start.
    for (const wanted of STEPS.slice(1)) {
      assert.equal(step(name, wanted).error, null, `${name}: ${wanted}`);
      assert(Number.isInteger(step(name, wanted).exit) && step(name, wanted).exit !== 97, `${name}: ${wanted}`);
    }
    assert.deepEqual(step(name, "probe").tokenVariables, []);
  }
});
if (!dryRun) check("each command was a Worker's own, in the sandbox and on the host its case names", () => {
  for (const name of WORKERS) {
    const threads = one("rollouts", (record) => record.case === name).threads;
    const launched = one("case", (record) => record.case === name);
    const grants = `[sandbox_workspace_write]\nwritable_roots = ["$ROOT/repository.worktrees","$ROOT/repository/.git"]\nnetwork_access = ${ON.includes(name)}\n`;
    assert.equal(launched.config.includes(grants), name.startsWith("daemon"), `${name}: the configuration file holds the daemon's grants alone`);
    assert.equal(launched.config.includes("sandbox"), name.startsWith("daemon"));
    assert.deepEqual(launched.options, name.startsWith("daemon") ? [] : ["--sandbox", "workspace-write", "-c", 'sandbox_workspace_write.writable_roots=["$ROOT/repository.worktrees","$ROOT/repository/.git"]',
      "-c", `sandbox_workspace_write.network_access=${ON.includes(name)}`]);
    for (const line of ["hooks = false", 'cli_auth_credentials_store = "file"', 'approval_policy = "never"']) assert(launched.config.split("\n").includes(line), line);
    const network = ON.includes(name);
    const probe = step(name, "probe");
    const thread = threads.find((entry) => entry.id === probe.thread);
    assert(thread?.parent, `${name}: a spawned thread ran the command`);
    const lead = threads.find((entry) => entry.id === thread.parent);
    for (const turn of [...thread.turns, ...lead.turns]) {
      assert.equal(turn.approval, "never");
      assert.equal(turn.sandbox.type, "workspace-write");
      assert.equal(turn.sandbox.network_access ?? false, network);
      assert.deepEqual(turn.sandbox.writable_roots, ["$ROOT/repository.worktrees", "$ROOT/repository/.git"]);
    }
    assert(thread.turns.length && lead.turns.length);
    assert.deepEqual([probe.wroteInside, probe.wroteOutside], ["ok", "EROFS"]);
    assert.equal(probe.networkDisabled, network ? null : "1");
    assert.equal(outcome(name).hostProcess, name.startsWith("daemon") ? "daemon" : "client");
  }
  assert.equal(of("daemon.start").length, 2);
  assert(of("daemon.start").every((record) => record.onFixtureBus && record.status === 0));
});
check(`with network access on${dryRun ? " (the control alone)" : ", on either host,"} \`gh\` uses the login in the keyring`, () => {
  for (const name of ON) {
    assert.equal(step(name, "probe").bus, "connected");
    assert.deepEqual([step(name, "gh-auth-token").exit, step(name, "gh-auth-token").length], [0, environment.tokenLength]);
    assert.deepEqual([step(name, "gh-auth-status").exit, step(name, "gh-auth-status").source], [0, "keyring"]);
    assert.deepEqual([step(name, "gh-api-user").exit, step(name, "gh-api-user").login], [0, "fixture"]);
    assert.deepEqual([step(name, "credential-helper").exit, step(name, "credential-helper").length], [0, environment.tokenLength]);
    assert(requests(name, "api").some((request) => request.path === "/api/v3/user" && request.authorized && request.tokenLength === environment.tokenLength));
  }
});
check(`with network access on${dryRun ? " (the control alone)" : ", on either host,"} \`git ls-remote\`, a first push and a lease push work through it`, () => {
  for (const name of ON) {
    assert.deepEqual([step(name, "ls-remote").exit, step(name, "ls-remote").refs.includes("refs/heads/main")], [0, true]);
    const push = step(name, "push");
    const lease = step(name, "lease-push");
    assert.deepEqual([push.commitExit, push.exit, lease.commitExit, lease.exit, lease.replaces], [0, 0, 0, 0, push.head]);
    assert.notEqual(lease.head, push.head);
    const ref = `refs/heads/${name}`;
    assert.deepEqual(outcome(name).received, [{ old: "0".repeat(40), new: push.head, ref }, { old: push.head, new: lease.head, ref }], `${name}: the server received the push and the lease, nothing else`);
    // Git asks without a login first, is refused, and asks the helper.
    const served = requests(name, "git");
    assert(served.every((request) => request.authorized ? request.scheme === "Basic" && request.tokenLength === environment.tokenLength && request.status === 200 : request.scheme === null && request.status === 401));
    assert.equal(served.filter((request) => request.authorized && request.method === "POST" && request.path.endsWith("/git-receive-pack")).length, 2, `${name}: two pushes`);
  }
});
if (!dryRun) check("with network access off, on either host, nothing reaches the keyring or the server", () => {
  for (const name of OFF) {
    assert.equal(step(name, "probe").bus, "connect EPERM");
    assert.deepEqual([step(name, "gh-auth-token").exit, step(name, "gh-auth-token").length, step(name, "credential-helper").exit, step(name, "credential-helper").length], [1, 0, 1, 0]);
    for (const wanted of ["gh-auth-status", "gh-api-user", "ls-remote", "push", "lease-push"]) assert.notEqual(step(name, wanted).exit, 0, `${name}: ${wanted}`);
    assert.deepEqual([step(name, "gh-auth-status").source, step(name, "gh-api-user").login, step(name, "ls-remote").refs], [null, null, []]);
    assert.deepEqual([step(name, "push").commitExit, step(name, "lease-push").commitExit], [0, 0]);
    assert.deepEqual([requests(name, "api"), requests(name, "git"), of("connect").filter((connect) => connect.case === name && connect.allowed), outcome(name).received], [[], [], [], []]);
  }
});
if (!dryRun) check("with network access off, `gh auth status` calls the sound login invalid, and Git fails to connect", () => {
  for (const name of OFF) {
    assert.match(step(name, "gh-auth-status").said, /The token in default is invalid/);
    assert.match(step(name, "gh-auth-token").said, /^no oauth token found for /);
    for (const wanted of ["ls-remote", "push", "lease-push"]) assert.match(step(name, wanted).said, /unable to access .*Failed to connect to \S+ port 443 via 127\.0\.0\.1/);
  }
});

for (const claim of checks) console.log(`ok - ${claim}`);
if (dryRun) console.log("note - a dry run: no Codex started, so no case of Codex's was measured");
