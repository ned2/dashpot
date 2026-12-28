// Status line evidence run for Issue #776: whether `thread-id` in Codex's
// status line, read from the screen, says which tmux pane shows a conversation
// hosted by Codex's managed app-server daemon. The fixture beside it isolates
// the pinned Codex CLI, its daemon and a private tmux server.
//
// Six sections, each in panes of its own: `cases` repeats what the codex-770
// runner measured of the title; `states` counts how often a right pane is
// refused; `gaps` samples a pane while the client in it changes; `hook` races
// the #770 title hook; `forge` puts another conversation's id where a reader
// might take it; `config` varies the setting.
//
//   node run.mjs <absolute codex binary> [expected version]
//   node verify.mjs <trace.jsonl> [--strict]
//
// SPIKE_ONLY=gaps,hook runs those sections alone, for a trace the verifier
// does not accept as whole, SPIKE_REPETITIONS=1 cuts every repetition short, and
// SPIKE_CONDITIONS and SPIKE_WAYS keep `gaps` to those named.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFile, execFileSync, spawn } from "node:child_process";
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { createInterface } from "node:readline";
import { onTerminal } from "../session-terminal-770/panes.mjs";
import { alive, buildFixture, checkout, delay } from "./fixture.mjs";

const sources = ["scripts/experiments/codex-776/run.mjs", "scripts/experiments/codex-776/fixture.mjs", "scripts/experiments/codex-776/status_line.py", "scripts/experiments/codex-776/sample.py", "scripts/experiments/codex-776/handover.py", "scripts/experiments/session-terminal-770/panes.mjs", "scripts/experiments/session-terminal-770/locate.py", "scripts/experiments/session-terminal-770/title-writer.sh", "scripts/experiments/codex-663/ancestry.mjs"];
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));
const at = (file) => path.join(checkout, file);
const fixture = await buildFixture(process.argv[2], process.argv[3] ?? "0.180.0");
const { root, project, records, trace, env, reply, release, configure, tmux, waitFor, clientsOf, clientOf, shellReady, clean, suspend, kill, composer, ready, open, start, submit, prompt, threads } = fixture;
const only = process.env.SPIKE_ONLY?.split(",");

// The settings under test, and #770's title beside it so that its hook answers too.
const ITEMS = ["thread-id", "model-with-reasoning"];
const TITLE = ["activity", "thread-name", "project-name", "thread-id"];
const configured = (items, trusted) => configure({ status_line: items, terminal_title: TITLE }, trusted);

// Which conversation each pane shows, as the runner's own actions made it.
const showing = {};
const label = (id) => id === null || id === undefined ? null : Object.keys(threads).find((name) => threads[name] === id) ?? "unlisted";
const python = (args) => new Promise((resolve) => execFile("python3", ["-I", ...args], { encoding: "utf8", env: tmux.env, maxBuffer: 1 << 26 }, (error, stdout, stderr) => resolve({ status: error ? error.code ?? 1 : 0, stdout, stderr })));

// What the prototype answers for every pane, under one set of its options.
const statusLine = async (items = ITEMS, ...options) => {
  const ran = await python([at("scripts/experiments/codex-776/status_line.py"), "--socket", tmux.socket, "--items", items.join(","), "--all", ...options]);
  assert.equal(ran.status, 0, ran.stderr);
  return Object.fromEntries(Object.entries(JSON.parse(ran.stdout)).map(([pane, said]) => [tmux.nameOf(pane), { thread: label(said.thread), ...(said.reason && { reason: said.reason }) }]));
};
// What #770's locator answers with its tmux hook, for every conversation.
const titleHook = async () => Object.fromEntries(await Promise.all(Object.entries(threads).map(async ([name, id]) => {
  const ran = await python([at("scripts/experiments/session-terminal-770/locate.py"), "--socket", tmux.socket, "--writer", "codex", id]);
  return [name, ran.status === 0 ? tmux.nameOf(JSON.parse(ran.stdout).pane) : null];
})));
const named = (status) => Object.fromEntries(Object.keys(threads).map((name) => {
  const panes = Object.keys(status).filter((pane) => status[pane].thread === name);
  return [name, panes.length === 1 ? panes[0] : null];
}));
const snapshot = async (step, items = ITEMS) => {
  const [status, hook] = await Promise.all([statusLine(items, "--reads", "2"), titleHook()]);
  const shows = Object.fromEntries(Object.keys(tmux.names).map((name) => [name, showing[name] ?? null]));
  trace("snapshot", { step, items, shows, status, named: named(status), hook });
};
const settled = () => delay(2000);

// Samples one pane while `act` runs, and says whose id each reader gave.
const sample = async (name, seconds, act, { items = ITEMS, until, unless } = {}) => {
  const { id, tty } = tmux.names[name];
  const shell = tmux.tmux("display-message", "-p", "-t", id, "#{pane_pid}");
  assert(tty);
  const child = spawn("python3", ["-I", at("scripts/experiments/codex-776/sample.py"), "--socket", tmux.socket, "--pane", id, "--shell", shell, "--items", items.join(","), "--seconds", String(seconds), ...(until ? ["--until", until] : []), ...(unless ? ["--unless", String(unless)] : [])], { env: tmux.env, stdio: ["ignore", "pipe", "inherit"] });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  assert.equal((await lines.next()).value, "ready");
  const acted = act?.();
  const report = JSON.parse((await lines.next()).value);
  await acted;
  return { ...report, spans: report.spans.map(({ client, strict, lax, ...span }) => ({ ...span, client: client === null ? null : Number(client), strict: label(strict), lax: label(lax) })) };
};

