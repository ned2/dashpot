// Independent verifier for the Issue #531 mod trace: what a mod's
// `session.state` event said about each prompt, set against when the prompt's
// hook ran, when the answer was typed and when the approved command ran.
// It reads the trace without importing the runner. It was finished after the
// run it checks, so the trace holds no hash of it.
//
//   node verify.mjs <trace.jsonl[.gz]>
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";

const checkout = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const [tracePath] = process.argv.slice(2).filter((argument) => !argument.startsWith("--"));
assert(tracePath, "Pass the trace.jsonl path");
const raw = readFileSync(tracePath);
const records = (tracePath.endsWith(".gz") ? gunzipSync(raw) : raw).toString("utf8").trim().split("\n").map((line) => JSON.parse(line));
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
assert.deepEqual(changed, [], "the runner and its helpers are the ones the run recorded");

const sessions = (...names) => of("session", (record) => names.includes(record.scenario));
const session = (name) => one("session", (record) => record.scenario === name);
const states = (record) => record.heard.filter((entry) => entry.event === "state");
const words = (record) => record.heard.map((entry) => entry.event === "state" ? entry.waitingFor ?? entry.status : entry.event === "end" ? `end ${entry.reason}` : `start ${entry.state.waitingFor ?? entry.state.status}`);
const answeredAt = (ask) => ask.keys.at(-1);
const latest = (record, at) => states(record).filter((entry) => entry.at <= at).at(-1);
const median = (values) => { const sorted = [...values].sort((left, right) => left - right); return (sorted[(sorted.length - 1) >> 1] + sorted[sorted.length >> 1]) / 2; };
// A prompt counts as open from SETTLED ms after its hook ran, which leaves the
// mod time to hear of it, until the key that answered it.
const SETTLED = 500;
const openAt = (record, at, except) => record.asks.some((ask) => ask !== except && ask.hookAt <= at && at < answeredAt(ask));
// Every moment a state other than `waiting` was the latest heard while a prompt was open.
const hidden = (record) => record.asks.filter((ask) => {
  const from = ask.hookAt + SETTLED;
  if (from >= answeredAt(ask)) return false;
  return latest(record, from)?.status !== "waiting" || states(record).some((entry) => entry.at > from && entry.at < answeredAt(ask) && entry.status !== "waiting");
});
const asks = (list) => list.flatMap((record) => record.asks);
// How long after the answer the state left `waiting`, where no other prompt was open.
const leaving = (record) => record.asks.filter((ask) => !openAt(record, answeredAt(ask), ask)).map((ask) => {
  const next = states(record).find((entry) => entry.at >= answeredAt(ask));
  assert(next && next.status !== "waiting", `${ask.mark} was heard to leave waiting`);
  return { ask, ms: next.at - answeredAt(ask), to: next.status };
});

check("The run finished on Claude Code 2.1.358 with the updater off, and left no process running", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert(environment.flags.includes("DISABLE_AUTOUPDATER"));
  assert.deepEqual([...of("part.failed"), ...of("server.error")], []);
  one("complete");
  assert.equal(one("cleanup.remaining").count, 0);
});

const ANSWERS = session("answers");
check("110 prompts of a terminal's main session, 10 allowed, 50 denied and 50 left with Esc, each showed as `permission prompt` until its answer; an allowed one became `busy` after 7 to 13 ms, a denied one `idle` after 11 to 24, and Esc `idle` after 60 to 75, medians of 9, 14 and 62", () => {
  const { asks: all } = ANSWERS;
  assert.deepEqual(["answered", "denied", "escaped"].map((how) => all.filter((ask) => ask.answer === how).length), [10, 50, 50]);
  assert.deepEqual(hidden(ANSWERS), []);
  for (const ask of all) assert.equal(latest(ANSWERS, answeredAt(ask)).waitingFor, "permission prompt");
  for (const [how, next, ...figures] of [["answered", "busy", 7, 13, 9], ["denied", "idle", 11, 24, 14], ["escaped", "idle", 60, 75, 62]]) {
    const left = leaving(ANSWERS).filter(({ ask }) => ask.answer === how);
    assert.equal(left.length, how === "answered" ? 10 : 50);
    assert(left.every(({ to }) => to === next), how);
    const times = left.map(({ ms }) => ms);
    assert.deepEqual([Math.min(...times), Math.max(...times), Math.round(median(times))], figures, how);
  }
});

