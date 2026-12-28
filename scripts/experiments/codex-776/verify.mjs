// Independent verifier for the Codex 776 status line trace. Checks what the
// status line reader and the #770 title hook answered against what the runner
// had made each pane show, without importing the runner or the prototype.
//
//   node verify.mjs <trace.jsonl> [--strict] [--summary]
//
// --summary prints the ranges and counts it computes, and checks nothing.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const flags = process.argv.slice(2).filter((argument) => argument.startsWith("--"));
const strict = flags.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => !argument.startsWith("--"));
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind) => records.filter((record) => record.kind === kind);
const checks = [];
const check = (claim, test) => { test(); checks.push(claim); };
const sum = (values) => values.reduce((total, value) => total + value, 0);
const unique = (values) => [...new Set(values)].sort();

// ---- What the samples of a pane that changes hands say.
//
// Times count from the first sample that has the kept client in front. The
// true start of the gap is up to one sample earlier, and its end is up to one
// sample before the end of the last sample that read the wrong id.
const inFront = (record) => record.spans.filter((span) => span.client !== null && span.client !== record.dead);
const handover = (record) => {
  const front = inFront(record);
  const start = front[0].from;
  const until = (spans) => spans.length ? Math.round(spans.at(-1).to - start) : 0;
  return {
    wrong: until(front.filter((span) => span.strict === "dead")),
    laxWrong: until(front.filter((span) => span.lax === "dead")),
    right: Math.round(front.find((span) => span.strict === "kept").from - start),
    other: front.some((span) => span.strict !== null && !["dead", "kept"].includes(span.strict)),
    back: front.some((span, index) => span.strict === "dead" && front.slice(0, index).some((earlier) => earlier.strict === "kept")),
  };
};
const range = (values) => [Math.min(...values), Math.max(...values)];
const WAYS = ["silent-start", "silent-start-inline", "silent-resume", "silent-resume-inline", "silent-resume-kept-inline", "silent-resume-dead-inline", "shell-start", "shell-fg-killed", "shell-fg-killed-draft", "shell-fg-inline", "shell-fg-suspended"];
const passes = (way, condition) => of("pass").filter((record) => record.way === way && record.condition === condition).map(handover);
const gapTable = () => Object.fromEntries(["idle", "loaded", "starved", "held"].flatMap((condition) => WAYS.flatMap((way) => {
  const found = passes(way, condition);
  return found.length ? [[`${way} ${condition}`, { runs: found.length, wrong: range(found.map((pass) => pass.wrong)), laxWrong: range(found.map((pass) => pass.laxWrong)), right: range(found.map((pass) => pass.right)) }]] : [];
})));
const askedTable = () => {
  const table = {};
  for (const record of of("asked")) {
    const key = `${record.way} ${record.condition} ${record.options.join(" ") || "one read"}`;
    table[key] ??= { right: 0, wrong: 0, refused: 0 };
    table[key][record.status.thread === "kept" ? "right" : record.status.thread === null ? "refused" : "wrong"]++;
  }
  return table;
};
const MODES = ["full-screen", "coloured", "inline"];
const WIDTHS = [140, 80, 60, 40];
// The percentage of samples that named the right pane, unrounded, per state,
// mode and width.
const stateTable = () => {
  const table = {};
  for (const record of of("state")) (table[record.state] ??= {})[`${record.mode} ${record.width}`] = 100 * record.right / record.samples;
  return table;
};
const hookTable = () => {
  const table = {};
  for (const record of of("hook-race")) {
    const row = table[`${record.way} ${record.wait}`] ??= { runs: 0, wrong: 0, statusRight: 0 };
    row.runs++;
    if (record.hook.dead === record.pane) row.wrong++;
    if (record.status.thread === "kept") row.statusRight++;
  }
  return table;
};
// How long the directory's name was read as the id, in each start that showed it.
const directoryTimes = () => of("startup-in-a-directory-named-as-an-id").flatMap(({ spans }) => spans.filter((span) => span.strict === "dead").map((span) => Math.round(span.to - span.from))).sort((a, b) => a - b);
if (flags.includes("--summary")) {
  console.log(JSON.stringify({ environment: records[0], gap: gapTable(), asked: askedTable(), hook: hookTable(), directory: directoryTimes(), sampleMs: range(of("pass").map((record) => record.medianMs)) }, null, 1));
  for (const [state, row] of Object.entries(stateTable())) console.log(state.padEnd(18), MODES.map((mode) => WIDTHS.map((width) => (row[`${mode} ${width}`]?.toFixed(2) ?? "-").padStart(7)).join("")).join(" |"));
  process.exit(0);
}