const cpuCore = os.cpus().length - 1;
let busy = [];
const load = (count) => { busy = Array.from({ length: count }, () => spawn("taskset", ["-c", String(cpuCore), "sh", "-c", "while :; do :; done"], { env: tmux.env, stdio: "ignore" })); };
const unload = () => { for (const loop of busy) loop.kill("SIGKILL"); busy = []; };

// Escape in an empty composer leaves the composer for the transcript, on the
// first or the second press.
const browse = async (name) => { for (let tries = 0; tries < 4 && !/Browsing/.test(tmux.text(name)); tries++) { tmux.key(name, "Escape"); await delay(700); } };
const screenShows = (name, pattern, what) => waitFor(() => pattern.test(tmux.text(name)), what ?? `${name} to show ${pattern}`);
const showsThread = (name, thread, timeout) => waitFor(() => clientOf(name)?.foreground && tmux.text(name).trimEnd().split("\n").slice(-6).join("\n").includes(threads[thread]) && new RegExp(`SPIKE:${thread}\\b`).test(tmux.text(name)), `${name} to show ${thread}`, timeout);
const close = (name) => { tmux.tmux("kill-pane", "-t", tmux.names[name].id); delete tmux.names[name]; delete showing[name]; };
const ask = async (name, thread, text) => { await prompt(name, thread, text); showing[name] = thread; };
const overview = async (name) => { tmux.key(name, "Left"); await screenShows(name, /Agent command center|Command Center/); await delay(1200); };

const cases = async () => {
  configured(undefined);
  await start("default");
  await ask("default", "zero", "say so");
  await settled();
  await snapshot("not-configured");
  configured(ITEMS);
  await delay(2000);
  await snapshot("setting-added-while-running");

  await start("one");
  await snapshot("before-first-prompt");
  await ask("one", "alpha", "say so");
  await settled();
  await snapshot("one-terminal");
  await ask("one", "alpha", "HOLD");
  await delay(1500);
  await snapshot("working");
  release("alpha");
  await settled();
  await ask("one", "alpha", "ESCALATE");
  await screenShows("one", /Would you like/);
  await delay(1000);
  await snapshot("approval-prompt");
  tmux.key("one", "Escape");
  await settled();

  await start("two");
  await ask("two", "beta", "say so");
  await settled();
  await snapshot("two-terminals");
  await submit("two", `/rename x · ${threads.alpha}`);
  await settled();
  await snapshot("name-imitates-an-id");
  await submit("two", "/rename beta");
  await settled();

  await start("three", "resume", threads.alpha);
  showing.three = "alpha";
  await settled();
  await snapshot("same-conversation-twice");
  await submit("three", "/new");
  await screenShows("three", /Use current Git worktree/);
  await snapshot("new-question");
  tmux.key("three", "Enter");
  await delay(3000);
  showing.three = null;
  await snapshot("new-before-first-prompt");
  await ask("three", "gamma", "say so");
  await settled();
  await snapshot("switched-to-new");
  await submit("three", `/resume ${threads.beta}`);
  showing.three = "beta";
  await settled();
  await delay(1500);
  await snapshot("switched-by-resume");
  await submit("three", `/resume ${threads.gamma}`);
  showing.three = "gamma";
  await settled();
  await delay(1500);

  // The agents overview, beside the conversation in a wide pane and over it in
  // a narrow one.
  await overview("two");
  assert.match(tmux.text("two"), /│/, "a docked overview");
  await snapshot("agents-overview-docked");
  tmux.key("two", "Escape");
  await settled();
  await snapshot("overview-closed");
  tmux.tmux("resize-window", "-t", tmux.names.two.id, "-x", "80");
  await settled();
  await overview("two");
  assert.doesNotMatch(tmux.text("two"), /│/, "a full-screen overview");
  showing.two = null;
  await snapshot("agents-overview-full");
  const chosen = () => /› . SPIKE:gamma/.test(tmux.text("two"));
  for (let tries = 0; tries < 6 && !chosen(); tries++) { tmux.key("two", "Down"); await delay(400); }
  assert(chosen(), "gamma's row in the overview");
  tmux.key("two", "Enter");
  await showsThread("two", "gamma");
  showing.two = "gamma";
  await settled();
  await snapshot("opened-from-overview");
  tmux.tmux("resize-window", "-t", tmux.names.two.id, "-x", "140");
  await settled();
  await submit("two", `/resume ${threads.beta}`);
  showing.two = "beta";
  await settled();

  // The side conversation, beside the main one and in place of it.
  await submit("two", "/side");
  await screenShows("two", /Ask a follow-up question/);
  await settled();
  assert.match(tmux.text("two"), /│/, "a split side conversation");
  await snapshot("side-split");
  tmux.tmux("resize-window", "-t", tmux.names.two.id, "-x", "80");
  showing.two = null;
  await settled();
  assert.doesNotMatch(tmux.text("two"), /│/, "a side conversation alone");
  await snapshot("side-alone");
  tmux.tmux("resize-window", "-t", tmux.names.two.id, "-x", "140");
  await settled();
  await kill("two", "SIGTERM");
  await clean("two");
  await start("two", "resume", threads.beta);
  showing.two = "beta";
  await settled();

  await suspend("two");
  showing.two = null;
  await snapshot("suspended");
  await tmux.type("two", "fg");
  await settled();
  showing.two = "beta";
  await snapshot("resumed-to-foreground");

  await submit("three", "/exit");
  await waitFor(() => !clientOf("three"), "three's exit");
  showing.three = null;
  await delay(1000);
  await snapshot("exited");
  await kill("one");
  showing.one = null;
  await snapshot("killed");
  await clean("one");
  await tmux.type("one", "codex resume");
  await screenShows("one", /Resume a previous session/);
  await delay(2000);
  await snapshot("picker-after-kill");
  tmux.key("one", "-l", "gamma");
  await delay(2000);
  tmux.key("one", "Enter");
  await showsThread("one", "gamma");
  await settled();
  showing.one = "gamma";
  await snapshot("picked-after-kill");
  await kill("one");
  showing.one = null;
  await clean("one");
  await start("one");
  await snapshot("restarted-after-kill");
  await kill("one", "SIGTERM");
  await snapshot("terminated");
  await clean("one");

  // #770's case: the first client is stopped, a second one starts a
  // conversation there and is stopped or killed, and the first comes back.
  await start("shared");
  await ask("shared", "first", "say so");
  await settled();
  await snapshot("first-client");
  await suspend("shared");
  await clean("shared");
  await start("shared");
  await ask("shared", "second", "say so");
  await settled();
  await snapshot("second-client");
  await suspend("shared");
  await tmux.type("shared", "fg %1");
  await showsThread("shared", "first");
  showing.shared = "first";
  await settled();
  await snapshot("second-suspended-first-back");
  await suspend("shared");
  await tmux.type("shared", "fg %2");
  await showsThread("shared", "second");
  showing.shared = "second";
  await settled();
  await snapshot("second-back");
  await kill("shared");
  await tmux.type("shared", "fg %1");
  await showsThread("shared", "first");
  showing.shared = "first";
  await settled();
  await snapshot("second-killed-first-back");
  close("two");
  await delay(1000);
  await snapshot("pane-closed");
  for (const name of Object.keys(tmux.names)) if (name !== "dashboard") close(name);
};

