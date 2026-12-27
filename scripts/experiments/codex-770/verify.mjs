// Independent verifier for the Codex 770 terminal evidence trace. Checks what
// each candidate said at each step against what the panes were made to show,
// without importing the runner or the prototype.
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
assert.equal(environment.version, "codex-cli 0.180.0");
assert.equal(environment.tmux, "tmux 3.8a");
assert.equal(of("run.failed").length, 0);
const [stopped] = of("stopped");
assert.equal(stopped.remaining, 0, "nothing of the fixture still runs");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
// The sources change only with a new trace, so they must always match.
for (const [file, digest] of Object.entries(environment.sourceSHA256)) assert.equal(createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"), digest, `${file} matches the hash the run recorded`);

const snapshots = of("snapshot");
const at = (step) => { const found = snapshots.find((record) => record.step === step); assert(found, step); return found; };
const last = (title) => title.split(" | ").at(-1);
const clients = snapshots.flatMap((record) => Object.values(record.panes).filter((pane) => pane.client).map((pane) => ({ step: record.step, ...pane })));
const located = (step, label) => at(step).located[label];
const alone = (step, label) => at(step).titleAlone[label];
const SEVERAL = /^Several panes/;
const LEFTOVER = /^The title is a leftover/;
const MAYBE = /may be a leftover/;

check("every client is on the daemon, by one connection each", () => {
  assert(clients.length > 40);
  for (const client of clients) assert.equal(client.client.daemonSockets, 1, client.step);
});
check("the release's own title names no conversation, and a running client keeps it", () => {
  for (const step of ["default-title", "setting-added-while-running", "two-terminals"]) assert.equal(at(step).panes.default.title, "SPIKE:zero say so | project");
});
check("with the setting, a client's title ends with the id its screen shows, whenever it shows a conversation", () => {
  const shown = clients.filter((client) => client.shows && client.shows !== "zero");
  assert(shown.length > 25);
  for (const client of shown) assert.equal(last(client.title), `<${client.shows}:29>...`, client.step);
});
check("the setting needs no daemon restart", () => assert.equal(of("daemon.same")[0].same, true));
check("working and waiting for an approval keep the id", () => {
  assert.match(at("working").panes.one.title, /^\S SPIKE:alpha.*<alpha:29>\.\.\.$/);
  assert.match(at("approval-prompt").panes.one.title, /^\[ [!.] \] Action Required \|.*<alpha:29>\.\.\.$/);
});
check("one terminal; two on different conversations", () => {
  assert.equal(located("one-terminal", "alpha").pane, "one");
  assert.equal(located("two-terminals", "alpha").pane, "one");
  assert.equal(located("two-terminals", "beta").pane, "two");
});
check("a conversation named after another's id is not taken for it", () => {
  assert.match(at("name-imitates-an-id").panes.two.title, /^x \| <alpha:29>\.\.\. \| project \| <beta:29>\.\.\.$/);
  assert.equal(located("name-imitates-an-id", "alpha").pane, "one");
});
check("two terminals on one conversation both name it, so none is chosen", () => {
  assert.equal(last(at("same-conversation-twice").panes.three.title), "<alpha:29>...");
  assert.match(located("same-conversation-twice", "alpha").reason, SEVERAL);
});
check("a switch moves the title, while the arguments keep the first conversation", () => {
  for (const [step, label] of [["switched-to-new", "gamma"], ["switched-by-resume", "beta"]]) {
    assert.equal(last(at(step).panes.three.title), `<${label}:29>...`);
    assert.equal(at(step).panes.three.client.args, "codex resume <alpha>");
  }
  assert.equal(located("switched-to-new", "gamma").pane, "three");
  assert.equal(located("switched-to-new", "alpha").pane, "one");
});
check("an older conversation opened inside a client cannot be told from a leftover, so it is refused", () => {
  assert.match(located("switched-by-resume", "beta").reason, MAYBE);
  assert.match(alone("switched-by-resume", "beta").reason, SEVERAL);
});
check("the agents overview keeps the title of the conversation it was opened from", () => {
  assert.equal(at("agents-overview").panes.two.shows, null);
  assert.equal(located("agents-overview", "beta").pane, "two");
  assert.equal(last(at("opened-from-overview").panes.two.title), "<gamma:29>...");
});
check("a client that exits clears its title; a killed one leaves it", () => {
  assert.equal(at("exited").panes.three.title, "");
  assert.match(at("killed").panes.one.title, /<alpha:29>/);
  assert.notEqual(at("terminated").panes.one.title, "");
  for (const step of ["killed", "suspended"]) assert.match(located(step, step === "killed" ? "alpha" : "beta").reason, LEFTOVER);
});
check("the title alone names a wrong pane after a kill; the prototype's rule refuses there", () => {
  for (const [step, label] of [["picker-after-kill", "alpha"], ["restarted-without-a-title", "delta"]]) {
    assert.equal(at(step).panes.one.shows, null);
    assert.equal(alone(step, label).pane, "one");
    assert.match(located(step, label).reason, MAYBE);
  }
});
check("the prototype never names a pane that shows another conversation", () => {
  for (const record of snapshots) for (const [label, answer] of Object.entries(record.located)) {
    if (!answer.pane || (record.step === "agents-overview" && label === "beta")) continue;
    assert.equal(record.panes[answer.pane].shows, label, `${record.step} ${label}`);
  }
});
check("no other candidate names the conversation: files, logs, log database, protocol", () => {
  for (const client of clients) {
    assert.deepEqual(client.client.codexFiles.filter((file) => /<(zero|alpha|beta|gamma|delta)/.test(file)), []);
    assert.deepEqual(client.client.logNames.flat(), []);
  }
  for (const record of snapshots) assert.equal(record.logDatabase?.clientRows ?? 0, 0);
  const [protocol] = of("protocol");
  assert.deepEqual(protocol.namesAClient, []);
  assert.deepEqual([...protocol.threadReadKeys, ...protocol.diagnosticsKeys].filter((key) => /client|connection|subscri|tty|terminal|pid/i.test(key)), []);
});
check("the daemon has no terminal of a pane, and holds the conversations' files itself", () => {
  assert(snapshots.every((record) => record.daemon.terminal === false));
  assert.deepEqual(at("two-terminals").daemon.files, ["zero", "alpha", "beta"]);
});
check("the prototype switches a person's tmux client to each conversation's pane", () => {
  assert.deepEqual(of("switch").map((record) => [record.label, record.before, record.after]), [["alpha", "dashboard", "one"], ["beta", "dashboard", "two"], ["gamma", "dashboard", "three"]]);
});
for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`${checks.length} checks passed over ${records.length} records`);
