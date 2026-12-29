// Independent verifier for the Issue #531 asking trace: what Dashpot kept and
// showed of each session, set against when a prompt's hook ran, when the answer
// was typed and when the approved command began. It reads the trace without
// importing the runner.
//
//   node verify.mjs <trace.jsonl> [--strict]
//
// A source changed since the run is listed; --strict fails on one.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const checkout = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const [tracePath] = process.argv.slice(2).filter((argument) => !argument.startsWith("--"));
const strict = process.argv.includes("--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind, predicate = () => true) => records.filter((record) => record.kind === kind && predicate(record));
const one = (kind, predicate = () => true) => {
  const found = of(kind, predicate);
  assert.equal(found.length, 1, `exactly one ${kind} record, not ${found.length}`);
  return found[0];
};
const checks = [];
const check = (claim, test) => { try { test(); } catch (error) { error.message = `${claim}: ${error.message}`; throw error; } checks.push(claim); };

const environment = records[0];
assert.equal(environment.kind, "environment");
const changed = Object.entries(environment.sourceSHA256)
  .filter(([file, digest]) => !existsSync(path.join(checkout, file)) || createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex") !== digest)
  .map(([file]) => file);
for (const file of changed) console.log(`changed since the run: ${file}`);
if (strict) assert.deepEqual(changed, [], "every source is the one the run recorded");

const session = (scenario) => one("session", (record) => record.scenario === scenario);
const command = (name) => one("command", (record) => record.name === name);
const shown = (record) => Object.fromEntries(record.observed.map(({ moment, exit, rows }) => {
  assert.equal(exit, 0, moment);
  assert(rows.length <= 1, `${moment}: at most one row`);
  for (const row of rows) assert.equal(row.askedAt !== null, row.state === "asking", `${moment}: askedAt`);
  return [moment, rows[0]?.state ?? "not live"];
}));
const asking = (entry) => Boolean(entry.record?.asks.length);
const opened = (record) => record.kept.filter((entry, index) => asking(entry) && !asking(record.kept[index - 1] ?? {}));
const closed = (record) => record.kept.filter((entry, index) => !asking(entry) && asking(record.kept[index - 1] ?? {}));
const reports = (record) => record.helperRuns.filter((event) => event.startsWith("Permission"));
const pairs = (count) => Array(count).fill(["PermissionAsked", "PermissionReplied"]).flat();
const range = (values, low, high, what) => { for (const value of values) assert(value >= low && value <= high, `${what}: ${value} ms is not within ${low} to ${high}`); };

check("The run finished on Claude Code 2.1.358 with the updater off, and left no process running", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert(environment.flags.includes("DISABLE_AUTOUPDATER"));
  assert.deepEqual([...of("part.failed"), ...of("server.error")], []);
  one("complete");
  assert.equal(one("cleanup.remaining").count, 0);
});

check("`dashpot integrate claude-code` installed the mod, and Claude Code listed it as loaded from the user's skills directory", () => {
  const installed = command("integrate");
  assert.equal(installed.exit, 0);
  assert(installed.lines.some((line) => line.startsWith("installed the Claude Code mod in $ROOT/configuration/skills/dashpot-mod")));
  const listed = command("plugin list").lines.join("\n");
  assert.match(listed, /dashpot-mod@skills-dir\s+Version: \S+\s+Scope: user\s+Path: \$ROOT\/configuration\/skills\/dashpot-mod\s+Status: ✔ loaded/);
});

check("The main session's prompt read asking while open; allowed it read running while its command still ran, and denied or left with Esc it read waiting", () => {
  for (const [how, next] of [["allowed", "running"], ["denied", "waiting"], ["escaped", "waiting"]]) {
    const record = session(`main-${how}`);
    assert(record.asks[0].drawn, how);
    assert.deepEqual(shown(record), { before: "waiting", [`${how} open`]: "asking", [`${how} answered`]: next, after: "waiting" });
    assert.deepEqual(reports(record), pairs(1), how);
    assert.equal(record.asks[0].startedAt !== null, how === "allowed");
  }
  const allowed = session("main-allowed");
  assert(allowed.kept.find((entry) => entry.record?.event === "Stop").at - closed(allowed)[0].at > 5000);
});

const SINGLE = ["main-allowed", "main-denied", "main-escaped", "child-idle", "child-across", "moved", "background", "default-directory"];
check("A prompt was kept 1 to 3 s after its hook ran, and dropped within 3 s of its answer", () => {
  const opening = [];
  const closing = [];
  for (const record of SINGLE.map(session)) {
    const [ask] = record.asks;
    assert.deepEqual([opened(record).length, closed(record).length], [1, 1], record.scenario);
    opening.push(opened(record)[0].at - ask.hookAt);
    closing.push(closed(record)[0].at - ask.answeredAt);
  }
  const several = session("several");
  several.asks.forEach((ask, index) => { opening.push(opened(several)[index].at - ask.hookAt); closing.push(closed(several)[index].at - ask.answeredAt); });
  assert.equal(opening.length, 11);
  range(opening, 1000, 3000, "kept");
  range(closing, 0, 3000, "dropped");
  const spread = (values) => { const sorted = values.toSorted((a, b) => a - b); return `${sorted[0]} to ${sorted.at(-1)} ms, median ${sorted[sorted.length >> 1]}`; };
  console.log(`kept after ${spread(opening)}; dropped after ${spread(closing)}`);
});

check("The helper found the session's own Host Process, the one its hooks found", () => {
  for (const record of of("session")) for (const entry of record.kept.filter(asking)) if (record.scenario !== "ended-SIGKILL") assert.equal(entry.record.pid, record.pid, record.scenario);
});

check("A background sub-agent's prompt read asking with the main turn over and past that turn's Stop, and started no turn of the main session", () => {
  for (const [scenario, mark] of [["child-idle", "idle"], ["child-across", "over"]]) {
    const record = session(scenario);
    assert(record.asks[0].agent, scenario);
    assert.deepEqual(shown(record), { [`${mark} open`]: "asking", [`${mark} answered`]: "running", after: "waiting" });
    assert.deepEqual(reports(record), pairs(1));
  }
  for (const entry of session("child-idle").kept.filter(asking)) assert.equal(entry.record.turn, false);
  const stopped = session("child-across").kept.find((entry) => entry.record?.event === "Stop");
  assert(asking(stopped) && stopped.record.turn === false);
});

check("With the main session's prompt and a sub-agent's open at once, answering one left it asking, and answering both did not", () => {
  const record = session("child-both");
  assert.deepEqual(shown(record), { "both open": "asking", "first answered": "asking", "second answered": "running", after: "waiting" });
  assert.deepEqual(reports(record), pairs(1));
  assert.deepEqual(record.asks.filter((ask) => ask.startedAt).map((ask) => Boolean(ask.agent)).sort(), [false, true]);
});

check("Three prompts that a PermissionRequest hook allowed, and a turn with none, cost no report", () => {
  const byHook = session("hook-allowed");
  assert.deepEqual(byHook.ran, [true, true, true]);
  for (const record of [byHook, session("steady")]) {
    assert.deepEqual(reports(record), []);
    assert(!record.kept.some(asking));
  }
  assert.equal(shown(session("steady")).working, "running");
});

check("Three prompts in a row were three asks, each read asking", () => {
  const record = session("several");
  assert.deepEqual(reports(record), pairs(3));
  for (const n of [1, 2, 3]) assert.equal(shown(record)[`row-${n} open`], "asking");
  assert.equal(shown(record).after, "waiting");
});

check("After a shell `cd` the session read asking at its place", () => {
  const record = session("moved");
  assert.deepEqual([shown(record)["below open"], shown(record).after], ["asking", "waiting"]);
  assert(record.kept.at(-1).record.cwd.endsWith("/nested"));
});

check("Entering a linked Worktree asked, and read asking; a prompt after it read asking there, and no report took the session back", () => {
  const record = session("entered");
  assert.deepEqual([shown(record)["entering open"], shown(record)["linked open"], shown(record).after], ["asking", "asking", "waiting"]);
  assert.deepEqual(reports(record), pairs(2));
  const entered = record.kept.findIndex((entry) => entry.record?.cwd === "$ROOT/linked");
  assert(entered > 0);
  assert(record.kept.slice(entered).every((entry) => entry.record?.cwd === "$ROOT/linked"));
});

check("Killed with a prompt open, a session was no longer live, and read waiting once resumed; SIGTERM ended it", () => {
  const killed = session("ended-SIGKILL");
  assert.deepEqual(shown(killed), { open: "asking", ended: "not live", resumed: "waiting" });
  assert.deepEqual(shown(session("ended-SIGTERM")), { open: "asking", ended: "not live" });
  assert.equal(session("ended-SIGTERM").kept.at(-1).record, null);
});

check("A `--bg` session answered through attach, and one in Claude Code's default directory, read asking until answered", () => {
  for (const [scenario, mark] of [["background", "bg"], ["default-directory", "default"]]) {
    const record = session(scenario);
    assert.deepEqual([shown(record)[`${mark} open`], shown(record)[`${mark} answered`]], ["asking", "running"], scenario);
    assert.deepEqual(reports(record), pairs(1));
  }
  assert(command("integrate default").lines.some((line) => line.startsWith("installed the Claude Code mod in $ROOT/home/.claude/skills/dashpot-mod")));
});

check("With the mod turned off, or its helper gone, the prompt read running, was answered and its command ran, and --status said why", () => {
  for (const [scenario, mark] of [["disabled", "off"], ["helper-gone", "gone"]]) {
    const record = session(scenario);
    assert.deepEqual(shown(record), { [`${mark} open`]: "running", [`${mark} answered`]: "running", after: "waiting" });
    assert(record.asks[0].drawn && record.asks[0].startedAt - record.asks[0].answeredAt < 1000, scenario);
    assert.deepEqual([reports(record), record.screen], [[], []], scenario);
  }
  const said = (name, text) => command(name).lines.some((line) => line.startsWith(text));
  assert(!command("status").lines.some((line) => /warning|missing/.test(line)));
  assert(said("status disabled", "warning: the mod is turned off in $ROOT/configuration/settings.json"));
  assert(said("status helper gone", "hook publisher missing at $INSTALL/bin/dashpot-claude-code-hook-gone"));
  assert(said("repair", "updated the Claude Code mod in"));
  assert(!command("status repaired").lines.some((line) => /warning|missing/.test(line)));
});

check("`dashpot integrate claude-code --remove` took the mod away, and Claude Code no longer listed it", () => {
  assert(command("remove").lines.includes("removed the Claude Code mod $ROOT/configuration/skills/dashpot-mod"));
  assert(!command("plugin list removed").lines.join("\n").includes("dashpot-mod"));
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims against ${records.length} records.`);