// Each state of a composer, how to enter it, what then shows, and how to leave.
const LONG = "a draft of many words that wraps over several rows of a narrow pane and of a wide one too ".repeat(3).trim();
const STATES = {
  idle: {},
  draft: { enter: (name) => tmux.key(name, "-l", "a draft"), shows: /› a draft/, leave: (name) => tmux.key(name, "C-u") },
  "long-draft": { enter: async (name) => { tmux.key(name, "-l", LONG); tmux.key(name, "C-j"); tmux.key(name, "-l", "and a last line"); }, shows: /and a last line/, leave: async (name) => { tmux.key(name, "C-c"); await delay(3000); } },
  working: { enter: (name, own) => prompt(name, own, "HOLD"), shows: /esc to interrupt/, stay: true },
  "working-draft": { enter: (name) => tmux.key(name, "-l", "a draft"), shows: /› a draft/, leave: async (name, own) => { tmux.key(name, "C-u"); release(own); await delay(2000); } },
  streaming: { enter: (name, own) => prompt(name, own, "STREAM"), shows: /Line \d+ of a long/, stay: true },
  "streaming-draft": { enter: (name) => tmux.key(name, "-l", "a draft"), shows: /› a draft/, leave: async (name, own) => { tmux.key(name, "C-u"); release(own); await delay(3000); } },
  approval: { enter: (name, own) => prompt(name, own, "ESCALATE"), shows: /Would you like/, leave: async (name) => { tmux.key(name, "Escape"); await delay(2000); } },
  "slash-menu": { enter: (name) => tmux.key(name, "-l", "/mo"), shows: /\/model/, leave: (name) => tmux.key(name, "C-u") },
  "file-menu": { enter: (name) => tmux.key(name, "-l", "@no"), shows: /› @no/, leave: (name) => tmux.key(name, "C-u") },
  "shortcut-help": { enter: (name) => tmux.key(name, "-l", "?"), shows: /esc close/, leave: (name) => tmux.key(name, "Escape") },
  "history-search": { enter: (name) => tmux.key(name, "C-r"), shows: /reverse-i-search/, leave: (name) => tmux.key(name, "Escape") },
  "model-picker": { enter: (name) => submit(name, "/model"), shows: /Select Model|enter select|esc back/i, leave: (name) => tmux.key(name, "Escape") },
  "resume-picker": { enter: (name) => submit(name, "/resume"), shows: /Resume a previous/, leave: (name) => tmux.key(name, "Escape") },
  browsing: { enter: browse, shows: /Browsing/, leave: (name) => tmux.key(name, "Escape"), modes: ["full-screen", "coloured"] },
  "agents-overview": { enter: (name) => tmux.key(name, "Left"), shows: /command center/i, leave: (name) => tmux.key(name, "Escape") },
  "copy-mode": { enter: (name) => tmux.tmux("copy-mode", "-t", tmux.names[name].id), leave: (name) => tmux.key(name, "-X", "cancel") },
};
const states = async () => {
  configured(ITEMS);
  const measure = async (mode, width) => {
    const name = `${mode}-${width}`;
    open(name, { width, height: 40 });
    // tmux answers a client's question for the background with this one.
    if (mode === "coloured") tmux.tmux("set-option", "-p", "-t", tmux.names[name].id, "window-style", "fg=#dddddd,bg=#202020");
    await start(name, ...(mode === "inline" ? ["--no-alt-screen"] : []));
    await ask(name, name, "say so");
    await settled();
    for (const [state, { enter, shows, leave, stay, modes }] of Object.entries(STATES)) {
      if (modes && !modes.includes(mode)) continue;
      await enter?.(name, name);
      if (shows) await screenShows(name, shows, `${name}: ${state}`);
      await delay(1000);
      const { samples, spans } = await sample(name, 1.5);
      const count = (test) => spans.filter(test).reduce((sum, span) => sum + span.samples, 0);
      trace("state", { state, mode, width, shows: name, samples, right: count((span) => span.strict === name), wrong: count((span) => span.strict !== null && span.strict !== name),
        reasons: [...new Set(spans.map((span) => span.reason).filter(Boolean))], screen: state === "idle" || width === 60 || !spans.some((span) => span.strict) ? tmux.text(name).trimEnd().split("\n").slice(-8) : undefined });
      if (stay) continue;
      await leave?.(name, name);
      await delay(1000);
      await waitFor(() => /Ask Codex/.test(composer(name)), `${name} after ${state}`);
    }
    close(name);
  };
  for (const mode of ["full-screen", "coloured", "inline"]) await Promise.all([140, 80, 60, 40].map((width) => measure(mode, width)));
};

