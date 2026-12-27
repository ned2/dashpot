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
// The sources change only with a new trace, so they must always match.
for (const [file, digest] of Object.entries(environment.sourceSHA256)) assert.equal(createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"), digest, `${file} matches the hash the run recorded`);

const snapshots = of("snapshot");
const at = (step) => { const found = snapshots.find((record) => record.step === step); assert(found, step); return found; };
const located = (step, label) => at(step).located[label];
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
  for (const record of snapshots.filter((entry) => entry.step !== "without-plugin")) for (const [name, pane] of Object.entries(record.panes)) {
    if (!pane.client) continue;
    assert.equal(pane.presence.pid, pane.client.pid, `${record.step} ${name}`);
    assert.equal(pane.presence.sessionID, pane.shows && `<${pane.shows}>`, `${record.step} ${name}`);
    compared++;
  }
  assert(compared > 35);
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
check("the arguments keep the first session after a switch", () => assert.equal(at("switched-to-new").panes.four.client.args, "opencode --session <gamma>"));
check("the title holds the session's title, which two sessions share", () => {
  const { one, two } = at("two-terminals").panes;
  assert.notEqual(one.shows, two.shows);
  assert.equal(one.title, two.title);
});
check("the tab strip is shared by every client, a standalone one's tab included", () => {
  const { one, two } = at("two-terminals").panes;
  assert.deepEqual(one.presence.tabs, ["<alpha>", "<beta>"]);
  assert.deepEqual(two.presence.tabs, one.presence.tabs);
  assert(at("standalone").panes.four.presence.tabs.includes("<standalone>"));
});
check("an exited or terminated client removes its record; a killed one's is ignored", () => {
  assert.equal(at("exited").presenceFiles, at("switched-by-list").presenceFiles - 1);
  assert.equal(at("killed").presenceFiles - at("killed").presenceLive, 1);
  assert.match(located("killed", "alpha").reason, NONE);
  assert.match(located("restarted-after-kill", "alpha").reason, NONE);
  assert.equal(at("terminated").presenceLive, at("restarted-after-kill").presenceLive - 1);
  assert.equal(at("pane-closed").presenceFiles, at("terminated").presenceFiles - 1);
  assert.match(located("pane-closed", "beta").reason, NONE);
});
check("a record whose pid another process now has is ignored", () => assert.match(located("reused-pid", "alpha").reason, NONE));
check("a suspended client is not what its terminal shows", () => {
  assert.equal(at("suspended").panes.two.client.foreground, false);
  assert.match(located("suspended", "beta").reason, NONE);
  assert.equal(located("resumed-to-foreground", "beta").pane, "two");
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
check("the service has no terminal and its API names no client", () => {
  assert(snapshots.every((record) => record.service.terminal === "?"));
  const [api] = of("api");
  for (const [route, answer] of Object.entries(api.answers)) assert.deepEqual([answer.status, answer.namesAClient], [200, false], route);
  assert.deepEqual(api.clientRoutes, ["/api/session/{sessionID}/view", "/api/experimental/client-mcp/token", "/api/experimental/client-mcp", "/api/experimental/artifacts/{artifactID}/view/*"]);
});
check("every client is connected to the service, whichever session it shows", () => {
  for (const pane of Object.values(at("before-switch").panes)) assert(pane.client.serviceConnections > 0);
});
check("a standalone client's private server has no terminal; its parent, the client, has the pane's", () => {
  const [standalone] = of("standalone");
  assert.equal(standalone.servers.length, 1);
  const [server] = standalone.servers;
  assert.match(server.args, /opencode serve --stdio --port 0$/);
  assert.deepEqual([server.terminal, server.childOfClient], ["?", true]);
  assert.equal(`/dev/${standalone.client.terminal}`, standalone.pane);
  assert.equal(located("standalone", "standalone").pane, "three");
});
check("the prototype switches a person's tmux client to each session's pane", () => {
  assert.deepEqual(of("switch").map((record) => [record.label, record.before, record.after]), [["alpha", "dashboard", "one"], ["beta", "dashboard", "two"], ["gamma", "dashboard", "four"]]);
});
for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`${checks.length} checks passed over ${records.length} records`);
