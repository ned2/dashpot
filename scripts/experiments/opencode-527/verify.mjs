// Verifier for the Issue #527 OpenCode trace: checks what OpenCode 2.6.7
// publishes when a permission ask opens and when it is over, and that Dashpot
// shows the session `asking` for exactly as long (ADR 0219).
//
// Usage: node verify.mjs <trace.jsonl> [--strict]
//
// The experiment's helper files must match the hashes the run recorded. The
// runner and this verifier may be edited after the run, and the Dashpot
// sources may change after it, so a difference in any of them is reported, and
// fails only under --strict.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
let checked = 0;
const check = (claim, test) => {
  try { test(); } catch (error) { console.error(`not ok - ${claim}`); throw error; }
  console.log(`ok - ${claim}`);
  checked += 1;
};
const kind = (name, predicate = () => true) => records.filter((record) => record.kind === name && predicate(record));
const one = (name, predicate, what = name) => {
  const found = kind(name, predicate);
  assert.equal(found.length, 1, `exactly one ${what}, not ${found.length}`);
  return found[0];
};
const labelled = (name, label) => one(name, (record) => record.label === label, `${name} ${label}`);

const environment = one("environment");
const digest = (file) => existsSync(file) ? createHash("sha256").update(readFileSync(file)).digest("hex") : null;
for (const [name, recorded] of Object.entries(environment.sourceSHA256)) {
  const own = !name.startsWith("src/");
  if (digest(own ? path.join(here, name) : path.join(checkout, name)) === recorded) continue;
  assert(!strict && (!own || ["run.mjs", "verify.mjs"].includes(name)), `${name} differs from the run's`);
  console.log(`note - ${own ? "runner or verifier" : name} changed since this trace was recorded`);
}

const known = one("known").sessions;
const RESTARTS = ["stop", "kill"];
const RELOADS = ["reloadone", "reloadtwo"];
const ROUNDS = [...RELOADS, ...RESTARTS];
// Each event once, however many instances received it, as the first did.
const seen = new Set();
const received = kind("probe", (record) => record.type === "event").filter((record) => !seen.has(record.eventID) && seen.add(record.eventID));
const eventsOf = (name) => received.filter((record) => record.sessionID === known[name]);
const story = (name) => eventsOf(name).map((record) => record.event.replace(/^session\./, "") + (record.reply ? ` ${record.reply}` : ""));
const permission = received.filter((record) => record.event.startsWith("permission."));
const opened = (name) => eventsOf(name).filter((record) => record.event === "permission.asked").map((record) => record.requestID);
const openIn = (label, name) => labelled("sessions", label).sessions[name];
const shown = (label, name) => {
  const runs = labelled("observation", label).runs.filter((item) => item.session === name);
  assert(runs.length <= 1, `${label}: ${name} is shown once`);
  const [run] = runs;
  assert.equal(run ? run.askedAt !== null : false, run?.state === "asking", `${label}: ${name} has the time of an ask only while asking`);
  return run?.state ?? null;
};
const reads = (states) => {
  for (const [label, state] of Object.entries(states)) assert.equal(shown(label, label.split("-")[0]), state, label);
};

check("the run finished, on OpenCode 2.6.7, with this checkout's Dashpot, leaving no process", () => {
  assert.equal(environment.version, "opencode v2.6.7");
  assert.equal(environment.installedMatchesSource, true);
  one("done");
  assert.deepEqual([kind("failure").length, kind("missing").length, kind("server.error").length], [0, 0, 0]);
  assert.equal(one("cleanup").remaining, 0);
});
check("every service the run started, and so every one it stopped, was the fixture's own", () => {
  const started = kind("service.start");
  assert.equal(started.length, 3);
  for (const service of started) assert.deepEqual(service.isolated, { environment: true, executable: true, port: true });
  for (const stop of kind("service.stop")) assert(started.some((service) => service.pid === stop.pid));
});
check("no helper run failed", () => {
  for (const outcome of labelled("outcomes", "all").outcomes) assert.equal(outcome.result, "succeeded", JSON.stringify(outcome));
});