// Two stored conversations for the panes that change hands: `kept` is the one
// left in front, and `dead` the one whose client is gone.
const storeTwo = async () => {
  if (threads.kept) return;
  configured(ITEMS);
  for (const thread of ["kept", "dead"]) {
    await start("seed");
    await ask("seed", thread, "say so");
    await settled();
    await submit("seed", "/exit");
    await waitFor(() => !clientOf("seed"), "seed's exit");
  }
  close("seed");
};
const handover = at("scripts/experiments/codex-776/handover.py");
const pinned = `taskset -c ${cpuCore} `;
// The conditions: a client alone, one that shares its core with three busy
// loops from just before the sampled act on, one that also yields to them, and
// one that, from then on, runs only when its core has nothing else to do.
// These stand for any reason a client is slow to draw, not for a likely one.
const CONDITIONS = { idle: { hogs: 0, prefix: "", slow: 1 }, loaded: { hogs: 3, prefix: pinned, slow: 4 }, starved: { hogs: 3, prefix: `${pinned}nice -n 10 `, slow: 15 }, held: { hogs: 3, prefix: pinned, slow: 15, idle: true } };
// Each way a terminal passes from the `dead` client to the `kept` one. Each
// leaves the pane with `dead` in front, and gives the last act, which is sampled.
const INLINE = " --no-alt-screen";
const PASSES = {
  "silent-start": async (name, { prefix }, wait, { kept = "", dead = "" } = {}) => {
    await tmux.type(name, `python3 -I ${handover} start ${prefix}codex${dead} resume ${threads.dead} -- ${prefix}codex${kept} resume ${threads.kept}`);
    await showsThread(name, "dead", wait);
    const { pid } = clientOf(name);
    return { pid, act: async () => { await delay(300); process.kill(pid, "SIGKILL"); } };
  },
  "silent-resume": async (name, { prefix }, wait, { kept = "", dead = "" } = {}) => {
    await tmux.type(name, `python3 -I ${handover} resume ${prefix}codex${kept} resume ${threads.kept} -- ${prefix}codex${dead} resume ${threads.dead}`);
    await showsThread(name, "kept", wait);
    await delay(1000);
    tmux.key(name, "C-z");
    await showsThread(name, "dead", wait);
    const { pid } = clientOf(name);
    return { pid, act: async () => { await delay(300); process.kill(pid, "SIGKILL"); } };
  },
  // With inline clients, which keep to the main screen and do not clear it.
  "silent-start-inline": (...given) => PASSES["silent-start"](...given, { kept: INLINE, dead: INLINE }),
  "silent-resume-inline": (...given) => PASSES["silent-resume"](...given, { kept: INLINE, dead: INLINE }),
  "silent-resume-kept-inline": (...given) => PASSES["silent-resume"](...given, { kept: INLINE }),
  "silent-resume-dead-inline": (...given) => PASSES["silent-resume"](...given, { dead: INLINE }),
  "shell-start": async (name, { prefix }, wait) => {
    await tmux.type(name, `${prefix}codex resume ${threads.dead}`);
    await showsThread(name, "dead", wait);
    await delay(1000);
    const { pid } = clientOf(name);
    await kill(name);
    tmux.key(name, "-l", `${prefix}codex resume ${threads.kept}`);
    await delay(700);
    return { pid, act: () => tmux.key(name, "Enter") };
  },
  "shell-fg-killed": async (name, condition, wait, draft) => {
    const codex = `${condition.prefix}codex${condition.flags ?? ""}`;
    await tmux.type(name, `${codex} resume ${threads.kept}`);
    await showsThread(name, "kept", wait);
    await delay(1000);
    await suspend(name);
    await tmux.type(name, `clear; ${codex} resume ${threads.dead}`);
    await showsThread(name, "dead", wait);
    await delay(1000);
    // A tall draft with the cursor on its first row keeps what the shell
    // writes after the kill away from the status line below it.
    for (let row = 0; draft && row < 8; row++) { tmux.key(name, "C-j"); await delay(50); }
    for (let row = 0; draft && row < 8; row++) { tmux.key(name, "Up"); await delay(50); }
    await delay(500);
    const { pid } = clientOf(name);
    await kill(name);
    tmux.key(name, "-l", "fg %1");
    await delay(700);
    return { pid, act: () => tmux.key(name, "Enter") };
  },
  "shell-fg-killed-draft": (name, condition, wait) => PASSES["shell-fg-killed"](name, condition, wait, true),
  "shell-fg-inline": (name, { prefix }, wait) => PASSES["shell-fg-killed"](name, { prefix, flags: INLINE }, wait),
  "shell-fg-suspended": async (name, { prefix }, wait) => {
    await tmux.type(name, `${prefix}codex resume ${threads.kept}`);
    await showsThread(name, "kept", wait);
    await delay(1000);
    await suspend(name);
    await tmux.type(name, `clear; ${prefix}codex resume ${threads.dead}`);
    await showsThread(name, "dead", wait);
    await delay(1000);
    const { pid } = clientOf(name);
    await suspend(name);
    tmux.key(name, "-l", "fg %1");
    await delay(700);
    return { pid, act: () => tmux.key(name, "Enter") };
  },
};
// Only a kept client that is already there can be held back before the act.
const hold = (name, condition, dead) => { if (CONDITIONS[condition].idle) for (const { pid } of clientsOf(name)) if (pid !== dead) execFileSync("chrt", ["-a", "-i", "-p", "0", String(pid)], { env: tmux.env }); };
const newPane = (() => { let made = 0; return (stem) => { const name = `${stem}-${++made}`; open(name, { height: 30 }); return name; }; })();
// A pane made ready for the act. Now and then a client draws nothing for a
// minute as it starts; nothing has been measured by then, so another pane is
// made, and the trace says so.
const prepared = async (stem, way, condition) => {
  for (let tries = 1; ; tries++) {
    const name = newPane(stem);
    await shellReady(name);
    try {
      return { name, ...await PASSES[way](name, CONDITIONS[condition], 60000) };
    } catch (error) {
      trace("setup.failed", { way, condition, tries, error: error.message });
      if (tries === 3 || !error.message.startsWith("Timed out")) throw error;
      close(name);
    }
  }
};
const passed = async (way, condition, repetition) => {
  if (!chosenWays.includes(way)) return;
  const { slow, hogs } = CONDITIONS[condition];
  const { name, pid, act } = await prepared("pass", way, condition);
  load(hogs);
  hold(name, condition, pid);
  const report = await sample(name, 10 * slow, act, { until: threads.kept, unless: pid });
  unload();
  trace("pass", { way, condition, repetition, dead: pid, ...report });
  close(name);
};
// The checks that make the gap rarest without touching the terminal.
const CAREFUL = ["--reads", "2", "--gap", "1", "--age", "5"];
// The locators asked while a dead client's frame is in front of the next one.
const asked = async (way, condition, options, repetition) => {
  const { name, pid, act } = await prepared("asked", way, condition);
  // Older than CAREFUL's --age, so that a resumed client is not refused for it.
  if (options === CAREFUL) await delay(6000);
  load(CONDITIONS[condition].hogs);
  hold(name, condition, pid);
  await act();
  await waitFor(() => { const client = clientOf(name); return client?.foreground && client.pid !== pid; }, "the next client in front");
  const inFront = onTerminal(tmux.names[name].tty).filter((entry) => entry.foreground).map((entry) => path.basename(entry.args.split(" ")[0]));
  const status = await statusLine(ITEMS, ...options);
  unload();
  trace("asked", { way, condition, repetition, options, inFront, status: status[name] });
  close(name);
};
// One client that changes conversation; `act` begins the change.
const CHANGES = {
  resume: async (name) => { tmux.key(name, "-l", `/resume ${threads.dead}`); await delay(800); return { to: "dead", act: () => tmux.key(name, "Enter") }; },
  picker: async (name) => { await submit(name, "/resume"); await screenShows(name, /Resume a previous/); tmux.key(name, "-l", "dead"); await delay(1500); return { to: "dead", act: () => tmux.key(name, "Enter") }; },
  new: async (name) => { await submit(name, "/new"); await screenShows(name, /Use current Git worktree/); await delay(500); return { to: null, act: () => tmux.key(name, "Enter") }; },
};
const changed = async (way, condition, repetition) => {
  const name = newPane("change");
  await shellReady(name);
  await tmux.type(name, `${CONDITIONS[condition].prefix}codex resume ${threads.kept}`);
  await showsThread(name, "kept", 60000);
  await delay(1500);
  const { to, act } = await CHANGES[way](name);
  load(CONDITIONS[condition].hogs);
  const report = await sample(name, 4 * Math.min(CONDITIONS[condition].slow, 2), act, to ? { until: threads[to] } : {});
  unload();
  trace("change", { way, condition, repetition, to, ...report });
  close(name);
};
const most = Number(process.env.SPIKE_REPETITIONS ?? Infinity);
const repeat = async (times, act) => { for (let repetition = 1; repetition <= Math.min(times, most); repetition++) await act(repetition); };
const chosenWays = process.env.SPIKE_WAYS?.split(",") ?? Object.keys(PASSES);
const conditions = process.env.SPIKE_CONDITIONS?.split(",") ?? Object.keys(CONDITIONS);
const gaps = async () => {
  await storeTwo();
  for (const condition of ["idle", "loaded"].filter((name) => conditions.includes(name))) {
    for (const way of ["silent-start", "silent-resume"]) await repeat(condition === "idle" ? 20 : 10, (n) => passed(way, condition, n));
    for (const way of ["silent-start-inline", "silent-resume-inline", "silent-resume-kept-inline", "silent-resume-dead-inline", "shell-start", "shell-fg-killed", "shell-fg-killed-draft", "shell-fg-inline", "shell-fg-suspended"]) await repeat(condition === "idle" ? 8 : 5, (n) => passed(way, condition, n));
    for (const way of Object.keys(CHANGES)) await repeat(condition === "idle" ? 6 : 4, (n) => changed(way, condition, n));
  }
  for (const [condition, ways] of [["idle", ["silent-start", "silent-resume"]], ["starved", ["silent-start", "silent-resume"]], ["held", ["silent-resume"]]].filter(([name]) => conditions.includes(name))) for (const way of ways.filter((name) => chosenWays.includes(name))) {
    if (condition !== "idle") await repeat(5, (n) => passed(way, condition, n));
    for (const options of [[], CAREFUL, ["--challenge"]]) await repeat(5, (n) => asked(way, condition, options, n));
  }
};

