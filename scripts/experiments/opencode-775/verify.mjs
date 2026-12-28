// Independent verifier for the OpenCode 775 trace. Checks what `Enter` did at
// each step against what the panes' screens showed, without importing the
// runner, the plugin or Dashpot.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind) => records.filter((record) => record.kind === kind);
const checks = [];
const check = (claim, test) => { test(); checks.push(claim); };

const environment = records[0];
assert.equal(environment.version, "opencode v2.6.7");
assert.equal(environment.tmux, "tmux 3.8a");
assert.equal(of("run.failed").length, 0);
const [stopped] = of("stopped");
assert.equal(stopped.remaining, 0, "nothing of the fixture still runs");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
// A source changed since the run is reported, and fails only under --strict.
const digest = (file) => { try { return createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"); } catch { return null; } };
const drifted = Object.entries(environment.sourceSHA256).filter(([file, recorded]) => digest(file) !== recorded).map(([file]) => file);
if (drifted.length) console.log(`note - sources changed since the run: ${drifted.join(", ")}`);
assert(!(strict && drifted.length), `sources differ from the run's: ${drifted.join(", ")}`);

const NO_RECORD = "No OpenCode terminal reports showing this session. If one does, run `dashpot integrate opencode`";
const FRESH_MS = 2000;
const snapshots = of("snapshot");
const at = (step) => { const found = snapshots.find((record) => record.step === step); assert(found, step); return found; };
const goes = (step, label, pane) => assert.deepEqual(at(step).enter[label], { pane, reason: null }, `${step} ${label}`);
const stays = (step, label, reason = NO_RECORD) => assert.deepEqual(at(step).enter[label], { pane: null, reason }, `${step} ${label}`);
const recordOf = (step, pane) => at(step).records.find((entry) => entry.record.pid === at(step).panes[pane].client?.pid) ?? null;
const integrated = (how) => { const found = of("integrated").find((record) => record.how === how); assert(found, how); return found.messages; };

check("before the first client, every directory OpenCode named was the fixture's, and no service was registered", () => {
  const [{ paths, service }] = of("isolation");
  const named = [...paths.matchAll(/(\S*\/\S*)/g)].map((match) => match[1]);
  assert(named.length > 3);
  assert(named.every((name) => name.startsWith("$ROOT/")), paths);
  assert.equal(service, null);
});
check("Enter never went to a pane that was not showing the session, or a child of it", () => {
  let went = 0;
  for (const { step, enter, panes } of snapshots) for (const [label, { pane, reason }] of Object.entries(enter)) {
    if (!pane) { assert(reason, `${step} ${label}`); continue; }
    const wanted = label === "beta" && step === "child-session" ? "child" : label;
    assert(panes[pane]?.shows.includes(wanted), `${step}: ${label} went to ${pane}, which shows ${panes[pane]?.shows}`);
    assert.equal(panes[pane].client.foreground, true);
    went++;
  }
  assert(went > 30, `${went} moves`);
});
check("a session no pane shows is refused with the message that names the integration", () => {
  let refused = 0;
  for (const { step, enter, panes } of snapshots) for (const [label, { reason }] of Object.entries(enter)) {
    if (Object.values(panes).some((pane) => pane.shows.includes(label)) || (label === "beta" && step === "child-session")) continue;
    assert.equal(reason, NO_RECORD, `${step} ${label}`);
    refused++;
  }
  assert(refused > 30, `${refused} refusals`);
});
check("with the server's plugin alone Enter refuses, and the upgrade adds the terminal plugin only", () => {
  stays("server-plugin-only", "alpha");
  assert.deepEqual(at("server-plugin-only").records, []);
  assert.deepEqual(at("server-plugin-only").panes.one.shows, ["alpha"]);
  const messages = integrated("upgrade");
  assert(messages.some((line) => line.startsWith("OpenCode plugin already installed in ")));
  assert(messages.some((line) => line.startsWith("installed the OpenCode terminal plugin in ")));
});
check("a client already running loads the plugin when it is installed", () => {
  goes("installed-while-running", "alpha", "one");
  assert.equal(at("installed-while-running").panes.one.client.pid, at("server-plugin-only").panes.one.client.pid);
});
check("the server lists no plugin of the terminal plugin's, failed or not", () => {
  const [{ status, body }] = of("plugins");
  assert.equal(status, 200);
  assert(body.data.some((plugin) => plugin.source.path === "$ROOT/config/opencode/plugins/dashpot.js" && plugin.state.status === "active"), "the directory was read");
  assert(!JSON.stringify(body).includes("dashpot-tui"));
});
check("a record holds the client's identity and its session, is private, and goes when the client does", () => {
  const { file, mode, record } = recordOf("two-terminals", "two");
  assert.deepEqual(Object.keys(record), ["version", "pid", "startedAt", "pidNamespace", "sessionId", "rootSessionId"]);
  assert.equal(file, `${/\d+/.exec(record.pidNamespace)[0]}-${record.pid}.json`);
  assert.deepEqual([record.sessionId, record.rootSessionId, mode], ["<beta>", "<beta>", "0o600"]);
  assert.equal(at("exited").records.length, 2);
  assert.equal(at("same-session-twice").records.length, 3);
  for (const [before, after] of [["restarted-after-kill", "terminated"], ["before-pane-closed", "pane-closed"]]) {
    const { file: closing } = recordOf(before, "two");
    assert.equal(at(before).records.length, 3, before);
    assert.equal(at(after).records.length, 2, after);
    assert(!at(after).records.some((entry) => entry.file === closing), after);
  }
});
check("two terminals on different sessions are told apart", () => {
  goes("two-terminals", "alpha", "one");
  goes("two-terminals", "beta", "two");
});
check("of several terminals on one session, the one beside the dashboard is shown, and otherwise all are named", () => {
  stays("same-session-twice", "alpha", "2 terminals show this session, and Dashpot cannot tell which one you want: one:0.0, three:0.0");
  assert.deepEqual(["one", "three", "beside"].map((name) => at("one-beside-the-dashboard").panes[name].shows), [["alpha"], ["alpha"], ["alpha"]]);
  goes("one-beside-the-dashboard", "alpha", "beside");
});
check("a switch is followed: the home screen, a new session, one from the list", () => {
  goes("before-switch", "gamma", "four");
  stays("home-screen", "gamma");
  assert.equal(recordOf("home-screen", "four"), null);
  goes("switched-to-new", "delta", "four");
  stays("switched-to-new", "gamma");
  goes("switched-by-list", "gamma", "four");
  stays("switched-by-list", "delta");
});
check("a suspended client is refused at once, while its record is fresh, and later", () => {
  const found = recordOf("suspended-at-once", "two");
  assert.equal(found.record.sessionId, "<beta>");
  assert(found.ageMs >= 0 && found.ageMs < FRESH_MS, `${found.ageMs} ms`);
  assert.equal(at("suspended-at-once").panes.two.client.foreground, false);
  stays("suspended-at-once", "beta");
  stays("suspended", "beta");
  goes("continued", "beta", "two");
});
check("a killed client's record is refused at once and later, and the next client to start clears it", () => {
  const [left, cleared] = of("dead");
  for (const step of ["killed-at-once", "killed"]) {
    const found = at(step).records.find((entry) => entry.record.pid === left.pid);
    assert.equal(found.record.sessionId, "<beta>");
    stays(step, "beta");
  }
  assert(at("killed-at-once").records.find((entry) => entry.record.pid === left.pid).ageMs < FRESH_MS);
  assert(left.record);
  assert.deepEqual(cleared, { ...cleared, pid: left.pid, record: null });
  goes("restarted-after-kill", "beta", "two");
});
check("a child session on screen leads its root to the pane", () => {
  const { record } = recordOf("child-session", "three");
  assert.deepEqual([record.sessionId, record.rootSessionId], ["<child>", "<beta>"]);
  goes("child-session", "beta", "three");
});
check("a fresh record whose pid is now another client's is refused by its start time", () => {
  const { pid } = at("reused-pid").panes.four.client;
  const planted = at("reused-pid").records.find((entry) => entry.record.sessionId === "<beta>");
  assert.equal(planted.record.pid, pid);
  assert(planted.ageMs < FRESH_MS);
  const own = at("reused-pid").records.find((entry) => entry.record.sessionId === "<gamma>");
  assert.equal(own.record.pid, pid);
  assert.deepEqual({ ...planted.record, startedAt: own.record.startedAt, sessionId: "<gamma>", rootSessionId: "<gamma>" }, own.record);
  assert.notEqual(planted.record.startedAt, own.record.startedAt);
  stays("reused-pid", "beta");
  goes("reused-pid", "gamma", "four");
});
check("a switch that cannot be written removes the old record", () => {
  assert.deepEqual(at("write-fails").panes.four.shows, ["delta"]);
  assert.equal(recordOf("write-fails", "four"), null);
  stays("write-fails", "gamma");
  stays("write-fails", "delta");
  goes("write-works-again", "delta", "four");
});
check("a record that could not be removed either names a live client in front, and only its age refuses it", () => {
  const { panes } = at("write-and-removal-fail");
  const found = recordOf("write-and-removal-fail", "four");
  assert.deepEqual(panes.four.shows, ["gamma"]);
  assert.equal(panes.four.client.foreground, true);
  assert.equal(found.record.sessionId, "<delta>");
  assert.equal(found.record.startedAt, recordOf("write-works-again", "four").record.startedAt);
  assert(found.ageMs > FRESH_MS, `${found.ageMs} ms`);
  stays("write-and-removal-fail", "delta");
  goes("directory-writable-again", "gamma", "four");
});
check("a reload keeps the records right, and once the plugin is removed no timer writes one again", () => {
  assert(of("reload").every((record) => record.status === 0));
  goes("reloaded", "alpha", "one");
  goes("reloaded", "gamma", "four");
  assert.equal(at("reloaded").records.length, 2);
  assert(integrated("removed").some((line) => line.startsWith("removed the OpenCode terminal plugin ")));
  for (const { clients, records: left } of of("removed")) { assert.deepEqual(clients, [true, true]); assert.deepEqual(left, []); }
  assert.deepEqual(at("removed").records, []);
  for (const name of ["one", "four"]) assert.equal(at("installed-again").panes[name].client.pid, at("reloaded").panes[name].client.pid);
  goes("installed-again", "alpha", "one");
});
check("a --standalone client is found by its record, though its server is a child of its own with no terminal", () => {
  for (const { client, servers } of of("standalone").filter((record) => record.servers)) {
    assert.equal(servers.length, 1);
    assert(servers[0].childOfClient && / serve --stdio/.test(servers[0].args), JSON.stringify(client));
  }
  for (const label of ["own", "second"]) assert.equal(at("standalone-two").hosts[label].terminal, "?");
  goes("standalone-one", "own", "three");
  goes("standalone-two", "own", "three");
  goes("standalone-two", "second", "one");
});
check("the session a --standalone client switched away from is refused, though its server is still the client's child", () => {
  stays("standalone-home", "own");
  const switched = of("standalone").find((record) => record.when === "switched");
  assert.equal(switched.hostParent, switched.client);
  assert.equal(at("standalone-switched").panes.three.client.pid, switched.client);
  stays("standalone-switched", "own");
  goes("standalone-switched", "later", "three");
  stays("standalone-exited", "later");
  goes("standalone-exited", "second", "one");
  stays("standalone-killed", "second");
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`${checks.length} checks passed over ${records.length} records`);