check("In every session whose mod only wrote the state down or handed it on, each of 795 answers with no other prompt open was heard within 75 ms", () => {
  const left = of("session", (record) => record.asks.some((ask) => ask.keys.length) && record.heard.length && !record.scenario.startsWith("fault") && record.scenario !== "first-loaded-during-prompt").flatMap(leaving);
  assert.equal(left.length, 795);
  assert(Math.max(...left.map(({ ms }) => ms)) <= 75, `${Math.max(...left.map(({ ms }) => ms))}`);
});

check("An allowed prompt left `waiting` at least 5.5 s before its command ended, and the next state came only after that", () => {
  const allowed = leaving(ANSWERS).filter(({ ask }) => ask.answer === "answered");
  assert.equal(allowed.length, 10);
  for (const { ask, ms } of allowed) {
    assert(ask.endedAt - (answeredAt(ask) + ms) > 5500, ask.mark);
    assert(states(ANSWERS).filter((entry) => entry.at > answeredAt(ask) + ms)[0].at > ask.endedAt, ask.mark);
  }
});

const BESIDE = ["main-beside-child", "foreground-child", "background-child", "background-child-main-busy", "child-beside-child"];
check("Beside a working sub-agent, 50 prompts in each of five arrangements all showed as `permission prompt` until answered, and none was hidden by the other work", () => {
  for (const name of BESIDE) {
    const list = sessions(name);
    assert.equal(list.length, 5, name);
    assert.equal(asks(list).length, 50, name);
    for (const record of list) {
      assert.deepEqual(record.unanswered, []);
      assert.deepEqual(hidden(record), [], name);
      for (const ask of record.asks) {
        assert.equal(ask.agent === null, name === "main-beside-child", `${ask.mark}: whose prompt`);
        assert.equal(latest(record, answeredAt(ask)).waitingFor, "permission prompt", ask.mark);
      }
      // Where the other work outlasts the prompts, the session is still busy at the end.
      if (["main-beside-child", "background-child-main-busy", "child-beside-child"].includes(name)) assert.equal(states(record).at(-1).status, "busy", name);
    }
  }
});

check("Beside a working sub-agent, the state left `waiting` for `busy` within 26 ms of each answer", () => {
  const left = sessions(...BESIDE).flatMap(leaving);
  assert.equal(left.length, 250);
  assert(left.every(({ to }) => to === "busy"));
  assert(Math.max(...left.map(({ ms }) => ms)) <= 26, `${Math.max(...left.map(({ ms }) => ms))}`);
});

check("The state became `waiting` before a main session's hook ran, and 44 to 115 ms after a sub-agent's", () => {
  const opened = (...names) => sessions(...names).flatMap((record) => record.asks.map((ask) => latest(record, answeredAt(ask)).at - ask.hookAt));
  assert(Math.max(...opened("answers", "main-beside-child", "at-once")) < 0);
  const child = opened(...BESIDE.slice(1));
  assert.deepEqual([child.length, Math.min(...child), Math.max(...child)], [200, 44, 115]);
});

check("With two prompts open, from the main session and a sub-agent or from two sub-agents, answering one left the state at `waiting` every time", () => {
  let kept = 0;
  for (const record of sessions("main-and-child", "two-children")) {
    assert.equal(record.asks.length, 20);
    assert.deepEqual(record.unanswered, []);
    assert.deepEqual(hidden(record), []);
    for (const ask of record.asks) if (record.asks.some((other) => other !== ask && other.hookAt + SETTLED <= answeredAt(ask) && answeredAt(ask) < answeredAt(other))) {
      const until = Math.min(...record.asks.filter((other) => answeredAt(other) > answeredAt(ask)).map(answeredAt));
      assert(!states(record).some((entry) => entry.at >= answeredAt(ask) && entry.at < until && entry.status !== "waiting"), ask.mark);
      kept += 1;
    }
  }
  assert.equal(kept, 190);
});