check("neither permission event carries a durable sequence, and an answer names the ask by its id", () => {
  assert(permission.length > 0);
  for (const event of permission) assert.equal(event.sequence, null);
  const asked = new Set(permission.filter((event) => event.event === "permission.asked").map((event) => event.requestID));
  for (const event of permission) assert(asked.has(event.requestID), event.requestID);
});
check("a tool's ask names its `source`; one a client opens over HTTP does not, and waits with no turn", () => {
  for (const event of permission.filter((item) => item.event === "permission.asked")) {
    assert.equal(event.sourceKeys !== null, event.sessionID !== known.idle, event.requestID);
  }
  assert.deepEqual([openIn("idle-asked", "idle").active, openIn("idle-asked", "idle").asks.length], [false, 1]);
});
check("an ask answered `once` or `always` lets its turn go on", () => {
  assert.deepEqual(story("once"), ["execution.started", "permission.asked", "permission.replied once", "execution.succeeded"]);
  assert.deepEqual(story("always"), ["execution.started", "permission.asked", "permission.replied always", "execution.succeeded"]);
});
check("an `always` answers the session's other asks of its kind too", () => {
  assert.deepEqual(story("twoalways"), ["execution.started", "permission.asked", "permission.asked", "permission.replied always", "permission.replied always", "execution.succeeded"]);
});
check("a rejection interrupts the execution, and answers no other ask the session has open", () => {
  assert.deepEqual(story("reject"), ["execution.started", "permission.asked", "permission.replied reject", "execution.interrupted"]);
  assert.deepEqual(story("tworeject"), ["execution.started", "permission.asked", "permission.asked", "permission.replied reject", "execution.interrupted"]);
});
check("an interruption ends an open ask with no answer published, and so does a deletion", () => {
  assert.deepEqual(story("interrupt").slice(0, 3), ["execution.started", "permission.asked", "execution.interrupted"]);
  assert.deepEqual(openIn("interrupt-ended", "interrupt").asks, []);
  assert.deepEqual(story("delete"), ["execution.started", "permission.asked", "execution.interrupted", "deleted"]);
});
check("a prompt sent over an open ask starts no execution and leaves it open", () => {
  const until = eventsOf("over").findIndex((event) => event.event === "permission.replied");
  assert.deepEqual(story("over").slice(0, until), ["execution.started", "permission.asked"]);
  assert.equal(openIn("over-prompted", "over").asks.length, 1);
});
check("a Sub-agent's ask outlives its root's turn, ended or interrupted, and ends with its own", () => {
  for (const [label, root] of [["kid-root-ended", "kid"], ["kidstop-root-interrupted", "kidstop"]]) {
    assert.deepEqual([openIn(label, root).active, openIn(label, root).asks.length], [false, 0], label);
    assert.deepEqual([openIn(label, `${root}-child`).active, openIn(label, `${root}-child`).asks.length], [true, 1], label);
  }
  assert.deepEqual(story("kidstop-child"), ["execution.started", "permission.asked", "execution.interrupted"]);
  assert.deepEqual(openIn("kidstop-child-interrupted", "kidstop-child").asks, []);
});
check("a question is a form: it publishes no permission event", () => {
  assert(!story("question").some((event) => event.startsWith("permission.")));
  assert.deepEqual(story("question").filter((event) => event.startsWith("form.")), ["form.created", "form.replied", "form.created", "form.cancelled"]);
});
// The plugins go down with their location or service, so an instance may miss a
// cancellation, and every instance may; one that is heard is a rejection.
const cancelled = (names) => {
  const heard = names.map((name) => story(name).slice(0, 3)).filter((events) => events[2]?.startsWith("permission.replied"));
  assert(heard.length > 0, `a cancellation of ${names} was heard`);
  for (const events of heard) assert.deepEqual(events, ["execution.started", "permission.asked", "permission.replied reject"]);
};
check("a reload cancels every open ask, and the turns go on without them", () => {
  cancelled(RELOADS.flatMap((round) => [round, `${round}-child`]));
  for (const round of RELOADS) {
    assert.equal(labelled("reload", round).status, 0);
    for (const name of [round, `${round}-child`]) {
      assert.deepEqual([openIn(`${round}-asked`, name).asks.length, openIn(`${round}-reloaded`, name).asks.length], [1, 0], name);
      assert.equal(openIn(`${round}-reloaded`, name).active, true, name);
    }
  }
});
check("a restarted service resumes the turns with none of their asks open", () => {
  for (const round of RESTARTS) {
    for (const name of [round, `${round}-child`]) {
      assert.deepEqual([openIn(`${round}-asked`, name).asks.length, openIn(`${round}-resumed`, name).asks.length], [1, 0], name);
    }
    assert.equal(openIn(`${round}-resumed`, round).active, true);
  }
  cancelled(["stop", "stop-child"]);
  // Killed, it publishes no answer; the ask's only later event is the next ask.
  assert.deepEqual(story("kill").slice(0, 3), ["execution.started", "permission.asked", "permission.asked"]);
});

