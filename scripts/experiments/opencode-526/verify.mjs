// Verifier for the Issue #526 OpenCode trace: checks what a restart of
// OpenCode 2.6.7's shared service does to the turns it cuts off, what a plugin
// can ask of the restarted service, and what Dashpot shows and binds, before
// and after the catch-up at plugin load (ADR 0218).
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
const ran = (label) => one("command", (record) => record.label === label && record.phase === "end", `command ${label}`).dashpot;

const environment = one("environment");
const digest = (file) => existsSync(file) ? createHash("sha256").update(readFileSync(file)).digest("hex") : null;
for (const [name, recorded] of Object.entries(environment.sourceSHA256)) {
  const own = !name.startsWith("src/");
  if (digest(own ? path.join(here, name) : path.join(checkout, name)) === recorded) continue;
  assert(!strict && (!own || ["run.mjs", "verify.mjs"].includes(name)), `${name} differs from the run's`);
  console.log(`note - ${own ? "runner or verifier" : name} changed since this trace was recorded`);
}

const known = one("known").sessions;
const name = (id) => Object.keys(known).find((key) => known[key] === id) ?? id;
const ROUNDS = ["before", "after", "killed"];
const CUT = ["b", "h", "p", "child"];
const scenario = (round) => one("scenario", (record) => record.name === round, `scenario ${round}`);
const runOf = (label, round, letter) => labelled("observation", label).runs.find((run) => run.issue === scenario(round).issues[letter]);
const restart = (round) => labelled("service.start", `${round}-restarted`);
// The first instance each location sets up in the restarted service.
const firstListings = (round) => {
  const from = restart(round);
  const found = {};
  for (const listing of kind("probe", (record) => record.type === "listing" && record.pid === from.pid)) {
    if (!found[listing.location] || listing.setupAt < found[listing.location].setupAt) found[listing.location] = listing;
  }
  return Object.values(found);
};
const listed = (round) => Object.fromEntries(firstListings(round).flatMap((listing) => listing.sessions.map((session) => [name(session.id), { ...session, setupAt: listing.setupAt }])));
const events = (round, letter) => kind("probe", (record) => record.type === "event" && record.pid === restart(round).pid && name(record.sessionID) === `${round}-${letter}`)
  .toSorted((first, second) => first.created - second.created);
// The helper's outcomes for one session from the restart to the fresh prompt.
const published = (round, letter) => {
  const until = one("command", (record) => record.label === `${round}-b-fresh-start` && record.phase === "start").startedAt - 1000;
  return labelled("outcomes", round).outcomes.filter((outcome) => outcome.session === `${round}-${letter}` && outcome.time >= restart(round).startedAt && outcome.time < until);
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
  assert.equal(started.length, 5);
  for (const service of started) assert.deepEqual(service.isolated, { environment: true, executable: true, port: true });
  for (const stop of kind("service.stop")) assert(started.some((service) => service.pid === stop.pid));
});

for (const round of ROUNDS) {
  check(`${round}: B, H, P and P's Sub-agent were running when the service stopped, and I and E were not`, () => {
    const { sessions } = labelled("sessions", `${round}-working`);
    for (const letter of CUT) assert.equal(sessions[`${round}-${letter}`].active, true, letter);
    for (const letter of ["i", "e"]) assert.equal(sessions[`${round}-${letter}`].active, false, letter);
    assert.equal(sessions[`${round}-h`].asks, 1);
    for (const letter of ["b", "h", "p"]) assert.equal(runOf(`${round}-working`, round, letter).state, "running");
  });
  check(`${round}: the restarted service began every cut-off turn again before it set up any plugin, so no plugin received a start`, () => {
    const setUp = Math.min(...firstListings(round).map((listing) => listing.setupAt));
    for (const letter of CUT) {
      const { busy } = listed(round)[`${round}-${letter}`];
      assert(busy > restart(round).startedAt && busy < setUp, letter);
      assert(!events(round, letter).some((event) => event.event === "session.execution.started" && event.created === busy), letter);
    }
    for (const letter of ["i", "e"]) assert(listed(round)[`${round}-${letter}`].busy < restart(round).startedAt, letter);
  });
  check(`${round}: a plugin can tell the running sessions: their latest start follows their latest end, and \`wait\` is pending for them alone`, () => {
    const sessions = listed(round);
    const running = (session) => session.busy !== null && session.busy > (session.idle ?? -1);
    for (const [key, session] of Object.entries(sessions)) {
      // P's resumed turn is short, and can end while the probe asks.
      if (key === `${round}-p`) continue;
      assert.deepEqual([running(session), session.wait], ["b", "h", "child"].some((letter) => key === `${round}-${letter}`) ? [true, "pending"] : [false, "resolved"], key);
    }
    assert(firstListings(round).every((listing) => !listing.sessionKeys.includes("active")), "no `ctx.session` method lists the running sessions");
  });
  check(`${round}: a listed session's \`busy\` is the time its start event was created`, () => {
    const start = kind("probe", (record) => record.type === "event" && record.event === "session.execution.started" && name(record.sessionID) === `${round}-e`)[0];
    assert.equal(listed(round)[`${round}-e`].busy, start.created);
  });
  check(`${round}: each cut-off turn goes on with the restart's message, its running tool reported interrupted`, () => {
    for (const [letter, label, step] of [["b", "b-long", 1], ["p", "p-long", 2], ["child", "child", 1]]) {
      const resumed = one("model.request", (record) => record.label === `${round}-${label}` && record.step === step, `${letter}'s resumed request`);
      assert.match(resumed.appended[0], /The server restarted while you were working/, letter);
      assert.match(resumed.results[0], /Tool execution interrupted/, letter);
    }
  });
  check(`${round}: H's resumed turn goes on with its permission ask cancelled and none waiting`, () => {
    const resumed = one("model.request", (record) => record.label === `${round}-h-ask` && record.step === 2, "H's resumed request");
    assert.match(resumed.appended[0], /The server restarted while you were working/);
    assert.match(resumed.results[0], round === "killed" ? /Tool execution interrupted: read/ : /Permission request cancelled/);
    const now = labelled("sessions", `${round}-resumed`).sessions[`${round}-h`];
    assert.deepEqual([now.active, now.asks], [true, 0]);
  });
  check(`${round}: the sessions idle at the restart are published nothing`, () => {
    for (const letter of ["i", "e"]) assert.deepEqual(published(round, letter), [], letter);
  });
  check(`${round}: a fresh prompt's \`work start\` binds the Issue to the restarted service`, () => {
    assert.equal(ran(`${round}-b-fresh-start`).status, 0);
    const run = runOf(`${round}-fresh`, round, "b");
    assert.deepEqual([run.session, run.orphaned], [`opencode pid ${restart(round).pid}`, false]);
  });
}