check("Two calls made in one message asked one after the other, and the state was `busy` between the two for 27 to 60 ms, a median of 29", () => {
  const list = sessions("two-calls");
  assert.equal(asks(list).length, 100);
  const gaps = [];
  for (const record of list) {
    assert.deepEqual(hidden(record), []);
    for (const first of record.asks.filter((ask) => /a-\d+$/.test(ask.mark))) {
      const second = record.asks.find((ask) => ask.mark === first.mark.replace(/a-(\d+)$/, "b-$1"));
      assert(second.hookAt > answeredAt(first), first.mark);
      const between = states(record).filter((entry) => entry.at >= answeredAt(first) && entry.at < answeredAt(second));
      assert.deepEqual(between.map((entry) => entry.status), ["busy", "waiting"], first.mark);
      gaps.push(between[1].at - between[0].at);
    }
  }
  assert.equal(gaps.length, 50);
  assert.deepEqual([Math.min(...gaps), Math.max(...gaps), Math.round(median(gaps))], [27, 60, 29]);
});

check("Each of 50 prompts that a `PermissionRequest` hook allowed by itself still showed as `permission prompt`, for a median of 73 ms", () => {
  const shown = [];
  for (const record of sessions("answered-by-hook")) {
    assert.deepEqual(record.asks.map((ask) => ask.keys.length), Array(10).fill(0));
    const heard = states(record);
    const waits = heard.filter((entry) => entry.status === "waiting");
    assert.equal(waits.length, 10);
    for (const entry of waits) shown.push(heard[heard.indexOf(entry) + 1].at - entry.at);
  }
  assert.equal(shown.length, 50);
  assert.equal(Math.round(median(shown)), 73);
});

check("Each of 50 prompts answered as fast as the runner was set to, 304 to 347 ms after the hook ran and about 2.1 s for each session's first, showed as `permission prompt` first", () => {
  const list = sessions("at-once");
  assert.equal(asks(list).length, 50);
  for (const record of list) for (const ask of record.asks) assert.equal(latest(record, answeredAt(ask)).waitingFor, "permission prompt", ask.mark);
  const after = (picked) => list.flatMap((record) => picked(record.asks).map((ask) => answeredAt(ask) - ask.hookAt));
  const [first, rest] = [after((all) => all.slice(0, 1)), after((all) => all.slice(1))];
  assert.deepEqual([Math.min(...rest), Math.max(...rest)], [304, 347]);
  assert(first.every((ms) => ms > 2050 && ms < 2150), `${first}`);
  assert(list.every((record) => record.asks[0].keys.length === 2));
});

check("None of 90 sessions whose prompts had all been answered was last heard as `waiting`, faulty mods and ended sessions left aside", () => {
  const list = of("session", (record) => record.asks.length && states(record).length && !/^(fault|ends)/.test(record.scenario) && !record.unanswered?.length);
  assert.equal(list.length, 90);
  for (const record of list) assert.notEqual(states(record).at(-1).status, "waiting", record.scenario);
});

check("AskUserQuestion showed as `input needed`, leaving plan mode with no plan written as `permission prompt`, and /model, /config and /help as `dialog open`, each until it was left", () => {
  for (const [name, waitingFor] of [["question", "input needed"], ["plan", "permission prompt"], ["model", "dialog open"], ["config", "dialog open"], ["help", "dialog open"]]) {
    const record = session(`wait-${name}`);
    assert(record.drawn, `${name} was drawn`);
    const waits = states(record).filter((entry) => entry.status === "waiting");
    assert.deepEqual(waits.map((entry) => entry.waitingFor), [waitingFor], name);
    const next = states(record)[states(record).indexOf(waits[0]) + 1];
    assert.equal(next.status, "idle");
    assert(next.at >= record.left, name);
  }
});