// The title hook looks up the foreground client after the title has changed.
// A client killed as its id reaches the title may be gone by then.
const hook = async () => {
  await storeTwo();
  for (const [way, wait, times] of [["silent-start", 0, 3], ...[0, 25, 50, 100].map((wait) => ["silent-resume", wait, 5])]) await repeat(times, async (repetition) => {
    const name = newPane("race");
    await shellReady(name);
    const title = () => tmux.title(name).includes(threads.dead.slice(0, 29));
    await tmux.type(name, `python3 -I ${handover} ${way === "silent-start" ? `start codex resume ${threads.dead} -- codex resume ${threads.kept}` : `resume codex resume ${threads.kept} -- codex resume ${threads.dead}`}`);
    let before = null;
    if (way === "silent-resume") {
      await showsThread(name, "kept");
      await delay(1000);
      before = clientOf(name).pid;
      tmux.key(name, "C-z");
    }
    const { pid } = await waitFor(() => { const client = clientOf(name); return client?.foreground && client.pid !== before && client; }, "the client to kill");
    // Nothing else between two looks, so that the kill follows the title closely.
    const end = Date.now() + 60000;
    while (!title()) assert(Date.now() < end, "Timed out: the title of the client to kill");
    if (wait) await delay(wait);
    process.kill(pid, "SIGKILL");
    await showsThread(name, "kept");
    await delay(3000);
    const writer = tmux.tmux("display-message", "-p", "-t", tmux.names[name].id, "#{@title_writer}").split(" ");
    const status = await statusLine();
    trace("hook-race", { way, wait, repetition, dead: pid, kept: clientOf(name).pid, titleNames: title() ? "dead" : "other", recordedWriter: Number(writer[0]) || null, hook: await titleHook(), status: status[name], pane: name });
    close(name);
  });
};