check("Dashpot reads `asking` from an ask to its answer, and what the turn is doing after it", () => {
  reads({ "once-asked": "asking", "once-replied": "running", "once-ended": "waiting", "reject-asked": "asking", "reject-ended": "waiting",
    "always-asked": "asking", "always-replied": "running", "always-ended": "waiting", "over-prompted": "asking", "over-ended": "waiting" });
});
check("Dashpot reads two asks as one, until both are over", () => {
  reads({ "two-asked": "asking", "two-one-left": "asking", "two-replied": "running", "two-ended": "waiting", "tworeject-asked": "asking", "tworeject-ended": "waiting",
    "twoalways-asked": "asking", "twoalways-replied": "running", "twoalways-ended": "waiting" });
});
check("Dashpot ends an ask no answer came for at its session's own boundary", () => {
  reads({ "interrupt-asked": "asking", "interrupt-ended": "waiting", "interrupt-again": "running", "delete-asked": "asking", "delete-deleted": null });
});
check("Dashpot shows a Sub-agent's ask on its root, past the root's own turn, until the Sub-agent's is over", () => {
  reads({ "kid-root-working": "asking", "kid-root-ended": "asking", "kid-replied": "running", "kid-ended": "waiting",
    "kidstop-root-interrupted": "asking", "kidstop-ended": "waiting", "both-asked": "asking", "both-child-left": "asking", "both-replied": "running", "both-ended": "waiting" });
  assert.notEqual(shown("kidstop-child-interrupted", "kidstop"), "asking");
  assert.deepEqual(labelled("observation", "both-asked").hooks.both.asks.toSorted((first, second) => (first.agent ?? "").localeCompare(second.agent ?? "")),
    [{ id: opened("both")[0], agent: null }, { id: opened("both-child")[0], agent: "both-child" }]);
});
check("Dashpot reads a question, and an ask no tool made, as it did before", () => {
  reads({ "question-answered-asked": "running", "question-cancelled-asked": "running", "question-ended": "waiting", "idle-asked": "waiting" });
});
for (const round of ROUNDS) {
  const after = RELOADS.includes(round) ? `${round}-reloaded` : `${round}-resumed`;
  check(`${round}: Dashpot shows both asks before, and neither once ${RELOADS.includes(round) ? "the plugins are set up again" : "the service is back"}`, () => {
    for (const name of [round, `${round}-parent`]) assert.equal(shown(`${round}-asked`, name), "asking", name);
    assert.equal(shown(after, round), "running");
    assert.notEqual(shown(after, `${round}-parent`), "asking");
    assert.deepEqual(labelled("observation", after).hooks[round].asks, []);
    assert.equal(shown(`${round}-ended`, round), "waiting");
  });
}
for (const round of RESTARTS) check(`${round}: Dashpot reads the resumed turn's next ask as asking`, () => {
  assert.equal(shown(`${round}-asked-again`, round), "asking");
});
console.log(`All ${checked} checks pass over ${records.length} records.`);