check("The declarations 2.1.358 writes beside a mod name six things a session can wait for", () => {
  assert.deepEqual(one("declared").waitingFor, ["permission prompt", "input needed", "dialog open", "goal proposal", "sandbox request", "worker request"]);
});

check("Killed with a prompt open, five sessions each: SIGTERM was heard as `idle` and an end, SIGHUP as an end alone, and SIGKILL as nothing, leaving `waiting` last", () => {
  for (const [how, last] of [["SIGTERM", ["permission prompt", "idle", "end other"]], ["SIGHUP", ["permission prompt", "end other"]], ["SIGKILL", ["permission prompt"]]]) {
    const list = sessions(`ends-${how}`);
    assert.equal(list.length, 5);
    for (const record of list) {
      assert(record.ended.processes >= 1);
      assert.equal(record.ended.remaining, 0);
      assert.deepEqual(words(record), ["start idle", "busy", ...last]);
    }
  }
});

check("/clear was heard as an end, then states under a new session id with no start; /exit as an end; a session resumed after a kill at its prompt as a start, idle", () => {
  const cleared = session("ends-clear");
  const at = cleared.heard.findIndex((entry) => entry.event === "end");
  assert.equal(cleared.heard[at].reason, "clear");
  assert.equal(cleared.heard.at(-1).reason, "prompt_input_exit");
  assert.deepEqual(cleared.heard.map((entry) => entry.event).filter((event) => event === "start"), ["start"]);
  const before = new Set(cleared.heard.slice(0, at + 1).map((entry) => entry.session));
  const after = new Set(cleared.heard.slice(at + 1).map((entry) => entry.session));
  assert.deepEqual([before.size, after.size, before.has([...after][0])], [1, 1, false]);
  const resumed = session("ends-killed-then-resumed");
  assert.deepEqual(words(resumed), ["start idle", "busy", "permission prompt", "start idle"]);
  assert.equal(new Set(resumed.heard.map((entry) => entry.session)).size, 1);
});

check("With mods loaded by --plugin-dir, a file changed while the main session's prompt was open was not loaded until the turn had ended; beside a sub-agent's prompt it loaded at once and heard `waiting` again", () => {
  for (const name of ["reloaded-during-prompt", "first-loaded-during-prompt"]) {
    const record = session(name);
    const [ask] = record.asks;
    const loaded = record.heard.filter((entry) => entry.event === "start").at(-1);
    assert(record.steps[0].at < answeredAt(ask) && loaded.at > ask.endedAt, name);
    assert.equal(loaded.state.status, "idle");
    if (name.startsWith("first")) assert.deepEqual(record.heard, [loaded]);
  }
  for (const name of ["reloaded-during-child-prompt", "first-loaded-during-child-prompt"]) {
    const record = session(name);
    const [ask] = record.asks;
    const again = record.heard.filter((entry) => entry.instance === record.heard.at(-1).instance);
    assert(again[0].at > record.steps[0].at && again[0].at < answeredAt(ask), name);
    assert.deepEqual([again[0].event, again[0].waitingFor], ["state", "permission prompt"], name);
  }
});

check("The mod heard a prompt and its answer in a terminal, in a `--bg` session answered through attach, over stdio, and in 2.1.353", () => {
  for (const name of ["terminal", "background", "stdio", "older"]) {
    const record = session(`place-${name}`);
    assert.equal(record.asks.length, 1, name);
    const [ask] = record.asks;
    assert.equal(latest(record, answeredAt(ask)).waitingFor, "permission prompt", name);
    assert(leaving(record)[0].ms < 1000, name);
    assert(ask.startedAt, name);
  }
  assert.equal(environment.olderVersion, "2.1.353");
});

check("In `claude -p` a refused call showed no prompt, and the mod heard `busy`, `idle` and the end", () => {
  for (const name of ["place-print", "place-print-steady"]) assert.deepEqual(words(session(name)), ["busy", "start busy", "idle", "end other"], name);
});