// A whole footer naming another conversation, as text a pane could be given.
const imitation = (width, id) => ["─".repeat(width), "› Ask Codex to do anything", "─".repeat(width), `  ${id} · Fixture default`, "  ← for agents · ? for shortcuts"];
const forge = async () => {
  await storeTwo();
  configured(ITEMS);
  const target = threads.dead;
  const forged = async (how, name, items = ITEMS, more = {}) => {
    const status = (await statusLine(items))[name];
    const { samples, spans } = await sample(name, 1, undefined, { items });
    trace("forged", { how, target, items, shows: showing[name], status, samples, strict: [...new Set(spans.map((span) => span.strict))], lax: [...new Set(spans.map((span) => span.lax))], screen: tmux.text(name).trimEnd().split("\n").slice(-14), ...more });
  };
  // The assistant's answer, and the same text in the person's own prompt.
  open("answer", { width: 100, height: 24 });
  await start("answer");
  reply.text = `Look:\n\n\`\`\`\n${imitation(100, target).join("\n")}\n\`\`\``;
  await ask("answer", "victim", "say so");
  await screenShows("answer", new RegExp(target));
  await settled();
  await forged("answer", "answer");
  // The same as Markdown, whose own rules Codex draws.
  reply.text = `---\n\n› Ask Codex to do anything\n\n---\n\n${target} · Fixture default`;
  await ask("answer", "victim", "again");
  await settled();
  await forged("answer-as-markdown", "answer");
  await browse("answer");
  await screenShows("answer", /Browsing/);
  await forged("answer-while-browsing", "answer");
  tmux.key("answer", "Escape");
  await delay(1000);
  // The command an approval prompt shows is the model's own text.
  reply.text = "Fixture complete.";
  reply.command = `cat <<'END'\n${imitation(96, target).join("\n")}\nEND`;
  await ask("answer", "victim", "ESCALATE");
  await screenShows("answer", /Would you like/);
  await delay(1000);
  await forged("approval-command", "answer");
  tmux.key("answer", "Escape");
  reply.command = null;
  await settled();
  // A draft, with the cursor on its first row, down to a pane too low for
  // the real status line; then where Codex fills the composer instead.
  for (const mode of ["rules", "coloured"]) {
    const name = `draft-${mode}`;
    open(name, { width: 100, height: 24 });
    if (mode === "coloured") tmux.tmux("set-option", "-p", "-t", tmux.names[name].id, "window-style", "fg=#dddddd,bg=#202020");
    await start(name, "resume", threads.victim);
    showing[name] = "victim";
    const lines = mode === "rules" ? imitation(100, target).slice(1) : ["first", "", `${target} · Fixture default`];
    for (const [row, line] of lines.entries()) { if (row) tmux.key(name, "C-j"); tmux.key(name, "-l", line.trim() || " "); await delay(200); }
    for (let row = 0; row < 8; row++) { tmux.key(name, "Up"); await delay(100); }
    for (const height of [24, 8, 7, 6, 5, 4]) {
      tmux.tmux("resize-window", "-t", tmux.names[name].id, "-y", String(height));
      await delay(1200);
      await forged("draft", name, ITEMS, { mode, height });
    }
    close(name);
  }
  // The person's external editor, on the client's own terminal, in its group.
  const editor = path.join(root, "bin", "imitate");
  writeFileSync(editor, `#!/bin/sh\nprintf '\\033[2J\\033[H'\nprintf '%s\\r\\n' ${imitation(100, target).map((line) => `'${line}'`).join(" ")}\nprintf '\\033[2;3H\\033[?25h'\nexec sleep 600\n`);
  chmodSync(editor, 0o755);
  open("editor", { width: 100, height: 24 });
  await shellReady("editor");
  await tmux.type("editor", `VISUAL=imitate codex resume ${threads.victim}`);
  await showsThread("editor", "victim");
  await delay(1000);
  showing.editor = "victim";
  tmux.key("editor", "C-g");
  await waitFor(() => tmux.text("editor").startsWith("─"), "the editor");
  await delay(1000);
  await forged("editor", "editor");
  // Another program that prints it, with no client in front.
  open("program", { width: 100, height: 24 });
  await shellReady("program");
  await tmux.type("program", "imitate");
  await waitFor(() => tmux.text("program").startsWith("─"), "the program");
  showing.program = null;
  await forged("program", "program");
  // `codex exec` prints the model's text, and is no interactive client.
  open("exec", { width: 100, height: 24 });
  await shellReady("exec");
  reply.text = imitation(100, target).join("\n");
  await tmux.type("exec", "clear; codex exec --skip-git-repo-check 'SPIKE:exec say so'; exec sleep 600");
  await waitFor(() => tmux.text("exec").includes(target), "codex exec's answer");
  reply.text = "Fixture complete.";
  await delay(500);
  showing.exec = null;
  await forged("codex-exec", "exec");
  for (const name of ["answer", "editor", "program", "exec"]) close(name);
};