const environment = records[0];
assert.equal(environment.version, "codex-cli 0.180.0");
assert.equal(environment.tmux, "tmux 3.8a");
assert.equal(of("run.failed").length, 0);
assert(of("setup.failed").length <= 3, "few panes had to be made again");
assert.deepEqual(of("section").map((record) => record.name), ["cases", "states", "gaps", "hook", "forge", "config"]);
const [stopped] = of("stopped");
assert.equal(stopped.remaining, 0, "nothing of the fixture still runs");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
// A source changed since the run is reported, and fails only under --strict.
const digest = (file) => { try { return createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"); } catch { return null; } };
const drifted = Object.entries(environment.sourceSHA256).filter(([file, recorded]) => digest(file) !== recorded).map(([file]) => file);
if (drifted.length) console.log(`note - sources changed since the run: ${drifted.join(", ")}`);
assert(!(strict && drifted.length), `sources differ from the run's: ${drifted.join(", ")}`);

// ---- The cases the #770 spike measured.
const snapshots = of("snapshot");
const at = (step) => { const found = snapshots.filter((record) => record.step === step); assert.equal(found.length, 1, step); return found[0]; };
const says = (step, pane) => at(step).status[pane];
const panesOf = (step, thread) => Object.entries(at(step).shows).filter(([, shown]) => shown === thread).map(([pane]) => pane);
// A right pane that a snapshot did not name, by step.
const missed = Object.fromEntries(snapshots.flatMap((record) => {
  const panes = Object.entries(record.shows).filter(([name, shown]) => name !== "default" && shown && panesOf(record.step, shown).length === 1 && record.named[shown] !== name);
  return panes.length ? [[record.step, panes.map(([name]) => name).join()]] : [];
}));

check("in no settled case does the status line name a pane that shows something else", () => {
  assert(snapshots.length > 30);
  for (const { step, shows, status, named } of snapshots) {
    for (const [pane, said] of Object.entries(status)) {
      if (shows[pane]) assert([shows[pane], null].includes(said.thread), `${step} ${pane}`);
      else assert([undefined, null, "unlisted"].includes(said.thread), `${step} ${pane}: ${said.thread}`);
    }
    for (const [thread, pane] of Object.entries(named)) if (pane) assert.equal(shows[pane], thread, `${step} ${thread}`);
  }
});
check("it refuses a right pane at an approval prompt, the docked overview and a split side conversation, and in no other case", () => {
  assert.deepEqual(missed, { "approval-prompt": "one", "agents-overview-docked": "two", "side-split": "two" });
});
check("while /new asks its question that pane is refused, so another on the same conversation is named", () => {
  assert.deepEqual(panesOf("new-question", "alpha").sort(), ["one", "three"]);
  assert.equal(says("new-question", "three").thread, null);
  assert.equal(at("new-question").named.alpha, "one");
});
check("two terminals on one conversation name neither, and a full-screen overview, a picker and a stopped client name none", () => {
  assert.deepEqual(panesOf("same-conversation-twice", "alpha").sort(), ["one", "three"]);
  assert.equal(at("same-conversation-twice").named.alpha, null);
  for (const pane of ["one", "three"]) assert.equal(says("same-conversation-twice", pane).thread, "alpha");
  for (const [step, pane] of [["agents-overview-full", "two"], ["picker-after-kill", "one"], ["suspended", "two"], ["exited", "three"], ["killed", "one"], ["terminated", "one"]]) assert.equal(says(step, pane).thread, null, step);
});
check("a client with no stored conversation, or a side conversation alone, shows an id of its own", () => {
  for (const [step, pane] of [["before-first-prompt", "one"], ["new-before-first-prompt", "three"], ["restarted-after-kill", "one"], ["side-alone", "two"]]) assert.equal(says(step, pane).thread, "unlisted", step);
});
check("a running client does not take up a changed setting", () => {
  for (const step of ["not-configured", "setting-added-while-running"]) assert.equal(says(step, "default").thread, null, step);
  assert(snapshots.every((record) => record.status.default.thread === null));
});
check("the status line and #770's hook name these panes, as the document's table compares them", () => {
  // Step, conversation, the pane the status line names, the pane the hook names.
  for (const [step, thread, status, hook] of [
    ["one-terminal", "alpha", "one", "one"], ["two-terminals", "beta", "two", "two"], ["working", "alpha", "one", "one"],
    ["switched-to-new", "gamma", "three", "three"], ["switched-by-resume", "beta", null, null],
    ["picked-after-kill", "gamma", "one", "one"], ["same-conversation-twice", "alpha", null, null],
    ["approval-prompt", "alpha", null, "one"], ["agents-overview-docked", "beta", null, "two"], ["agents-overview-full", "beta", null, "two"],
    ["side-split", "beta", null, null], ["side-alone", "beta", null, null],
    ["suspended", "beta", null, null], ["resumed-to-foreground", "beta", "two", "two"], ["exited", "gamma", null, null], ["killed", "alpha", null, null], ["terminated", "gamma", null, null], ["picker-after-kill", "alpha", null, null],
    ["opened-from-overview", "gamma", null, null], ["second-suspended-first-back", "first", "shared", null], ["second-back", "second", "shared", "shared"], ["second-killed-first-back", "first", "shared", null], ["second-killed-first-back", "second", null, null],
  ]) assert.deepEqual([at(step).named[thread], at(step).hook[thread]], [status, hook], `${step} ${thread}`);
  for (const [step, thread, panes] of [["switched-by-resume", "beta", "three,two"], ["opened-from-overview", "gamma", "three,two"]]) {
    assert.equal(panesOf(step, thread).sort().join(), panes, step);
    for (const pane of panesOf(step, thread)) assert.equal(says(step, pane).thread, thread, `${step} ${pane}`);
  }
});
check("#770's hook names the right pane or none in each of the same cases, but for the full-screen overview, where it names the pane that opened it", () => {
  for (const { step, shows, hook } of snapshots) for (const [thread, pane] of Object.entries(hook)) {
    if (pane && !(step === "agents-overview-full" && thread === "beta" && pane === "two")) assert.equal(shows[pane], thread, `${step} ${thread}`);
  }
  assert.equal(at("agents-overview-full").hook.beta, "two");
  for (const [step, thread, pane] of [["approval-prompt", "alpha", "one"], ["agents-overview-docked", "beta", "two"], ["new-question", "alpha", null]]) assert.equal(at(step).hook[thread], pane, step);
});

// ---- How often a right pane is refused.
const states = of("state");
const share = (state, mode, width) => stateTable()[state][`${mode} ${width}`];
check("no state of a composer, in any mode or width, gives a wrong id", () => {
  assert.equal(states.length, 17 * 4 * 3 - 4, "every state but browsing, in every mode, at every width");
  assert(states.every((record) => record.wrong === 0 && record.samples > 50));
});
check("typing, working, the menus, shortcut help and copy mode read right in every sample, in every mode and width", () => {
  for (const state of ["idle", "draft", "long-draft", "working", "working-draft", "slash-menu", "file-menu", "shortcut-help", "copy-mode"]) for (const mode of MODES) for (const width of WIDTHS) assert.equal(share(state, mode, width), 100, `${state} ${mode} ${width}`);
});
check("a streaming answer reads right in at least 98.5% of samples, least often in the two panes the document names", () => {
  const streaming = states.filter((record) => ["streaming", "streaming-draft"].includes(record.state)).sort((a, b) => a.right / a.samples - b.right / b.samples);
  assert.equal(streaming.length, 2 * 3 * 4);
  for (const { state, mode, width } of streaming) assert(share(state, mode, width) >= 98.5, `${state} ${mode} ${width}: ${share(state, mode, width)}`);
  assert.deepEqual(streaming.slice(0, 2).map(({ state, mode, width, right, samples }) => [state, mode, width, right, samples]), [["streaming-draft", "coloured", 40, 267, 271], ["streaming", "inline", 40, 542, 548]]);
});
check("where a state that reads right was missed, the cursor was outside the composer for that frame", () => {
  for (const record of states) if (record.right > 0) assert(record.reasons.every((reason) => reason === "the cursor is not in the composer"), `${record.state} ${record.mode} ${record.width}: ${record.reasons}`);
});
check("an approval prompt, history search, both pickers, browsing and the overview are always refused", () => {
  for (const state of ["approval", "history-search", "model-picker", "resume-picker", "browsing", "agents-overview"]) for (const record of states.filter((entry) => entry.state === state)) assert.equal(record.right, 0, `${state} ${record.mode} ${record.width}`);
});

// ---- The gap after a client is replaced.
// Runs, then the least and most ms: a wrong id by every check, a wrong id near
// the bottom of the screen, and until the right id.
const GAP = {
  "silent-start idle": [20, [273, 281], [286, 296], [458, 587]],
  "silent-start-inline idle": [8, [274, 279], [0, 0], [426, 450]],
  "silent-resume idle": [20, [17, 24], [17, 24], [17, 24]],
  "silent-resume-inline idle": [8, [5, 10], [5, 10], [5, 10]],
  "silent-resume-kept-inline idle": [8, [5, 9], [5, 9], [5, 10]],
  "silent-resume-dead-inline idle": [8, [8, 12], [0, 0], [19, 24]],
  "shell-start idle": [8, [0, 0], [284, 292], [449, 459]],
  "shell-fg-killed idle": [8, [0, 0], [0, 0], [18, 24]],
  "shell-fg-killed-draft idle": [8, [0, 0], [15, 24], [15, 25]],
  "shell-fg-inline idle": [8, [0, 0], [0, 0], [7, 13]],
  "shell-fg-suspended idle": [8, [0, 0], [0, 0], [19, 24]],
  "silent-start loaded": [10, [386, 429], [422, 477], [4670, 6746]],
  "silent-start-inline loaded": [5, [374, 461], [0, 0], [4836, 5502]],
  "silent-resume loaded": [10, [53, 94], [53, 94], [53, 94]],
  "silent-resume-inline loaded": [5, [24, 37], [24, 37], [24, 40]],
  "silent-resume-kept-inline loaded": [5, [22, 42], [22, 42], [23, 42]],
  "silent-resume-dead-inline loaded": [5, [21, 41], [0, 0], [52, 75]],
  "shell-start loaded": [5, [0, 0], [355, 397], [4310, 5984]],
  "shell-fg-killed loaded": [5, [0, 0], [0, 0], [54, 79]],
  "shell-fg-killed-draft loaded": [5, [0, 0], [60, 79], [60, 86]],
  "shell-fg-inline loaded": [5, [0, 0], [0, 0], [20, 43]],
  "shell-fg-suspended loaded": [5, [0, 0], [0, 0], [46, 61]],
  "silent-start starved": [5, [1065, 1529], [1221, 1757], [61052, 64280]],
  "silent-resume starved": [5, [310, 418], [310, 418], [310, 421]],
  "silent-resume held": [5, [1722, 4461], [1722, 4461], [1722, 4461]],
};
check("the ranges of the gap are those the document gives", () => assert.deepEqual(Object.fromEntries(Object.entries(gapTable()).map(([key, row]) => [key, [row.runs, row.wrong, row.laxWrong, row.right]])), GAP));
check("only the clients that take over a silent terminal leave a wrong id to read, and every one of them does", () => {
  for (const record of of("pass")) {
    const { wrong, other, back } = handover(record);
    assert.equal(wrong > 0, record.way.startsWith("silent"), `${record.way} ${record.condition} ${record.repetition}`);
    assert(!other && !back, "it is the dead client's id, and never after the right one");
  }
});
check("every takeover through a shell left no wrong id: 40 on an idle machine and 25 on a loaded one", () => {
  const shell = of("pass").filter((record) => record.way.startsWith("shell"));
  assert.deepEqual(["idle", "loaded"].map((condition) => shell.filter((record) => record.condition === condition).length), [40, 25]);
  assert.equal(shell.length, 65);
  assert(shell.every((record) => handover(record).wrong === 0));
});
check("each takeover was watched for about half a second after the right id was first read, and the wrong one did not come back", () => {
  for (const record of of("pass")) {
    const front = inFront(record);
    const watched = record.spans.at(-1).to - front.find((span) => span.strict === "kept").from;
    assert(watched >= 500 && watched < 600, String(watched));
    assert(!handover(record).back);
  }
});
check("no sample took over 30 ms, but for three starved starts, up to 145 ms", () => {
  const long = of("pass").filter((record) => record.longestMs > 30);
  assert.deepEqual(long.map((record) => `${record.way} ${record.condition}`), Array(3).fill("silent-start starved"));
  assert(long.every((record) => record.longestMs < 146));
});
check("a sample of a pane changing hands took a median of 2 to 8 ms", () => {
  for (const record of of("pass")) assert(record.medianMs > 2 && record.medianMs < 8, String(record.medianMs));
});
check("a client that changes conversation itself never shows an id without that conversation's prompt, but for a new conversation, which has none", () => {
  const changes = of("change");
  assert.deepEqual(unique(changes.map((record) => `${record.way} ${record.condition}`)), ["new idle", "new loaded", "picker idle", "picker loaded", "resume idle", "resume loaded"]);
  assert.equal(changes.length, 3 * (6 + 4));
  for (const { way, to, spans } of changes) {
    for (const span of spans) if (span.strict) assert.deepEqual(span.markers, span.strict === "unlisted" ? [] : [span.strict], `${way}: ${span.strict} over ${span.markers.join() || "no prompt"}`);
    // The old id is never read again once the new one is.
    const read = spans.map((span) => span.strict).filter(Boolean);
    assert.deepEqual(unique(read.slice(read.indexOf(to ?? "unlisted"))), [to ?? "unlisted"], way);
  }
});
// Right, wrong, refused.
const ASKED = {
  "silent-start idle one read": [0, 5, 0],
  "silent-start idle --reads 2 --gap 1 --age 5": [0, 0, 5],
  "silent-start idle --challenge": [0, 0, 5],
  "silent-resume idle one read": [5, 0, 0],
  "silent-resume idle --reads 2 --gap 1 --age 5": [5, 0, 0],
  "silent-resume idle --challenge": [5, 0, 0],
  "silent-start starved one read": [0, 5, 0],
  "silent-start starved --reads 2 --gap 1 --age 5": [0, 0, 5],
  "silent-start starved --challenge": [0, 0, 5],
  "silent-resume starved one read": [0, 5, 0],
  "silent-resume starved --reads 2 --gap 1 --age 5": [0, 0, 5],
  "silent-resume starved --challenge": [5, 0, 0],
  "silent-resume held one read": [0, 5, 0],
  "silent-resume held --reads 2 --gap 1 --age 5": [0, 4, 1],
  "silent-resume held --challenge": [4, 0, 1],
};
check("the prototype, asked just after the change, answers as the document's table says", () => assert.deepEqual(Object.fromEntries(Object.entries(askedTable()).map(([key, row]) => [key, [row.right, row.wrong, row.refused]])), ASKED));
check("the age check refused every new client, and the second read each stopped one that was refused", () => {
  const refused = of("asked").filter((record) => record.options.includes("--age") && record.status.thread === null).map((record) => `${record.way} ${record.condition}: ${record.status.reason}`);
  const times = (count, text) => Array(count).fill(text);
  assert.deepEqual(refused.sort(), [
    ...times(1, "silent-resume held: two reads disagree"), ...times(5, "silent-resume starved: two reads disagree"),
    ...times(5, "silent-start idle: the client has just started"), ...times(5, "silent-start starved: the client has just started"),
  ]);
});

// ---- The hook's own race.
const HOOK = {
  "silent-start 0": { runs: 3, wrong: 0, statusRight: 3 },
  "silent-resume 0": { runs: 5, wrong: 5, statusRight: 5 },
  "silent-resume 25": { runs: 5, wrong: 0, statusRight: 5 },
  "silent-resume 50": { runs: 5, wrong: 0, statusRight: 5 },
  "silent-resume 100": { runs: 5, wrong: 0, statusRight: 5 },
};
check("a client killed as its title changes can leave the hook naming the wrong pane, as the document's table says", () => {
  assert.deepEqual(hookTable(), HOOK);
  assert(Object.values(hookTable()).every((row) => row.statusRight === row.runs), "the status line is right in the same panes");
  for (const record of of("hook-race")) {
    // Wrong exactly when the hook recorded the next client as the writer.
    assert.equal(record.hook.dead === record.pane, record.titleNames === "dead" && record.recordedWriter === record.kept);
    // A new client wrote a title of its own, but the writer recorded was neither
    // client: it was the program that started both, in its own process group.
    if (record.way === "silent-start") {
      assert.equal(record.titleNames, "other");
      assert(![record.dead, record.kept, null].includes(record.recordedWriter));
    }
    if (record.wait > 0) assert.deepEqual([record.hook.dead, record.hook.kept], [null, null]);
    assert([null, record.pane].includes(record.hook.dead) && record.hook.kept !== record.pane === (record.hook.kept === null));
  }
});

// ---- Forgeries.
const forged = of("forged");
const outcome = (record) => record.status.thread ?? "none";
check("no text the person, the model or another program put in a pane made the status line reader name the other conversation", () => {
  assert.equal(forged.length, 4 + 2 * 6 + 3);
  assert.deepEqual(unique(forged.map((record) => record.how)), ["answer", "answer-as-markdown", "answer-while-browsing", "approval-command", "codex-exec", "draft", "editor", "program"]);
  for (const record of forged) assert([record.shows ?? "none", "none"].includes(outcome(record)), `${record.how}: ${outcome(record)}`);
});
check("each attempt is answered as the document's table says, by the locator and by the last id near the bottom", () => {
  const says = (how, test = () => true) => unique(forged.filter((record) => record.how === how && test(record)).map((record) => `${outcome(record)} ${record.lax.join()}`));
  for (const how of ["answer", "answer-as-markdown"]) assert.deepEqual(says(how), ["victim victim"], how);
  assert.deepEqual(says("answer-while-browsing"), ["none victim"]);
  assert.deepEqual(says("approval-command"), ["none "]);
  assert.deepEqual(says("draft", (record) => record.height >= 8), ["victim victim"]);
  for (const how of ["editor", "program"]) assert.deepEqual(says(how), ["none "], how);
  assert.deepEqual(says("codex-exec"), ["none dead"]);
});
check("the other id was on the screen of each attempt, but for panes too low to hold it", () => {
  const without = forged.filter((record) => !record.screen.join("\n").includes(record.target)).map((record) => `${record.how} ${record.mode} ${record.height}`);
  assert.deepEqual(without, ["draft rules 5", "draft rules 4", "draft coloured 4"]);
});
check("the last id near the bottom of the screen is fooled by a low pane's draft and by codex exec", () => {
  const fooled = forged.filter((record) => record.lax.includes("dead")).map((record) => record.how);
  assert.deepEqual(unique(fooled), ["codex-exec", "draft"]);
});
check("the screen alone is fooled by an editor and by a plain program; the look at the processes refuses both", () => {
  const parsed = forged.filter((record) => record.strict.includes("dead"));
  assert.deepEqual(parsed.map((record) => [record.how, record.status.reason]), [["editor", "the client gave its terminal to sleep"], ["program", "no Codex client in the foreground"]]);
});

// ---- The setting.
const configured = of("configured");
const read = (what, items, width) => { const found = configured.filter((record) => record.what === what && (!items || record.read.join() === items) && (!width || record.width === width)); assert.equal(found.length, 1, what); return found[0]; };
check("Codex's own status line, and none, name no conversation", () => {
  assert.match(read("codex-default").line.join("\n"), /\n {2}Fixture default · \$ROOT\/project · /);
  for (const what of ["codex-default", "no-line"]) assert.equal(read(what).status.thread, null, what);
});
check("behind a name the id is read right with the right list, and wrong by a reader that assumes it is first", () => {
  assert.equal(read("behind-a-name", "thread-name,thread-id").status.thread, "behind");
  assert.equal(read("behind-a-name", "thread-id").status.thread, null);
  assert.equal(read("behind-an-id-as-name", "thread-name,thread-id").status.thread, "behind");
  assert.equal(read("behind-an-id-as-name", "thread-id").status.thread, "dead");
});
check("an item Codex leaves out lets a name take the id's place, even with the right list", () => {
  assert.equal(read("with-an-omitted-item").status.thread, null);
  assert.equal(read("name-fills-an-omitted-item").status.thread, "dead");
});
check("at the end of the line the id is refused once a narrow pane breaks it", () => {
  assert.deepEqual([140, 60, 40].map((width) => read("last", undefined, width).status.thread), ["last", "last", null]);
});
check("an option at the start or /statusline changes the line and not the file, so a reader of the file is wrong", () => {
  for (const what of ["command-line-override", "statusline-command"]) {
    const record = read(what);
    assert.notDeepEqual(record.live, record.file, what);
    assert.equal(record.status.thread, "dead", what);
  }
  assert.equal(of("config-file")[0].unchanged, true);
});
const DIRECTORY = { runs: 8, wrong: [11, 11, 11, 12, 13, 13, 13, 16] };
check("a project directory named as an id takes the first place while a new client starts, and not when one resumes", () => {
  const all = of("startup-in-a-directory-named-as-an-id");
  const started = all.filter((record) => record.args === "none");
  const ids = (record) => unique(record.spans.map((span) => span.strict).filter(Boolean)).join();
  assert.equal(started.length, DIRECTORY.runs);
  assert(started.every((record) => ["dead,unlisted", "unlisted"].includes(ids(record))));
  assert.deepEqual(directoryTimes(), DIRECTORY.wrong);
  assert.deepEqual(all.filter((record) => record.args === "resume").map(ids), ["kept"]);
});

console.log(`${checks.length} checks passed over ${records.length} records`);
for (const claim of checks) console.log(`ok - ${claim}`);
