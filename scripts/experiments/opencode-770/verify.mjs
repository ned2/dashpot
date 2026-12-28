// Independent verifier for the OpenCode 770 terminal evidence trace. Checks
// what each candidate said at each step against what the panes were made to
// show, without importing the runner or the prototype.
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

const snapshots = of("snapshot");
const at = (step) => { const found = snapshots.find((record) => record.step === step); assert(found, step); return found; };
const located = (step, label) => at(step).located[label];
const byParent = (step, label) => at(step).byParent[label];
const recorded = (step, pid) => at(step).recorded.find((entry) => entry.pid === pid)?.session ?? null;
// While the runner makes a record unwritable, no record matches the screen.
const BROKEN = ["write-fails", "write-and-removal-fail"];
const SEVERAL = /^Several panes/;
const NONE = /^No pane/;

check("without the plugin nothing names the pane", () => {
  assert.equal(at("without-plugin").presenceFiles, 0);
  assert.match(located("without-plugin", "alpha").reason, NONE);
});
check("a running client loads the plugin when it is installed, with no restart", () => {
  assert.equal(at("plugin-added-while-running").panes.one.client.pid, at("without-plugin").panes.one.client.pid);
  assert.equal(located("plugin-added-while-running", "alpha").pane, "one");
});
check("the plugin runs in the client's process and records exactly what its screen shows", () => {
  let compared = 0;
  for (const record of snapshots.filter((entry) => entry.step !== "without-plugin" && !BROKEN.includes(entry.step))) for (const [name, pane] of Object.entries(record.panes)) {
    if (!pane.client) continue;
    assert.equal(pane.presence.pid, pane.client.pid, `${record.step} ${name}`);
    assert.equal(pane.presence.sessionID, pane.shows && `<${pane.shows}>`, `${record.step} ${name}`);
    compared++;
  }
  assert(compared > 50);
});
check("one terminal; two on different sessions; two on one session", () => {
  assert.equal(located("one-terminal", "alpha").pane, "one");
  assert.equal(located("two-terminals", "alpha").pane, "one");
  assert.equal(located("two-terminals", "beta").pane, "two");
  assert.match(located("same-session-twice", "alpha").reason, SEVERAL);
});
check("a switch moves the record: home screen, a new session, one from the list", () => {
  assert.match(located("home-screen", "gamma").reason, NONE);
  assert.equal(located("switched-to-new", "delta").pane, "four");
  assert.match(located("switched-to-new", "gamma").reason, NONE);
  assert.equal(located("switched-by-list", "gamma").pane, "four");
});
check("the arguments name the session a client was started with, in every client, and keep it after a switch", () => {
  const { one, two, three } = at("same-session-twice").panes;
  assert.deepEqual([one, two, three].map((pane) => pane.client.args), ["alpha", "beta", "alpha"].map((label) => `opencode --session <${label}>`));
  assert.equal(at("switched-to-new").panes.four.client.args, "opencode --session <gamma>");
});
check("the title holds the session's title, which two sessions share", () => {
  const { one, two } = at("two-terminals").panes;
  assert.notEqual(one.shows, two.shows);
  assert.equal(one.title, two.title);
});
check("the title follows a switch, is cleared by an exit or SIGTERM, and is left by a killed client", () => {
  assert.deepEqual(["before-switch", "home-screen", "switched-to-new"].map((step) => at(step).panes.four.title), ["OC | Another title", "OpenCode", "OC | Fixture complete."]);
  assert.equal(at("exited").panes.three.title, "");
  assert.equal(at("terminated").panes.one.title, "");
  assert.equal(at("killed").panes.one.client, null);
  assert.equal(at("killed").panes.one.title, "OC | Same title");
});
check("the tab strip is shared by every client, a standalone one's tab included", () => {
  const { one, two } = at("two-terminals").panes;
  assert.deepEqual(one.presence.tabs, ["<alpha>", "<beta>"]);
  assert.deepEqual(two.presence.tabs, one.presence.tabs);
  assert.deepEqual(at("same-session-twice").panes.three.presence.tabs, one.presence.tabs);
  assert(at("standalone-one").panes.four.presence.tabs.includes("<own>"));
  // Every session opened, and still there once no client shows it.
  assert.deepEqual(at("switched-by-list").panes.four.presence.tabs, ["<alpha>", "<beta>", "<gamma>", "<delta>"]);
  assert(Object.values(at("killed").panes).every((pane) => pane.shows !== "alpha"));
  assert(at("killed").panes.four.presence.tabs.includes("<alpha>"));
});
check("an exited or terminated client removes its record; a killed one's is ignored", () => {
  assert.equal(at("exited").presenceFiles, at("switched-by-list").presenceFiles - 1);
  assert.equal(at("killed").presenceFiles - at("killed").presenceLive, 1);
  assert.match(located("killed", "alpha").reason, NONE);
  assert.match(located("restarted-after-kill", "alpha").reason, NONE);
  assert.equal(at("terminated").presenceFiles, at("restarted-after-kill").presenceFiles - 1);
  assert.equal(at("pane-closed").presenceFiles, at("terminated").presenceFiles - 1);
  assert.match(located("pane-closed", "beta").reason, NONE);
});
check("a record whose pid another process now has is ignored", () => assert.match(located("reused-pid", "alpha").reason, NONE));
check("a suspended client is not what its terminal shows", () => {
  assert.equal(at("suspended").panes.two.client.foreground, false);
  assert.match(located("suspended", "beta").reason, NONE);
  assert.equal(located("resumed-to-foreground", "beta").pane, "two");
});
check("a first client brought back after a second one is killed is found by its own record", () => {
  assert.equal(located("second-client", "delta").pane, "shared");
  assert.match(located("second-client", "alpha").reason, NONE);
  assert.equal(located("second-killed-first-back", "alpha").pane, "shared");
  assert.match(located("second-killed-first-back", "delta").reason, NONE);
});
check("a record that cannot be written after a switch is removed; one that cannot be removed either goes stale", () => {
  const { pid } = at("write-fails").panes.four.client;
  assert.equal(recorded("write-fails", pid), null);
  assert.equal(at("write-and-removal-fail").panes.four.shows, "gamma");
  assert.equal(recorded("write-and-removal-fail", pid), "<delta>");
  for (const step of BROKEN) for (const label of ["gamma", "delta"]) assert.match(located(step, label).reason, NONE);
  assert.equal(located("write-works-again", "delta").pane, "four");
  assert.equal(located("directory-writable-again", "gamma").pane, "four");
});
check("a child session's view names its root too", () => {
  assert.equal(located("child-session", "child").pane, "one");
  assert.equal(located("child-session", "alpha").pane, "one");
});
check("the prototype never names a pane that shows another session", () => {
  for (const record of snapshots) for (const [label, answer] of Object.entries(record.located)) {
    if (!answer.pane || (record.step === "child-session" && label === "alpha")) continue;
    assert.equal(record.panes[answer.pane].shows, label, `${record.step} ${label}`);
  }
});
check("the service has no terminal, and at every step its session routes name no client", () => {
  for (const { step, service, api } of snapshots) {
    assert.equal(service.terminal, "?");
    assert.equal(Object.keys(api).length, 4);
    for (const [route, answer] of Object.entries(api)) assert.deepEqual([answer.status, answer.namesAClient], [200, false], `${step} ${route}`);
  }
  const [spec] = of("api");
  assert.equal(spec.routes, 174);
  assert.deepEqual(spec.clientRoutes, ["/api/session/{sessionID}/view", "/api/experimental/client-mcp/token", "/api/experimental/client-mcp", "/api/experimental/artifacts/{artifactID}/view/*"]);
});
check("every client is connected to the service, whichever session it shows", () => {
  const shared = snapshots.flatMap((record) => Object.values(record.panes)).filter((pane) => pane.client?.foreground && !pane.client.args.includes("--standalone"));
  assert(shared.length > 50);
  for (const pane of shared) assert(pane.client.serviceConnections > 1);
});
check("a standalone client's private server has no terminal; its parent, the client, has the pane's", () => {
  assert.equal(of("standalone").length, 2);
  for (const standalone of of("standalone")) {
    assert.equal(standalone.servers.length, 1);
    const [server] = standalone.servers;
    assert.match(server.args, /opencode serve --stdio --port 0$/);
    assert.deepEqual([server.terminal, server.childOfClient], ["?", true]);
    assert.equal(`/dev/${standalone.client.terminal}`, standalone.pane);
  }
});
check("standalone clients that stay on their session: the parent and the record agree, for one and for two", () => {
  for (const rule of [located, byParent]) {
    assert.equal(rule("standalone-one", "own").pane, "three");
    assert.equal(rule("standalone-two", "own").pane, "three");
    assert.equal(rule("standalone-two", "second").pane, "one");
  }
});
check("after a standalone client leaves its session the parent names a wrong pane, and the record does not", () => {
  assert.equal(at("standalone-home").panes.three.shows, null);
  assert.equal(at("standalone-switched").panes.three.shows, "later");
  for (const step of ["standalone-home", "standalone-switched"]) {
    assert.equal(byParent(step, "own").pane, "three");
    assert.match(located(step, "own").reason, NONE);
    assert.equal(located(step, "second").pane, "one");
  }
  assert.equal(located("standalone-switched", "later").pane, "three");
});
check("a closed or killed standalone client's private server ends with it, and neither route names a pane", () => {
  for (const [step, label] of [["standalone-exited", "own"], ["standalone-exited", "later"], ["standalone-killed", "second"]]) {
    assert.equal(at(step).hosts[label].alive, false, `${step} ${label}`);
    assert.match(located(step, label).reason, NONE);
    assert.match(byParent(step, label).reason, NONE);
  }
});
check("the prototype switches a person's tmux client to each session's pane", () => {
  assert.deepEqual(of("switch").map((record) => [record.label, record.before, record.after]), [["alpha", "dashboard", "one"], ["beta", "dashboard", "two"], ["gamma", "dashboard", "four"]]);
});
for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`${checks.length} checks passed over ${records.length} records`);