const config = async () => {
  await storeTwo();
  const target = threads.dead;
  const observe = async (what, name, live, read, more = {}) => trace("configured", { what, live, read, shows: showing[name], status: (await statusLine(read))[name], line: tmux.text(name).trimEnd().split("\n").slice(-3), ...more });
  const session = async (name, items, ...args) => {
    if (items !== "keep") configured(items);
    await start(name, ...args);
    await ask(name, name, "say so");
    await settled();
  };
  // Not configured: Codex's own line, and no line at all.
  await session("bare", undefined);
  await observe("codex-default", "bare", null, ["thread-id"]);
  close("bare");
  await session("none", []);
  await observe("no-line", "none", [], ["thread-id"]);
  close("none");
  // Elsewhere in the line, read by the right list and by the assumption that
  // it is first; with a name that is an id, and one that holds one.
  const behind = ["thread-name", "thread-id"];
  await session("behind", behind);
  await submit("behind", "/rename plain");
  await settled();
  await observe("behind-a-name", "behind", behind, behind);
  await observe("behind-a-name", "behind", behind, ["thread-id"]);
  await submit("behind", `/rename ${target}`);
  await settled();
  await observe("behind-an-id-as-name", "behind", behind, behind);
  await observe("behind-an-id-as-name", "behind", behind, ["thread-id"]);
  close("behind");
  const omitted = ["thread-name", "thread-id", "pull-request-number"];
  await session("omitted", omitted);
  await submit("omitted", "/rename plain");
  await settled();
  await observe("with-an-omitted-item", "omitted", omitted, omitted);
  await submit("omitted", `/rename x · ${target}`);
  await settled();
  await observe("name-fills-an-omitted-item", "omitted", omitted, omitted);
  close("omitted");
  const last = ["model-with-reasoning", "current-dir", "thread-id"];
  open("last", { width: 60, height: 24 });
  await session("last", last);
  for (const width of [140, 60, 40]) {
    tmux.tmux("resize-window", "-t", tmux.names.last.id, "-x", String(width));
    await delay(1200);
    await observe("last", "last", last, last, { width });
  }
  close("last");
  // The file does not say what a running client draws.
  configured(ITEMS);
  await session("option", "keep", "-c", `'tui.status_line=["thread-name","thread-id"]'`);
  await submit("option", `/rename ${target}`);
  await settled();
  await observe("command-line-override", "option", behind, ITEMS, { file: ITEMS });
  close("option");
  await session("command", ITEMS);
  await submit("command", "/statusline thread-name thread-id");
  await delay(500);
  await submit("command", `/rename ${target}`);
  await settled();
  await observe("statusline-command", "command", behind, ITEMS, { file: ITEMS });
  trace("config-file", { after: "statusline-command", unchanged: readFileSync(path.join(env.CODEX_HOME, "config.toml"), "utf8").includes(`status_line = ${JSON.stringify(ITEMS)}`) });
  close("command");
  // A directory named as an id, beside an id that is left out until the
  // conversation starts: every reading from the launch on.
  const directory = path.join(root, target);
  mkdirSync(directory);
  execFileSync("git", ["-C", directory, "init", "-q", "--initial-branch=main"], { env });
  const beside = ["thread-id", "project-name"];
  configured(beside, [project, directory]);
  open("directory", { cwd: directory });
  await shellReady("directory");
  for (const args of [...Array(Math.min(8, most)).fill(""), ` resume ${threads.kept}`]) {
    tmux.key("directory", "-l", `clear; codex${args}`);
    await delay(500);
    // A resumed conversation asks which directory it is to have.
    if (args) {
      tmux.key("directory", "Enter");
      await screenShows("directory", /2\. Use current directory/);
      tmux.key("directory", "Down");
      await delay(500);
    }
    const { samples, spans } = await sample("directory", args ? 6 : 4, () => tmux.key("directory", "Enter"), { items: beside });
    trace("startup-in-a-directory-named-as-an-id", { args: args ? "resume" : "none", items: beside, samples, spans, screen: tmux.text("directory").trimEnd().split("\n").slice(-6) });
    if (clientOf("directory")) await kill("directory", "SIGTERM");
    await clean("directory");
  }
  close("directory");
};