check("before: B's resumed turn reads unknown and orphaned, and its `work start` is refused as stale", () => {
  const run = runOf("before-resumed", "before", "b");
  assert.deepEqual([run.state, run.orphaned], ["unknown", true]);
  const refused = ran("before-b-resumed-start");
  assert.equal(refused.status, 2);
  assert.match(refused.stderr, /is stale \(whose process is gone\); it identifies no running session/);
  assert.deepEqual(published("before", "b").map((outcome) => outcome.event), ["Stop"]);
});
for (const round of ["after", "killed"]) {
  const { pid } = restart(round);
  check(`${round}: B's and H's resumed turns read running on the restarted service`, () => {
    const { hooks } = labelled("observation", `${round}-resumed`);
    for (const letter of ["b", "h"]) assert.deepEqual([hooks[`${round}-${letter}`].state, hooks[`${round}-${letter}`].pid, hooks[`${round}-${letter}`].unobservable], ["running", pid, null], letter);
  });
  check(`${round}: the catch-up alone continues no Agent Run: H's, which runs no \`work start\`, stays orphaned`, () => {
    assert.equal(runOf(`${round}-resumed`, round, "h").orphaned, true);
  });
  check(`${round}: B's resumed turn's first command starts after its catch-up`, () => {
    const caughtUp = published(round, "b")[0];
    const first = kind("command", (record) => record.phase === "start" && record.env.OPENCODE_SESSION_ID === known[`${round}-b`] && record.startedAt > restart(round).startedAt)[0];
    assert.equal(first.label, `${round}-b-resumed-start`);
    assert(caughtUp.time <= first.startedAt);
  });
  check(`${round}: B's resumed turn's \`work start\` exits 0 and keeps its run`, () => {
    const started = ran(`${round}-b-resumed-start`);
    assert.equal(started.status, 0);
    assert.match(started.stdout, new RegExp(`^already working on ${scenario(round).issues.b}; run restarted`));
    const run = runOf(`${round}-bound`, round, "b");
    assert.deepEqual([run.state, run.orphaned], ["running", false]);
  });
  check(`${round}: each running root is caught up once, and its end published after it, across a reload`, () => {
    for (const letter of ["b", "h"]) assert.deepEqual(published(round, letter).map((outcome) => [outcome.kind, outcome.event]),
      [["hook:opencode:busy", "UserPromptSubmit"], ["hook:opencode:event", "Stop"]], letter);
    assert(published(round, "p").filter((outcome) => outcome.kind === "hook:opencode:busy").length <= 1);
    assert.equal(labelled("reload", round).status, 0);
  });
  check(`${round}: P, whose resumed turn ended while its Sub-agent ran on, reads waiting, not running`, () => {
    const hook = labelled("observation", `${round}-resumed`).hooks[`${round}-p`];
    assert.deepEqual([hook.state, hook.pid], ["waiting", pid]);
  });
  check(`${round}: every session's end is shown`, () => {
    const { hooks } = labelled("observation", `${round}-ended`);
    for (const letter of ["b", "h", "p"]) assert.equal(hooks[`${round}-${letter}`].state, "waiting", letter);
  });
}
check("no helper run failed", () => {
  for (const round of ROUNDS) for (const outcome of labelled("outcomes", round).outcomes) assert.equal(outcome.result, "succeeded", JSON.stringify(outcome));
});
console.log(`All ${checked} checks pass over ${records.length} records.`);
