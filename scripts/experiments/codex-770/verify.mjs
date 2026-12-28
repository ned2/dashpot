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
const strict = process.argv.includes("--strict");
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
// A source changed since the run is reported, and fails only under --strict.
const digest = (file) => { try { return createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"); } catch { return null; } };
const drifted = Object.entries(environment.sourceSHA256).filter(([file, recorded]) => digest(file) !== recorded).map(([file]) => file);
if (drifted.length) console.log(`note - sources changed since the run: ${drifted.join(", ")}`);
assert(!(strict && drifted.length), `sources differ from the run's: ${drifted.join(", ")}`);

const snapshots = of("snapshot");
const at = (step) => { const found = snapshots.find((record) => record.step === step); assert(found, step); return found; };
const last = (title) => title.split(" | ").at(-1);
const cut = (label) => `<${label}:29>...`;
const threadOf = (label) => of("model.request").find((record) => record.prompt === `SPIKE:${label}`).thread;
const clients = snapshots.flatMap((record) => Object.entries(record.panes).filter(([, pane]) => pane.client).map(([name, pane]) => ({ step: record.step, name, ...pane })));
// The three rules for a title that an ended or stopped client may have left.
const byAge = (step, label) => at(step).located[label];
const byWriter = (step, label) => at(step).byWriter[label];
const alone = (step, label) => at(step).titleAlone[label];
const NONE = /^No pane/;
const SEVERAL = /^Several panes/;
const LEFTOVER = /^The title of \S+ is a leftover/;
const MAYBE = /may be a leftover/;
const UNWRITTEN = /was not written by its client/;
const CROWDED = /^Several Codex clients/;
const RETURNED = ["second-suspended-first-back", "second-killed-first-back", "second-killed-first-idle"];

check("every client is on the daemon, by one connection each, whatever it shows", () => {
  assert(clients.length > 80);
  for (const client of clients.filter((entry) => entry.client.foreground)) assert.equal(client.client.daemonSockets, 1, `${client.step} ${client.name}`);
});
check("the release's own title names no conversation: one terminal, two, both on one conversation after a switch, and closed", () => {
  const titles = { "default-title": ["zero", null], "default-title-two": ["zero", "other"], "default-title-switched-to-the-same": ["zero", "zero"], "default-title-closed": ["zero", null] };
  for (const [step, [one, two]] of Object.entries(titles)) {
    const { default: first, plain } = at(step).panes;
    assert.deepEqual([first.shows, plain?.shows ?? null], [one, two], step);
    assert.equal(first.title, `SPIKE:${one} say so | project`, step);
    if (two) assert.equal(plain.title, `SPIKE:${two} say so | project`, step);
    for (const answer of Object.values(at(step).titleAlone)) assert.match(answer.reason, NONE);
  }
  assert.equal(at("default-title-closed").panes.plain.title, "");
});
check("a running client keeps its title when the setting is added to the file, and takes it from /title at once", () => {
  for (const step of ["setting-added-while-running", "two-terminals", "second-killed-first-prompted"]) assert.equal(at(step).panes.default.title, "SPIKE:zero say so | project");
  assert.equal(last(at("title-command").panes.default.title), cut("zero"));
  assert.equal(at("title-command").panes.default.client.pid, at("default-title").panes.default.client.pid);
});
check("with the setting, a client's title ends with the id its screen shows, but for a first client brought back", () => {
  const shown = clients.filter((client) => client.shows && client.client.foreground && !["default", "plain"].includes(client.name)
    && client.step !== "untitled-conversation" && !(client.name === "shared" && RETURNED.includes(client.step)));
  assert(shown.length > 50);
  for (const client of shown) assert.equal(last(client.title), cut(client.shows), `${client.step} ${client.name}`);
});
check("the id is there before the first prompt, in a new client and after /new", () => {
  assert.equal(last(at("before-first-prompt").panes.one.title), `${threadOf("alpha").slice(0, 29)}...`);
  assert.equal(last(at("new-before-first-prompt").panes.three.title), `${threadOf("gamma").slice(0, 29)}...`);
});
check("the setting needs no daemon restart", () => assert.equal(of("daemon.same")[0].same, true));
check("working and waiting for an approval keep the id", () => {
  assert.match(at("working").panes.one.title, /^\S SPIKE:alpha.*<alpha:29>\.\.\.$/);
  assert.match(at("approval-prompt").panes.one.title, /^\[ [!.] \] Action Required \|.*<alpha:29>\.\.\.$/);
});
check("one terminal; two on different conversations", () => {
  for (const rule of [byAge, byWriter]) {
    assert.equal(rule("one-terminal", "alpha").pane, "one");
    assert.equal(rule("two-terminals", "alpha").pane, "one");
    assert.equal(rule("two-terminals", "beta").pane, "two");
  }
});
check("a conversation named after another's id is not taken for it", () => {
  assert.match(at("name-imitates-an-id").panes.two.title, /^x \| <alpha:29>\.\.\. \| project \| <beta:29>\.\.\.$/);
  assert.equal(alone("name-imitates-an-id", "alpha").pane, "one");
});
check("two terminals on one conversation both name it, so none is chosen", () => {
  assert.equal(last(at("same-conversation-twice").panes.three.title), cut("alpha"));
  for (const rule of [byAge, byWriter]) assert.match(rule("same-conversation-twice", "alpha").reason, SEVERAL);
});
check("a switch moves the title, while the arguments keep the first conversation", () => {
  for (const [step, label] of [["switched-to-new", "gamma"], ["switched-by-resume", "beta"]]) {
    assert.equal(last(at(step).panes.three.title), cut(label));
    assert.equal(at(step).panes.three.client.args, "codex resume <alpha>");
  }
  for (const rule of [byAge, byWriter]) {
    assert.equal(rule("switched-to-new", "gamma").pane, "three");
    assert.equal(rule("switched-to-new", "alpha").pane, "one");
  }
});
check("an older conversation opened inside a client is refused by age, and found by writer", () => {
  assert.equal(at("picked-after-kill").panes.one.shows, "gamma");
  assert.match(byAge("picked-after-kill", "gamma").reason, MAYBE);
  assert.equal(byWriter("picked-after-kill", "gamma").pane, "one");
  assert.match(byWriter("switched-by-resume", "beta").reason, SEVERAL);
});
check("the agents overview keeps the title of the conversation it was opened from, and every rule accepts it", () => {
  assert.equal(at("agents-overview").panes.two.shows, null);
  for (const rule of [byAge, byWriter, alone]) assert.equal(rule("agents-overview", "beta").pane, "two");
  assert.equal(last(at("opened-from-overview").panes.two.title), cut("gamma"));
});
check("a client that exits clears its title; one killed, terminated or stopped leaves it, and no client in front refuses it", () => {
  assert.equal(at("exited").panes.three.title, "");
  assert.equal(last(at("killed").panes.one.title), cut("alpha"));
  assert.equal(at("terminated").panes.one.client, null);
  assert.equal(at("terminated").panes.one.title, at("restarted-after-kill").panes.one.title);
  assert.match(last(at("terminated").panes.one.title), /^[0-9a-f-]{29}\.\.\.$/);
  for (const rule of [byAge, byWriter, alone]) {
    assert.match(rule("killed", "alpha").reason, LEFTOVER);
    assert.match(rule("suspended", "beta").reason, LEFTOVER);
    assert.equal(rule("resumed-to-foreground", "beta").pane, "two");
  }
});
check("after a kill the title alone names a wrong pane: in the picker until one is picked, and above a client with no title until it ends", () => {
  for (const [step, label, shows] of [["picker-after-kill", "alpha", null], ["restarted-without-a-title", "delta", null], ["untitled-conversation", "delta", "untitled"]]) {
    assert.equal(at(step).panes.one.shows, shows);
    assert.equal(alone(step, label).pane, "one", step);
    assert.match(byAge(step, label).reason, MAYBE);
    assert.match(byWriter(step, label).reason, UNWRITTEN);
  }
  assert.match(alone("picked-after-kill", "alpha").reason, NONE);
  assert.equal(last(at("untitled-exited").panes.one.title), cut("delta"));
});
check("a first client brought back in front keeps the second one's title, until its own next changes", () => {
  const first = at("first-client").panes.shared.client.pid;
  for (const step of RETURNED) {
    const { shared } = at(step).panes;
    assert.deepEqual([shared.shows, shared.client.pid, shared.client.foreground], ["first", first, true]);
    assert.equal(last(shared.title), cut("second"));
    assert.equal(alone(step, "second").pane, "shared");
  }
  assert.equal(at("second-killed-first-idle").receiptTime - at("second-killed-first-back").receiptTime > 20000, true);
  assert.equal(last(at("second-killed-first-prompted").panes.shared.title), cut("first"));
});
check("the age rule names a wrong pane once the second client is killed; while it is only stopped, two clients refuse it", () => {
  assert.match(byAge("second-suspended-first-back", "second").reason, CROWDED);
  for (const step of RETURNED.slice(1)) {
    assert.equal(at(step).panes.shared.client.onTerminal, 1);
    assert.equal(byAge(step, "second").pane, "shared");
  }
  // The daemon still holds the killed client's conversation.
  assert(at("second-killed-first-idle").server.loaded.includes("second"));
});
check("the writer rule refuses there, and finds each client's own conversation", () => {
  for (const step of RETURNED) assert.match(byWriter(step, "second").reason, UNWRITTEN);
  assert.equal(byWriter("first-client", "first").pane, "shared");
  for (const step of ["second-client", "second-back"]) assert.equal(byWriter(step, "second").pane, "shared");
  assert.equal(byWriter("second-killed-first-prompted", "first").pane, "shared");
});
check("in every step the writer rule names no pane showing another conversation, but under the overview; the age rule's others are the killed second client's", () => {
  const wrong = (rule) => snapshots.flatMap((record) => Object.entries(record[rule]).filter(([label, answer]) => answer.pane && record.panes[answer.pane].shows !== label).map(([label]) => `${record.step} ${label}`));
  assert.deepEqual(wrong("byWriter"), ["agents-overview beta"]);
  assert.deepEqual(wrong("located"), ["agents-overview beta", "second-killed-first-back second", "second-killed-first-idle second"]);
  assert.deepEqual(wrong("titleAlone"), ["agents-overview beta", "picker-after-kill alpha", "restarted-without-a-title delta", "untitled-conversation delta", ...RETURNED.map((step) => `${step} second`)]);
});
check("no client's files or text log name a conversation, and its text log outlives it", () => {
  for (const client of clients) {
    assert.deepEqual(client.client.codexFiles.filter((file) => /<(zero|other|alpha|beta|gamma|delta|untitled|first|second)/.test(file)), []);
    assert.deepEqual(client.client.logNames.flat(), []);
  }
  assert(of("text-log").length >= 4);
  for (const log of of("text-log")) assert.deepEqual([log.open > 0, log.kept, log.names], [true, log.open, []]);
});
check("at every step the log database holds no client's rows, and the app-server names no client", () => {
  for (const { step, logDatabase, server } of snapshots) {
    assert.equal(logDatabase?.clientRows ?? 0, 0, step);
    assert(server.asked >= 3 && server.answered === server.asked, step);
    assert.deepEqual(server.namesAClient, [], step);
    assert.deepEqual(server.keys.filter((key) => /client|connection|subscri|tty|terminal|pid/i.test(key)), [], step);
  }
});
check("the daemon has no terminal of a pane, and holds the conversations' files itself", () => {
  assert(snapshots.every((record) => record.daemon.terminal === false));
  for (const label of ["zero", "alpha", "beta"]) assert(at("two-terminals").daemon.files.includes(label));
});
check("the prototype switches a person's tmux client to each conversation's pane", () => {
  assert.deepEqual(of("switch").map((record) => [record.label, record.before, record.after]), [["alpha", "dashboard", "one"], ["beta", "dashboard", "two"], ["gamma", "dashboard", "three"]]);
});
for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`${checks.length} checks passed over ${records.length} records`);