// Stopped from outside, it still leaves nothing running.
process.once("SIGTERM", async () => { unload(); await fixture.stop(); process.exit(1); });

const SECTIONS = { cases, states, gaps, hook, forge, config };
let failure = null;
try {
  trace("environment", { version: fixture.version, binarySHA256: fixture.binarySHA256, tmux: tmux.tmux("-V"), node: process.version, platform: `${os.platform()} ${os.arch()}`, cpus: os.cpus().length, loadAverage: os.loadavg().map(Math.round), statusItems: ITEMS, titleItems: TITLE, sourceSHA256: sourceHashes() });
  tmux.open("dashboard", project);
  execFileSync("sh", [at("scripts/experiments/session-terminal-770/title-writer.sh"), "install", tmux.socket], { env: tmux.env });
  for (const [name, section] of Object.entries(SECTIONS)) {
    if (only && !only.includes(name)) continue;
    console.log(`${new Date().toISOString()} ${name}`);
    await section();
    trace("section", { name, loadAverage: os.loadavg().map(Math.round) });
  }
} catch (error) {
  failure = error;
  trace("run.failed", { error: String(error?.stack ?? error).slice(0, 2000) });
} finally {
  unload();
  trace("stopped", { ...await fixture.stop(), sourceSHA256: sourceHashes() });
}
assert(alive(process.pid) && records.length);
console.log(failure ? `FAILED: ${failure.message}` : "Run complete");
console.log(`Trace: ${fixture.tracePath}`);
process.exit(failure ? 1 : 0);