check("The mod heard nothing with --safe-mode, though the prompt was drawn, and nothing in an untrusted directory until the person trusted it", () => {
  const safe = session("place-safe-mode");
  assert(safe.drawn);
  assert.deepEqual(safe.heard, []);
  const untrusted = session("place-untrusted");
  assert(untrusted.drawn);
  assert.equal(untrusted.before, 0);
  assert(untrusted.heard.length > 0 && untrusted.heard.every((entry) => entry.at > untrusted.accepted));
});

check("Installing from the shell without a terminal asked nothing and named no mod; inside a session it warned that plugins can run code, and the mod loaded at once", () => {
  const { told } = one("installed");
  assert.deepEqual(told.map(({ exit }) => exit), [0, 0]);
  assert(!/mod\b|code/i.test(told[1].said));
  const inside = session("installing");
  assert.match(inside.shown[0], /Plugins can run code on your computer/);
  assert(!/\bmods?\b/i.test(inside.shown[0]));
  assert.match(inside.shown[1], /Plugin is now active/);
  assert(inside.heard.length > 0);
});

check("Managed settings stopped the installed mod with disableAllHooks, allowManagedHooksOnly, an empty strictKnownMarketplaces and allowManagedModsOnly, and an empty file did not", () => {
  for (const [name, stopped] of [["none", false], ["disableAllHooks", true], ["allowManagedHooksOnly", true], ["strictKnownMarketplaces", true], ["allowManagedModsOnly", true]]) {
    const record = session(`managed-${name}`);
    assert(record.drawn, `${name}: the prompt was drawn`);
    assert.equal(record.heard.length === 0, stopped, name);
  }
});

check("The validator lists the events the mod hooks, the calls it makes and the variables it reads", () => {
  const { exit, lines } = one("validated");
  assert.equal(exit, 0);
  assert.deepEqual(lines.map((line) => line.split(":")[0]), ["❯ ./register.js hooks", "❯ ./register.js calls", "❯ ./register.js env writes", "❯ ./register.js env reads"]);
  assert.match(lines[0], /session\.start, session\.end, session\.state$/);
});

const timing = (name) => asks(sessions(name)).map((ask) => ({ asked: ask.hookAt - ask.servedAt, tool: ask.startedAt - answeredAt(ask) }));
check("50 prompts with the mod and 50 without: a median of 34 and 33 ms from the model's call to the prompt's hook, and 24 and 23 ms from the key to the command", () => {
  const [mod, bare] = [timing("delay-mod"), timing("delay-bare")];
  assert.deepEqual([mod.length, bare.length], [50, 50]);
  for (const record of sessions("delay-bare")) assert.deepEqual(record.heard, []);
  assert.deepEqual([mod, bare].map((list) => Math.round(median(list.map(({ asked }) => asked)))), [34, 33]);
  assert.deepEqual([mod, bare].map((list) => Math.round(median(list.map(({ tool }) => tool)))), [24, 23]);
});

check("The first command of a session started later with the mod: a median of 52 ms after the key, against 25 without it, in 5 sessions each", () => {
  const first = (name) => median(sessions(name).map(({ asks: [ask] }) => ask.startedAt - answeredAt(ask)));
  assert.deepEqual([first("delay-mod"), first("delay-bare")], [52, 25]);
});

const FAULTS = ["throw", "hang", "spin", "slow", "missing"];
check("A mod that throws, hangs, blocks its thread, or calls a slow or missing helper stopped no prompt or command, and no line naming it was drawn", () => {
  for (const mod of FAULTS) {
    const record = session(`fault-${mod}`);
    assert.equal(record.asks.length, 11, mod);
    for (const ask of record.asks) assert(ask.startedAt && ask.endedAt && ask.startedAt - answeredAt(ask) < 2000, ask.mark);
    assert.deepEqual(record.told, [], mod);
  }
});

check("A hook that throws or names a missing helper still heard every state; one that hangs was skipped after 40 s; one that blocks its thread was unloaded and heard no more", () => {
  const lines = (mod) => Object.keys(one("debug", (record) => record.mod === mod).lines).join("\n");
  const seen = (mod) => session(`fault-${mod}`).asks.filter((ask) => latest(session(`fault-${mod}`), answeredAt(ask))?.waitingFor === "permission prompt").length;
  assert.deepEqual(["throw", "missing", "hang", "spin"].map(seen), [11, 11, 0, 0]);
  assert.match(lines("hang"), /ran past its 40s budget/);
  assert.match(lines("spin"), /was unloaded: it crashed the hooks worker/);
  assert.equal(states(session("fault-spin")).length, 1);
});

check("A hook that waits 3 s for its helper missed all 11 prompts, and was last heard as `idle`", () => {
  const record = session("fault-slow");
  assert.equal(record.asks.filter((ask) => latest(record, answeredAt(ask))?.status !== "waiting").length, 11);
  assert.equal(states(record).at(-1).status, "idle");
});

const effects = (expiry, configuration) => sessions(`effects-${expiry}-${configuration}`);
check("Traced with a made-up login, sessions with and without the mod made the same requests, connections and lookups and wrote to the login the same way: not at all when valid, one refresh when expired", () => {
  for (const expiry of ["valid", "expired"]) {
    const list = [...effects(expiry, "mod"), ...effects(expiry, "bare")];
    assert.equal(list.length, 6);
    const same = (field) => new Set(list.map((record) => JSON.stringify(Object.entries(record[field]).map(([key, count]) => [key.replaceAll(/config-(mod|bare)/g, "config"), count]).sort()))).size;
    for (const field of ["login", "requests", "connected", "lookups"]) assert.equal(same(field), 1, `${expiry}: ${field}`);
    for (const record of list) {
      assert.equal(record.login[`mkdir $ROOT/config-${record.scenario.split("-")[2]}/.oauth_refresh.lock`] ?? 0, expiry === "valid" ? 0 : 1);
      assert.equal(record.requests["POST platform.claude.com/v1/oauth/token"] ?? 0, expiry === "valid" ? 0 : 1);
      assert.deepEqual(Object.keys(record.connected).filter((address) => !address.startsWith("127.")), []);
      assert.equal(record.modWrote > 0, record.scenario.endsWith("-mod"));
    }
  }
  assert.deepEqual(effects("valid", "mod").concat(effects("valid", "bare")).map((record) => record.login), Array(6).fill({}));
});

const carried = (mod) => sessions(mod).flatMap((record) => states(record).map((entry) => entry.carried));
check("Handing one state on took a median of 1.8 ms by $.fs.write, 4.9 by $.process.run of tee, 18.9 by $.process.run of python3, and 0.3 by $.process.send to an open tee", () => {
  const lists = ["carry-fs", "carry-run", "carry-python", "carry-open"].map(carried);
  assert.deepEqual(lists.map((list) => list.length), [66, 66, 66, 66]);
  assert.deepEqual(lists.map((list) => Math.round(median(list) * 10) / 10), [1.8, 4.9, 18.9, 0.3]);
});

check("Awaited, no state sent through a process overtook another, and $.fs.write left the last state in its file; five sent at once unawaited were overtaken in 55 of 66 bursts with $.fs.write and 20 times in 330 with $.process.run, and never with $.process.send", () => {
  const inversions = (mod) => of("carried", (record) => record.mod === mod).flatMap((record) => record.order).reduce((sum, lines) => sum + lines.filter((line, index) => index && line < lines[index - 1]).length, 0);
  assert.deepEqual(["carry-run", "carry-python", "carry-open", "race-run", "race-open"].map(inversions), [0, 0, 0, 20, 0]);
  assert.deepEqual(of("carried", (record) => record.mod === "race-open").map((record) => record.order[0].length), [110, 110, 110]);
  for (const record of of("carried", ({ mod }) => mod === "carry-fs")) assert.deepEqual(record.order, [[record.states + 1]]);
  const files = of("carried", (record) => record.mod === "race-fs").flatMap((record) => record.order);
  assert.deepEqual([files.length, files.filter(([line]) => line % 5 !== 0).length], [66, 55]);
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims against ${records.length} records.`);
