"""The managed OpenCode plugin, driven in Node.js against a fake server and a stub helper.

The helper's decisions are tested in ``test_opencode``; these tests hold the
plugin to what ADR 0090 makes its own: it observes OpenCode v2 only, admits
each event once across every instance of one server, routes a child's
activity to its root and a move by where its session was, prepares every
shell, marks the server unobserved when its last instance goes, recovers a
deletion no instance received, and bounds its queues and helpers; and to
what ADR 0218 adds, the catch-up of the turns already running when it loads;
to what ADR 0219 adds, the permission asks it publishes and settles; to what
ADR 0244 adds, the moves made while no instance was loaded; to what ADR 0251
adds, the turns that ended in that time; and to what ADR 0265 adds, the message
that tells a session its Agent Run is orphaned.
The fake server's events, sessions and errors take the shapes the #405 trace
recorded at OpenCode 2.0.22; a missing session's error is also given the tag
OpenCode 2.6.0 renamed it to (#759), and a session's execution times and
`wait` behave as the #526 trace recorded at 2.6.7, except that a turn of
another process on the same data is OpenCode's source's, and so are the times of a
reverted session. A permission event's shape is the #527 trace's, at 2.6.7.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from dashpot.sessions.harnesses import (
    OPENCODE_REFUSAL_VARIABLE,
    OPENCODE_V1_REFUSAL,
    opencode_shell_refusal,
)
from dashpot.sessions.integrate.opencode_plugin import render_plugin

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")

# Answers like the helper: a registration with the roots in STUB_SESSIONS,
# anything else accepted, after STUB_DELAY_MS (only for an event of
# STUB_SLOW_TYPE, when that is set), save that it never answers the first
# publication of an event of STUB_LOSE_FIRST, or the first request of that
# kind, nor any request of STUB_REFUSED_KIND. It answers a missed end with
# STUB_ENDED_RESULT, when that is set, and a question whether a run is orphaned
# with the message in STUB_CONTEXT. STUB_SLOW_TYPE may name a kind too. Each
# invocation is logged with when it started, so a test can read what the plugin
# sent and when.
STUB = """#!/usr/bin/env node
import { appendFileSync, existsSync, readFileSync } from "node:fs";
const started = Date.now();
const logged = () => (existsSync(process.env.STUB_LOG) ? readFileSync(process.env.STUB_LOG, "utf8") : "");
let input = "";
process.stdin.on("data", (chunk) => (input += chunk));
process.stdin.on("end", () => {
  const request = JSON.parse(input);
  const lose = process.env.STUB_LOSE_FIRST ?? null;
  const lost =
    request.kind === process.env.STUB_REFUSED_KIND ||
    (request.event?.type === lose && !logged().includes(request.event.id)) ||
    (request.kind === lose && !logged().includes(`"kind":"${lose}"`));
  appendFileSync(process.env.STUB_LOG, JSON.stringify({ ...request, started }) + "\\n");
  const answer =
    request.kind === "register"
      ? { result: "accepted", sessions: JSON.parse(process.env.STUB_SESSIONS ?? "[]") }
      : { result: (request.kind === "ended" && process.env.STUB_ENDED_RESULT) || "accepted" };
  if (request.kind === "orphaned" && process.env.STUB_CONTEXT) answer.context = process.env.STUB_CONTEXT;
  if (lost) process.exit(1);
  const slow = process.env.STUB_SLOW_TYPE;
  const delay = slow && (request.event?.type ?? request.kind) !== slow ? 0 : Number(process.env.STUB_DELAY_MS ?? 0);
  setTimeout(() => console.log(JSON.stringify(answer)), delay);
});
"""

DRIVER = """
import { appendFileSync, existsSync, readFileSync } from "node:fs";
const { default: plugin } = await import(process.argv[2]);
const scenario = process.argv[3];
const sleep = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
const at = (directory) => ({ directory });

// The server: its sessions, the sessions whose read fails, and every
// instance's event subscription, each of which receives every event. A
// session's `busy` and `idle` are the times of its latest execution's start
// and end, and `running` says that this process runs it, so a `wait` for it
// is pending until `end` resolves it.
const sessions = new Map([["ses_root", { location: "/repo" }]]);
const broken = new Set();
const unwaitable = new Set();
const unplaced = new Set();
const slow = new Set();
// What a scenario makes happen while a session is being read.
let reading = null;
const subscribers = new Set();
const shellHooks = [];
// What a plugin added for a session's model to read, and the hooks that
// OpenCode awaits before it admits a prompt and after each tool call.
const synthetics = [];
const sessionHooks = [];
const toolHooks = [];
const awaited = async (hooks, name, sessionID, input = {}) => {
  const started = Date.now();
  for (const hook of hooks) if (hook.name === name) await hook.run({ sessionID, ...input });
  return Date.now() - started;
};
const prompt = (sessionID, delivery = "steer") => awaited(sessionHooks, "prompt", sessionID, { delivery });
const toolDone = (sessionID) => awaited(toolHooks, "execute.after", sessionID);
const stream = (signal) => {
  const buffer = [];
  let wake = null;
  const subscriber = (event) => {
    buffer.push(event);
    wake?.();
  };
  subscribers.add(subscriber);
  return (async function* () {
    try {
      while (!signal.aborted) {
        if (buffer.length) {
          yield buffer.shift();
          continue;
        }
        await new Promise((resolve) => {
          wake = resolve;
          signal.addEventListener("abort", resolve, { once: true });
        });
        wake = null;
      }
    } finally {
      subscribers.delete(subscriber);
    }
  })();
};
const waits = new Set();
let aborted = 0;
const infoOf = (id) => {
  const { location, parentID, created = 1, busy, idle, revert } = sessions.get(id);
  return { id, location: at(location), ...(parentID ? { parentID } : {}), ...(revert ? { revert } : {}), time: { created, updated: created, busy, idle } };
};
const context = (directory, version = "2.0.22") => ({
  app: version === null ? undefined : { name: "cli", version, channel: "latest" },
  location: at(directory),
  session: {
    ...(process.env.STUB_NO_SYNTHETIC
      ? {}
      : {
          // Added only once it has answered, as a stored message is.
          synthetic: async (message) => {
            await sleep(50);
            synthetics.push(message);
            if (process.env.STUB_SYNTHETIC_FAILS) throw new Error("connection reset");
          },
        }),
    ...(process.env.STUB_NO_SESSION_HOOK ? {} : { hook: async (name, run) => sessionHooks.push({ name, run }) }),
    ...(process.env.STUB_NO_LISTING
      ? {}
      : {
          list: async ({ directory }) => {
            if (process.env.STUB_LISTING_FAILS) throw new Error("connection reset");
            if (process.env.STUB_LISTING_HANGS) return new Promise(() => {});
            return { data: [...sessions].filter(([, known]) => known.location === directory).map(([id]) => infoOf(id)) };
          },
        }),
    wait: ({ sessionID }, { signal } = {}) => {
      if (unwaitable.has(sessionID)) return Promise.reject(new Error("connection reset"));
      if (!sessions.get(sessionID)?.running) return Promise.resolve();
      signal?.addEventListener("abort", () => aborted++);
      return new Promise((resolve) => waits.add({ sessionID, resolve }));
    },
    get: async ({ sessionID }) => {
      if (reading) await reading(sessionID);
      if (broken.has(sessionID)) throw new Error("connection reset");
      if (slow.has(sessionID)) await sleep(2000);
      const known = sessions.get(sessionID);
      if (!known) throw Object.assign(new Error(""), { _tag: process.env.STUB_NOT_FOUND ?? "Session.NotFoundError", sessionID });
      return unplaced.has(sessionID) ? { ...infoOf(sessionID), location: undefined } : infoOf(sessionID);
    },
  },
  permission: {
    list: async ({ sessionID }) => {
      if (process.env.STUB_ASKS_FAIL) throw new Error("connection reset");
      return [...asks].filter(([, ask]) => ask.sessionID === sessionID).map(([id]) => ({ id, sessionID }));
    },
  },
  event: { subscribe: ({ signal }) => stream(signal) },
  shell: { hook: async (name, run) => shellHooks.push({ name, run }) },
  ...(process.env.STUB_NO_SESSION_HOOK ? {} : { tool: { hook: async (name, run) => toolHooks.push({ name, run }) } }),
});
let events = 0;
const sequences = new Map();
const emit = (type, sessionID, { location, data = {}, created = Date.now() } = {}) => {
  const seq = (sequences.get(sessionID) ?? -1) + 1;
  sequences.set(sessionID, seq);
  const event = {
    id: `evt_${++events}`,
    created,
    type,
    durable: { aggregateID: sessionID, seq, version: 1 },
    ...(location ? { location: at(location) } : {}),
    data: { sessionID, ...data },
  };
  for (const subscriber of subscribers) subscriber(event);
};
// The asks open now, and a permission event, which has no durable sequence.
const asks = new Map();
const broadcast = (type, location, data) => {
  const event = { id: `evt_${++events}`, created: Date.now(), type, ...(location ? { location: at(location) } : {}), data };
  for (const subscriber of subscribers) subscriber(event);
};
const ask = (id, sessionID, { location = "/repo", source = { type: "tool", id: "call_1", messageID: "msg_1" } } = {}) => {
  asks.set(id, { sessionID });
  broadcast("permission.asked", location, { id, sessionID, action: "bash", resources: ["ls"], save: [], ...(source ? { source } : {}) });
};
const reply = (requestID, sessionID, answer = "once") => {
  asks.delete(requestID);
  broadcast("permission.replied", null, { requestID, sessionID, reply: answer });
};
// End a running session's execution, as the server does: its recorded time,
// the event, and then every `wait` for it.
const end = (sessionID) => {
  const known = sessions.get(sessionID);
  Object.assign(known, { idle: Date.now(), running: false });
  emit("session.execution.succeeded", sessionID, { created: known.idle });
  for (const waiting of waits) if (waiting.sessionID === sessionID) waiting.resolve();
};
// The requests logged so far. A helper may be writing its line as this reads,
// so text after the last newline is left for the next read.
const logged = () => {
  if (!existsSync(process.env.STUB_LOG)) return [];
  const log = readFileSync(process.env.STUB_LOG, "utf8");
  return log.slice(0, log.lastIndexOf("\\n") + 1).split("\\n").filter(Boolean).map(JSON.parse);
};
const until = async (done, milliseconds = 8000) => {
  const deadline = Date.now() + milliseconds;
  while (!done(logged()) && Date.now() < deadline) await sleep(20);
};
const count = (kind) => (requests) => requests.filter((request) => request.kind === kind).length;
const shell = async (env) => {
  const started = Date.now();
  for (const hook of shellHooks) if (hook.name === "create.before") await hook.run({ command: "true", cwd: "/repo", env });
  return { env, elapsed: Date.now() - started };
};

const result = {};
if (scenario === "guard") {
  const cleanups = [await plugin.setup(context("/repo", "1.18.30")), await plugin.setup(context("/repo", null))];
  emit("session.execution.started", "ses_root");
  await sleep(300);
  for (const cleanup of cleanups) await cleanup();
  // OpenCode 1.x loads the `server` entry, and prepares every shell with it.
  const v1 = await plugin.server({ directory: "/repo" });
  // Inherited from an enclosing OpenCode v2 model's shell, whose claim this is not.
  const prepared = {
    env: {
      PATH: "/bin",
      DASHPOT_AGENT_SESSION: "codex:outer",
      CLAUDE_PID: "7",
      OPENCODE_SESSION_ID: "ses_outer",
      OPENCODE: "1",
      DASHPOT_OPENCODE_PID: "4100",
    },
  };
  await v1["shell.env"]({ cwd: "/repo" }, prepared);
  await v1["shell.env"]({ cwd: "/repo" }, {});
  result.v1 = { hooks: Object.keys(v1), env: prepared.env };
  result.id = plugin.id;
  result.cleanups = cleanups.map((cleanup) => typeof cleanup);
  result.hooks = shellHooks.length;
  result.subscribers = subscribers.size;
} else if (scenario === "shell") {
  const cleanup = await plugin.setup(context("/repo"));
  result.model = await shell({
    PATH: "/bin",
    OPENCODE_SESSION_ID: "ses_root",
    OPENCODE: "1",
    DASHPOT_AGENT_SESSION: "codex:outer",
    CODEX_THREAD_ID: "t",
    CLAUDE_CODE_SESSION_ID: "c",
    CLAUDE_PID: "7",
    // Inherited from an enclosing OpenCode v1 shell.
    DASHPOT_OPENCODE_REFUSAL: "opencode-v1",
  });
  result.user = await shell({ PATH: "/bin" });
  result.pid = process.pid;
  result.hooks = shellHooks.map((hook) => hook.name);
  await cleanup();
} else if (scenario === "orphaned") {
  // Two instances of one server, each of whose hooks OpenCode may run.
  const cleanups = [await plugin.setup(context("/repo")), await plugin.setup(context("/repo"))];
  sessions.set("ses_resumed", { location: "/repo/wt" });
  sessions.set("ses_child", { location: "/repo", parentID: "ses_root" });
  for (const id of ["ses_new", "ses_fork"]) sessions.set(id, { location: "/repo" });
  emit("session.created", "ses_new", { location: "/repo", data: { location: at("/repo") } });
  emit("session.forked", "ses_fork", { location: "/repo", data: { parentID: "ses_root" } });
  await until((requests) => count("event")(requests) >= 2);
  result.first = await prompt("ses_root");
  result.again = await prompt("ses_root");
  await toolDone("ses_root");
  // A turn a restarted server resumed has no prompt, only tool calls.
  await toolDone("ses_resumed");
  await prompt("ses_resumed");
  for (const id of ["ses_child", "ses_new", "ses_fork", "ses_unknown", undefined, "not a session"]) {
    await prompt(id);
    await toolDone(id);
  }
  // Past a late answer, and then the session's own events.
  await sleep(Number(process.env.STUB_DELAY_MS ?? 0));
  emit("session.execution.started", "ses_root");
  await until((requests) => count("event")(requests) >= 3);
  result.synthetics = synthetics;
  for (const cleanup of cleanups) await cleanup();
} else if (scenario === "orphaned-at-once") {
  // Two prompts and a tool call of one session while the question is open.
  // Each answers what had been added when OpenCode would go on.
  const cleanups = [await plugin.setup(context("/repo")), await plugin.setup(context("/repo"))];
  sessions.set("ses_resumed", { location: "/repo" });
  const added = async (hook) => {
    await hook;
    return synthetics.length;
  };
  result.added = await Promise.all([prompt("ses_root"), prompt("ses_root"), toolDone("ses_root")].map(added));
  result.resumed = await added(toolDone("ses_resumed"));
  for (const cleanup of cleanups) await cleanup();
} else if (scenario === "orphaned-later") {
  // A prompt whose message would be lost or answered by itself asks nothing,
  // and leaves the question to the next hook.
  const cleanup = await plugin.setup(context("/repo"));
  sessions.set("ses_undone", { location: "/repo", revert: { messageID: "msg_1" } });
  result.added = [];
  const after = async (hook) => {
    await hook;
    result.added.push(synthetics.length);
  };
  await after(prompt("ses_root", "queue"));
  await after(toolDone("ses_root"));
  await after(prompt("ses_undone"));
  delete sessions.get("ses_undone").revert;
  await after(toolDone("ses_undone"));
  await cleanup();
} else if (scenario === "orphaned-begun") {
  // No instance was loaded as these sessions were created, so their events
  // were missed. Each takes its first prompt, and a tool call in that turn.
  const cleanup = await plugin.setup(context("/repo"));
  const now = Date.now();
  sessions.set("ses_begun", { location: "/repo", created: now });
  sessions.set("ses_begun_queued", { location: "/repo", created: now });
  // Another server sharing the database ran these since this one started.
  sessions.set("ses_running", { location: "/repo", created: now, busy: now });
  sessions.set("ses_ended", { location: "/repo", created: now, idle: now });
  // This one was created before the server started, and never ran.
  sessions.set("ses_older", { location: "/repo", created: now - 3600000 });
  for (const id of ["ses_begun", "ses_begun_queued", "ses_running", "ses_ended", "ses_older"]) {
    await prompt(id, id === "ses_begun_queued" ? "queue" : "steer");
    sessions.get(id).busy = Date.now();
    await toolDone(id);
  }
  await cleanup();
} else if (scenario === "shell-wait") {
  const cleanup = await plugin.setup(context("/repo"));
  await until(count("register"));
  emit("session.execution.started", "ses_root");
  await sleep(50);
  result.model = await shell({ OPENCODE_SESSION_ID: "ses_root", OPENCODE: "1" });
  await cleanup();
} else if (scenario === "route") {
  // Two instances, at two locations of one server.
  const cleanups = [await plugin.setup(context("/repo")), await plugin.setup(context("/repo/wt"))];
  sessions.set("ses_child", { location: "/repo", parentID: "ses_root" });
  sessions.set("ses_late", { location: "/repo", parentID: "ses_child" });
  sessions.set("ses_fork", { location: "/repo" });
  emit("session.created", "ses_root", { location: "/repo", data: { location: at("/repo") } });
  emit("session.execution.started", "ses_root");
  emit("session.created", "ses_child", { location: "/repo", data: { location: at("/repo"), parentID: "ses_root" } });
  emit("session.execution.started", "ses_child");
  // A fork names its source as `parentID`, and is a root.
  emit("session.forked", "ses_fork", { location: "/repo", data: { parentID: "ses_root" } });
  emit("session.execution.interrupted", "ses_root", { data: { reason: "user" } });
  emit("session.moved", "ses_root", { location: "/repo", data: { location: at("/other") } });
  emit("session.execution.started", "ses_root");
  // A grandchild whose creation no instance received is read from OpenCode,
  // and routed to where its root is.
  emit("session.execution.started", "ses_late");
  emit("session.deleted", "ses_child");
  // Neither a session OpenCode does not have nor an event Dashpot does not
  // publish is sent.
  emit("session.execution.started", "ses_unknown");
  emit("session.status", "ses_root", { data: { status: { type: "busy" } } });
  await until((requests) => count("event")(requests) >= 10);
  await sleep(200);
  for (const cleanup of cleanups) await cleanup();
} else if (scenario === "child-after-move") {
  const cleanup = await plugin.setup(context("/repo"));
  await until(count("register"));
  emit("session.created", "ses_root", { location: "/repo", data: { location: at("/repo") } });
  emit("session.created", "ses_child", { location: "/repo", data: { location: at("/repo"), parentID: "ses_root" } });
  emit("session.moved", "ses_root", { location: "/repo", data: { location: at("/repo/wt") } });
  emit("session.execution.started", "ses_child");
  await until((requests) => count("event")(requests) >= 4);
  await cleanup();
} else if (scenario === "cleanup") {
  const cleanups = [await plugin.setup(context("/repo")), await plugin.setup(context("/repo/wt"))];
  emit("session.execution.started", "ses_root");
  await until(count("event"));
  await cleanups[0]();
  result.afterFirst = logged().map((request) => request.kind);
  await cleanups[1]();
  result.afterLast = logged().map((request) => request.kind);
  // A server's next instance publishes only after the marking.
  const next = await plugin.setup(context("/repo"));
  emit("session.execution.succeeded", "ses_root");
  await until(count("event"));
  await until((requests) => count("event")(requests) >= 2);
  await next();
} else if (scenario === "log-partial-line") {
  // Each read of the log finds more of its second line, as a helper writes it.
  const line = JSON.stringify({ kind: "event" }) + "\\n";
  appendFileSync(process.env.STUB_LOG, line + line.slice(0, 8));
  const rest = [line.slice(8, -1), "\\n"];
  result.seen = [];
  await until((requests) => {
    result.seen.push(requests.length);
    if (rest.length) appendFileSync(process.env.STUB_LOG, rest.shift());
    return requests.length >= 2;
  });
} else if (scenario === "log-not-json") {
  appendFileSync(process.env.STUB_LOG, "not JSON\\n");
  await until(count("event"));
} else if (scenario === "recover") {
  sessions.set("ses_alive", { location: "/repo" });
  broken.add("ses_broken");
  // OpenCode no longer has it, but does not answer in time.
  slow.add("ses_slow");
  const cleanup = await plugin.setup(context("/repo"));
  await until((requests) => count("gone")(requests) >= 2);
  // Past the slow session's 500 ms read.
  await sleep(1000);
  await cleanup();
} else if (scenario === "queue") {
  const cleanup = await plugin.setup(context("/repo"));
  for (let step = 0; step < 20; step++) {
    emit(step % 2 ? "session.execution.succeeded" : "session.execution.started", "ses_root");
  }
  await until((requests) => count("event")(requests) >= 16);
  await sleep(300);
  await cleanup();
} else if (scenario === "helpers") {
  const cleanup = await plugin.setup(context("/repo"));
  await until(count("register"));
  for (let session = 0; session < 10; session++) {
    sessions.set(`ses_${session}`, { location: "/repo" });
    emit("session.execution.started", `ses_${session}`);
  }
  await until((requests) => count("event")(requests) >= 10);
  await cleanup();
} else if (scenario === "catch-up") {
  // What a restarted server holds when it loads the plugin: a root it
  // resumed, one that is idle, one whose times name a turn this process does
  // not run, one whose end is recorded while a `wait` for it is still pending,
  // one never prompted, the resumed root's child, and a resumed root elsewhere.
  const busy = Date.now() - 1000;
  sessions.set("ses_root", { location: "/repo", busy, idle: busy - 5000, running: true });
  sessions.set("ses_idle", { location: "/repo", busy: busy - 9000, idle: busy - 8000 });
  sessions.set("ses_foreign", { location: "/repo", busy });
  sessions.set("ses_ending", { location: "/repo", busy, idle: busy + 900, running: true });
  sessions.set("ses_unprompted", { location: "/repo" });
  sessions.set("ses_child", { location: "/repo", parentID: "ses_root", busy, running: true });
  sessions.set("ses_elsewhere", { location: "/elsewhere", busy, running: true });
  const cleanups = [await plugin.setup(context("/repo")), await plugin.setup(context("/repo"))];
  await until(count("busy"));
  await sleep(500);
  // Neither its start arriving late nor another instance publishes it again.
  emit("session.execution.started", "ses_root", { created: busy });
  cleanups.push(await plugin.setup(context("/repo")));
  await sleep(500);
  end("ses_root");
  emit("session.execution.started", "ses_root");
  await until((requests) => count("event")(requests) >= 2);
  await sleep(200);
  for (const cleanup of cleanups) await cleanup();
  result.aborted = aborted;
} else if (scenario === "catch-up-raced") {
  const busy = Date.now() - 1000;
  for (const id of ["ses_root", "ses_settling", "ses_unheard", "ses_superseded", "ses_replaced", "ses_moved", "ses_moving", "ses_placed", "ses_drifted", "ses_deleted"]) {
    sessions.set(id, { location: "/repo", busy, running: true });
  }
  const move = (id) => {
    sessions.get(id).location = "/repo/wt";
    emit("session.moved", id, { location: "/repo", data: { location: at("/repo/wt") } });
  };
  // Two move while their second read is answered from before the move: when
  // it is done, one is not placed yet, and one is.
  reading = async (id) => {
    if (id !== "ses_moving" && id !== "ses_placed") return;
    if (sessions.get(id).location !== "/repo") return sleep(id === "ses_moving" ? 100 : 0);
    setTimeout(() => move(id), 0);
    await sleep(20);
    sessions.get(id).location = "/repo";
    setTimeout(() => (sessions.get(id).location = "/repo/wt"), 5);
  };
  const cleanup = await plugin.setup(context("/repo"));
  await sleep(50);
  // While catch-up asks: one ends; one ends before its times and `wait` say
  // so; one ends, and one ends and starts again, before any event says so;
  // one ends and starts again; one moves; one moves with its event late; and
  // one is deleted.
  end("ses_root");
  emit("session.execution.succeeded", "ses_settling");
  sessions.get("ses_unheard").idle = Date.now();
  sessions.get("ses_superseded").busy = Date.now();
  end("ses_replaced");
  Object.assign(sessions.get("ses_replaced"), { busy: Date.now() + 1, running: true });
  emit("session.execution.started", "ses_replaced", { created: sessions.get("ses_replaced").busy });
  move("ses_moved");
  sessions.get("ses_drifted").location = "/repo/wt";
  sessions.delete("ses_deleted");
  await sleep(500);
  move("ses_drifted");
  await sleep(500);
  await cleanup();
} else if (scenario === "catch-up-seen") {
  // A turn this server's instances saw start, and a reload while it runs.
  const first = await plugin.setup(context("/repo"));
  await until(count("register"));
  const busy = Date.now();
  sessions.set("ses_root", { location: "/repo", busy, running: true });
  emit("session.execution.started", "ses_root", { created: busy });
  await until(count("event"));
  await first();
  const second = await plugin.setup(context("/repo"));
  await until((requests) => count("register")(requests) >= 2);
  await sleep(800);
  await second();
} else if (scenario === "catch-up-reload") {
  // A turn this server's instances saw start, and one that began while none
  // listened: a reload that sets the next instance up before the last one's
  // cleanup marks anything.
  const first = await plugin.setup(context("/repo"));
  const busy = Date.now();
  sessions.set("ses_root", { location: "/repo", busy, running: true });
  emit("session.execution.started", "ses_root", { created: busy });
  await until(count("event"));
  // An admitted publication keeps the cleanup from marking until it is done.
  emit("session.execution.started", "ses_other", { created: busy });
  sessions.set("ses_other", { location: "/repo", busy, running: true });
  await sleep(50);
  const cleaning = first();
  sessions.set("ses_missed", { location: "/repo", busy: Date.now(), running: true });
  const second = await plugin.setup(context("/repo"));
  await cleaning;
  await until(count("busy"));
  await sleep(500);
  // The caught-up turn's end is missed too, and its next start is published.
  emit("session.execution.started", "ses_missed", { created: Date.now() + 1 });
  await until((requests) => count("event")(requests) >= 3);
  await second();
} else if (scenario === "catch-up-gone") {
  // The instance is cleaned up before it has finished asking.
  sessions.set("ses_root", { location: "/repo", busy: Date.now() - 1000, running: true });
  const cleanup = await plugin.setup(context("/repo"));
  await sleep(50);
  await cleanup();
  await sleep(500);
} else if (scenario === "catch-up-older-registry") {
  // The registry a plugin from before catch-up left in a reloaded server.
  globalThis[Symbol.for("dashpot.opencode.registry.v2")] = {
    live: new Map(), seen: new Map(), sessions: new Map(), queues: new Map(), pending: new Set(),
    routed: new Set(), helpers: 0, waiters: [], barrier: Promise.resolve(),
  };
  sessions.set("ses_root", { location: "/repo", busy: Date.now() - 1000, running: true });
  const cleanup = await plugin.setup(context("/repo"));
  await until(count("busy"));
  end("ses_root");
  await until(count("event"));
  await cleanup();
} else if (scenario === "catch-up-shell") {
  sessions.set("ses_root", { location: "/repo", busy: Date.now() - 1000, running: true });
  const cleanup = await plugin.setup(context("/repo"));
  result.model = await shell({ OPENCODE_SESSION_ID: "ses_root", OPENCODE: "1" });
  result.answered = Date.now();
  await cleanup();
} else if (scenario === "catch-up-failed") {
  sessions.set("ses_root", { location: "/repo", busy: Date.now() - 1000, running: true });
  if (process.env.STUB_READ_FAILS) broken.add("ses_root");
  const cleanup = await plugin.setup(context("/repo"));
  // Past the time a shell would wait for a catch-up that never answers.
  await sleep(process.env.STUB_LISTING_HANGS ? 3300 : 500);
  broken.clear();
  result.shell = await shell({ OPENCODE_SESSION_ID: "ses_root", OPENCODE: "1" });
  end("ses_root");
  await until(count("event"));
  await cleanup();
} else if (scenario === "asks") {
  const cleanups = [await plugin.setup(context("/repo")), await plugin.setup(context("/repo/wt"))];
  emit("session.created", "ses_root", { location: "/repo", data: { location: at("/repo") } });
  emit("session.created", "ses_child", { location: "/repo", data: { location: at("/repo"), parentID: "ses_root" } });
  emit("session.execution.started", "ses_root");
  ask("per_root", "ses_root");
  ask("per_child", "ses_child");
  reply("per_child", "ses_child");
  // Made over HTTP, by no tool call: neither it nor its answer is published.
  ask("per_http", "ses_root", { source: null });
  reply("per_http", "ses_root");
  // Its own turn's end is what ends the root's ask: an answer after it is late.
  emit("session.execution.interrupted", "ses_root", { data: { reason: "user" } });
  reply("per_root", "ses_root", "reject");
  // Neither names an ask Dashpot can keep.
  ask("per bad", "ses_root");
  ask("per_bad_session", "ses root");
  emit("session.execution.started", "ses_root");
  await until((requests) => count("event")(requests) >= 8);
  await sleep(300);
  for (const cleanup of cleanups) await cleanup();
} else if (scenario === "asks-reload") {
  // A reload, with an instance at another location still up: of the asks the
  // reloaded location had, one was cancelled with no instance hearing it, one
  // is still open, and one is another location's.
  const other = await plugin.setup(context("/repo/wt"));
  const first = await plugin.setup(context("/repo"));
  sessions.set("ses_other", { location: "/repo/wt" });
  emit("session.created", "ses_root", { location: "/repo", data: { location: at("/repo") } });
  emit("session.created", "ses_child", { location: "/repo", data: { location: at("/repo"), parentID: "ses_root" } });
  ask("per_lost", "ses_child");
  ask("per_open", "ses_root");
  ask("per_elsewhere", "ses_other", { location: "/repo/wt" });
  await until((requests) => count("event")(requests) >= 5);
  await first();
  asks.delete("per_lost");
  asks.delete("per_elsewhere");
  const second = await plugin.setup(context("/repo"));
  await sleep(1000);
  // The one still open is answered as any other.
  reply("per_open", "ses_root");
  await sleep(500);
  await second();
  await other();
} else if (scenario === "asks-burst") {
  // More asks than a root's queue admits, opened a few at a time and all
  // answered at once, as one `always` can, just before the turn ends.
  const cleanup = await plugin.setup(context("/repo"));
  emit("session.created", "ses_root", { location: "/repo", data: { location: at("/repo") } });
  for (let step = 0; step < 20; step++) {
    ask(`per_${step}`, "ses_root");
    if (step % 10 === 9) await until((requests) => count("event")(requests) >= step + 2);
  }
  for (let step = 0; step < 20; step++) reply(`per_${step}`, "ses_root", "always");
  emit("session.execution.succeeded", "ses_root");
  await until((requests) => count("event")(requests) >= 42);
  await cleanup();
} else if (scenario === "asks-unknown-child") {
  // A child no instance saw created: its ask is read into its root's queue
  // only once OpenCode has said whose child it is, and is answered meanwhile.
  sessions.set("ses_child", { location: "/repo", parentID: "ses_root" });
  const cleanup = await plugin.setup(context("/repo"));
  ask("per_child", "ses_child");
  await until(count("event"));
  reply("per_child", "ses_child");
  emit("session.execution.interrupted", "ses_child");
  await until((requests) => requests.some((request) => request.event?.type === "session.execution.interrupted"));
  await cleanup();
} else if (scenario.startsWith("missed-end")) {
  // Turns this server's instances saw start, and a reload that sets the next
  // instance up before the last one's cleanup marks anything, which a
  // publication under way holds up.
  const quiet = (id, times = {}) => Object.assign(sessions.get(id), { idle: Date.now(), running: false, ...times });
  const start = (id) => {
    const busy = Date.now();
    Object.assign(sessions.get(id), { busy, running: true });
    emit("session.execution.started", id, { created: busy });
  };
  const begin = (id, parentID) => {
    sessions.set(id, { location: "/repo", parentID, idle: Date.now() - 5000 });
    emit("session.created", id, { location: "/repo", data: { location: at("/repo"), parentID } });
    start(id);
  };
  const reload = async (gap, location = "/repo") => {
    emit("session.created", "ses_slow", { location: "/repo", data: { location: at("/repo") } });
    await until((requests) => requests.some((request) => request.session?.id === "ses_slow"));
    const cleaning = first();
    gap();
    const next = await plugin.setup(context(location));
    return async () => {
      await cleaning;
      return next;
    };
  };
  let first = await plugin.setup(context("/repo"));
  await until(count("register"));
  if (scenario === "missed-end") {
    const ids = ["ses_root", "ses_busy", "ses_again", "ses_twice", "ses_other", "ses_reverted", "ses_unread", "ses_unwaited", "ses_changed"];
    for (const id of ids) begin(id);
    begin("ses_child", "ses_busy");
    begin("ses_working", "ses_busy");
    await until((requests) => count("event")(requests) >= 22);
    const settled = await reload(() => {
      // One root's turn ends, and a Sub-agent's of a root that works on. One
      // ends and starts again; one does, and ends again at once; the times of
      // one tell of another server's turn, which ended while this one's goes
      // on; one's no longer tell of its turn, and one's stop doing so once it
      // has been read; and one cannot be read, and one not waited for.
      const now = Date.now();
      quiet("ses_root");
      quiet("ses_child");
      Object.assign(sessions.get("ses_again"), { idle: now, busy: now + 1 });
      quiet("ses_twice", { busy: now + 1, idle: now + 1 });
      quiet("ses_other", { running: true });
      quiet("ses_reverted", { busy: 5, idle: 5 });
      quiet("ses_unread");
      broken.add("ses_unread");
      quiet("ses_unwaited");
      unwaitable.add("ses_unwaited");
      quiet("ses_changed");
      let reads = 0;
      reading = async (id) => {
        if (id === "ses_changed" && ++reads === 2) quiet(id, { busy: 5, idle: 5 });
      };
    });
    first = await settled();
    await until((requests) => count("ended")(requests) >= 3);
    // Past the time a session has to be let go.
    await sleep(3300);
    result.aborted = aborted;
    // The end arrives late, then the next turn's start, and another instance.
    emit("session.execution.succeeded", "ses_root", { created: sessions.get("ses_root").idle });
    start("ses_root");
    const other = await plugin.setup(context("/repo/wt"));
    await until((requests) => count("event")(requests) >= 24);
    await sleep(500);
    await other();
  } else if (scenario === "missed-end-raced") {
    // While a load asks, one turn's end arrives, and one's end and next start.
    begin("ses_root");
    begin("ses_replaced");
    await until((requests) => count("event")(requests) >= 4);
    const settled = await reload(() => {
      quiet("ses_root");
      quiet("ses_replaced");
      reading = async () => sleep(150);
    });
    for (const id of ["ses_root", "ses_replaced"]) {
      emit("session.execution.succeeded", id, { created: sessions.get(id).idle });
    }
    emit("session.execution.started", "ses_replaced", { created: Date.now() + 1 });
    first = await settled();
    await sleep(800);
  } else if (scenario === "missed-end-refused") {
    // A helper that does not take it: the end that arrives later is published,
    // and the one that never does is found again by the next load.
    begin("ses_root");
    begin("ses_heard");
    await until((requests) => count("event")(requests) >= 4);
    const settled = await reload(() => {
      quiet("ses_root");
      quiet("ses_heard");
    });
    first = await settled();
    await until((requests) => count("ended")(requests) >= 2);
    emit("session.execution.succeeded", "ses_heard", { created: sessions.get("ses_heard").idle });
    await until((requests) => requests.some((request) => request.event?.type === "session.execution.succeeded"));
    await sleep(800);
    result.first = logged().filter((request) => request.kind === "ended").map((request) => request.session.id);
    const other = await plugin.setup(context("/repo/wt"));
    await sleep(1200);
    await other();
  } else if (scenario === "missed-end-moved") {
    // It was moved as well, and is shown where it was until its next event.
    begin("ses_root");
    await until((requests) => count("event")(requests) >= 2);
    const settled = await reload(() => quiet("ses_root", { location: "/repo/wt" }), "/repo/wt");
    first = await settled();
    await until(count("ended"));
    await sleep(500);
    start("ses_root");
    await until(count("moved"));
    await sleep(500);
  } else if (scenario === "missed-end-full-queue") {
    begin("ses_root");
    begin("ses_child", "ses_root");
    await until((requests) => count("event")(requests) >= 4);
    // The load reads nothing until the root's queue is full.
    const { queues } = globalThis[Symbol.for("dashpot.opencode.registry.v2")];
    const settled = await reload(() => {
      quiet("ses_child");
      reading = async () => {
        while (!result.full) {
          result.full = queues.get("ses_root")?.pending >= 16;
          await sleep(1);
        }
      };
    });
    for (let step = 0; step < 20; step++) {
      emit(step % 2 ? "session.execution.started" : "session.execution.succeeded", "ses_root");
    }
    first = await settled();
    await until(count("ended"));
  } else if (scenario === "missed-end-unloaded") {
    // The instance that asks is cleaned up before it has its answer, and its
    // cleanup waits on a publication under way.
    begin("ses_root");
    await until((requests) => count("event")(requests) >= 2);
    const { live } = globalThis[Symbol.for("dashpot.opencode.registry.v2")];
    const settled = await reload(() => {
      quiet("ses_root");
      reading = async () => {
        while (live.size > 0) await sleep(1);
        result.read = true;
      };
    });
    first = await settled();
    emit("session.created", "ses_last", { location: "/repo", data: { location: at("/repo") } });
    await until((requests) => requests.some((request) => request.session?.id === "ses_last"));
  } else if (scenario === "missed-end-older-registry") {
    // As a plugin from before missed ends keeps each session's turn.
    begin("ses_root");
    await until((requests) => count("event")(requests) >= 2);
    const { turns } = globalThis[Symbol.for("dashpot.opencode.registry.v2")];
    const settled = await reload(() => {
      turns.set("ses_root", { at: turns.get("ses_root").at, caughtUp: false });
      quiet("ses_root");
    });
    first = await settled();
    await sleep(800);
  }
  result.kinds = logged().map((request) => request.kind);
  await first();
} else if (scenario.startsWith("unheard-")) {
  // Sessions this server's instances knew at /repo, each moved to /repo/wt or
  // deleted while no instance is loaded.
  const started = (id) => {
    const busy = Date.now();
    Object.assign(sessions.get(id), { busy, running: true });
    emit("session.execution.started", id, { created: busy });
  };
  const unheard = (id, location = "/repo/wt") => (sessions.get(id).location = location);
  sessions.set("ses_child", { location: "/repo", parentID: "ses_root" });
  const first = await plugin.setup(context("/repo"));
  await until(count("register"));
  emit("session.created", "ses_root", { location: "/repo", data: { location: at("/repo") } });
  emit("session.created", "ses_child", { location: "/repo", data: { location: at("/repo"), parentID: "ses_root" } });
  if (scenario === "unheard-move") {
    started("ses_root");
    await until((requests) => count("event")(requests) >= 3);
    await first();
    unheard("ses_root");
    const cleanups = [await plugin.setup(context("/repo")), await plugin.setup(context("/repo/wt"))];
    // The turn ends while the move is still being written.
    await until(count("moved"));
    end("ses_root");
    await until((requests) => count("event")(requests) >= 4);
    for (const cleanup of cleanups) await cleanup();
  } else if (scenario === "unheard-move-ended") {
    // The turn ends while the next instance still asks whether it runs.
    started("ses_root");
    await until((requests) => count("event")(requests) >= 3);
    await first();
    unheard("ses_root");
    const second = await plugin.setup(context("/repo/wt"));
    await sleep(50);
    end("ses_root");
    await until((requests) => count("event")(requests) >= 4);
    await sleep(500);
    await second();
  } else if (scenario === "unheard-move-back") {
    started("ses_root");
    await until((requests) => count("event")(requests) >= 3);
    await first();
    unheard("ses_root");
    unheard("ses_root", "/repo");
    const second = await plugin.setup(context("/repo"));
    await until(count("busy"));
    end("ses_root");
    await until((requests) => count("event")(requests) >= 4);
    await second();
  } else if (scenario === "unheard-older-registry") {
    // As a plugin from before missed moves leaves it in a reloaded server.
    await until((requests) => count("event")(requests) >= 2);
    await first();
    const { sessions: known } = globalThis[Symbol.for("dashpot.opencode.registry.v2")];
    result.known = structuredClone([...known]);
    unheard("ses_root");
    const second = await plugin.setup(context("/repo"));
    emit("session.execution.started", "ses_root");
    await until((requests) => count("event")(requests) >= 3);
    await second();
  } else if (scenario === "unheard-move-idle") {
    await until((requests) => count("event")(requests) >= 2);
    await first();
    unheard("ses_root");
    if (process.env.STUB_READ_FAILS) broken.add("ses_root");
    if (process.env.STUB_READ_UNPLACED) unplaced.add("ses_root");
    const second = await plugin.setup(context("/repo"));
    // Its Sub-agent's event is the first one heard, then two of its own.
    emit("session.execution.started", "ses_child");
    emit("session.execution.started", "ses_root");
    await until((requests) => count("event")(requests) >= 4);
    broken.clear();
    unplaced.clear();
    emit("session.execution.succeeded", "ses_root");
    await until((requests) => count("event")(requests) >= 5);
    await second();
  } else if (scenario === "unheard-move-draining") {
    // The next instance is set up while the last one's cleanup still waits
    // for the turn's start to be published, so nothing is marked.
    await until((requests) => count("event")(requests) >= 2);
    started("ses_root");
    await sleep(50);
    const cleaning = first();
    unheard("ses_root");
    const second = await plugin.setup(context("/repo/wt"));
    await cleaning;
    await until(count("busy"));
    end("ses_root");
    await until((requests) => count("event")(requests) >= 4);
    await second();
  } else if (scenario === "unheard-move-then-heard") {
    await until((requests) => count("event")(requests) >= 2);
    await first();
    unheard("ses_root");
    const second = await plugin.setup(context("/repo"));
    unheard("ses_root", "/other");
    emit("session.moved", "ses_root", { location: "/repo/wt", data: { location: at("/other") } });
    emit("session.execution.succeeded", "ses_root");
    await until((requests) => count("event")(requests) >= 4);
    await second();
  } else if (scenario === "unheard-start-then-heard" || scenario === "unheard-move-start-then-heard") {
    // A move is heard while the start before it still has its session read.
    await until((requests) => count("event")(requests) >= 2);
    await first();
    const from = scenario === "unheard-move-start-then-heard" ? "/repo/wt" : "/repo";
    unheard("ses_root", from);
    const second = await plugin.setup(context("/repo"));
    reading = async () => sleep(100);
    emit("session.execution.started", "ses_root");
    await sleep(40);
    unheard("ses_root", "/other");
    emit("session.moved", "ses_root", { location: from, data: { location: at("/other") } });
    emit("session.execution.succeeded", "ses_root");
    await until((requests) => count("event")(requests) >= 5);
    await second();
  } else if (scenario === "unheard-move-new-child-then-heard") {
    // Its root is moved again, and heard, while the Sub-agent is still read.
    await until((requests) => count("event")(requests) >= 2);
    await first();
    unheard("ses_root");
    sessions.set("ses_new", { location: "/repo/wt", parentID: "ses_root" });
    const second = await plugin.setup(context("/repo"));
    reading = async (id) => (id === "ses_new" ? sleep(100) : undefined);
    emit("session.execution.started", "ses_new");
    await sleep(40);
    unheard("ses_root", "/other");
    emit("session.moved", "ses_root", { location: "/repo/wt", data: { location: at("/other") } });
    await until((requests) => count("event")(requests) >= 4);
    await second();
  } else if (scenario === "unheard-move-new-child") {
    // The first event heard is of a Sub-agent begun unheard, while its root's
    // start may still wait to be published; the root's end follows.
    await until((requests) => count("event")(requests) >= 2);
    started("ses_root");
    if (process.env.STUB_SLOW_TYPE) await sleep(50);
    else await until((requests) => count("event")(requests) >= 3);
    const cleaning = first();
    if (!process.env.STUB_SLOW_TYPE) await cleaning;
    unheard("ses_root");
    sessions.set("ses_new", { location: "/repo/wt", parentID: "ses_root" });
    const second = await plugin.setup(context("/repo"));
    emit("session.execution.started", "ses_new");
    // Its root is known by then, and its move is still being written.
    await sleep(100);
    end("ses_root");
    emit("session.execution.succeeded", "ses_new");
    await until((requests) => count("event")(requests) >= 6);
    await cleaning;
    await second();
  } else if (scenario === "unheard-move-ask-first") {
    // Its ask places the session before an instance is set up where it went.
    // The next instance is set up during the cleanup, so nothing is marked and
    // the turn's start stays known.
    started("ses_root");
    ask("per_1", "ses_root", { location: "/repo" });
    await until((requests) => count("event")(requests) >= 3);
    const cleaning = first();
    unheard("ses_root");
    const second = await plugin.setup(context("/repo"));
    await cleaning;
    await until((requests) => count("event")(requests) >= 5);
    const third = await plugin.setup(context("/repo/wt"));
    await until(count("busy"));
    end("ses_root");
    await until((requests) => requests.some((request) => request.event?.type === "session.execution.succeeded"));
    await second();
    await third();
  } else if (scenario === "unheard-end") {
    // Its turn ended unheard as well: only its next event says where it is.
    started("ses_root");
    await until((requests) => count("event")(requests) >= 3);
    await first();
    unheard("ses_root");
    Object.assign(sessions.get("ses_root"), { idle: Date.now() + 1, running: false });
    const second = await plugin.setup(context("/repo/wt"));
    await sleep(800);
    result.settled = logged().map((request) => request.kind);
    await second();
  } else if (scenario === "unheard-deletion") {
    await until((requests) => count("event")(requests) >= 2);
    await first();
    sessions.delete("ses_root");
    sessions.delete("ses_child");
    const second = await plugin.setup(context("/repo"));
    // The child's deletion is heard once OpenCode no longer has either.
    emit("session.deleted", "ses_child");
    await until((requests) => count("event")(requests) >= 3);
    await until(count("gone"));
    await second();
  }
}
console.log(JSON.stringify(result));
process.exit(0);
"""


def drive(
    tmp_path: Path, scenario: str, **stub: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run one scenario; answer its result and the helper requests in order."""
    helper = tmp_path / "helper.mjs"
    helper.write_text(STUB)
    helper.chmod(0o755)
    plugin = tmp_path / "dashpot.mjs"
    plugin.write_text(render_plugin(helper))
    driver = tmp_path / "driver.mjs"
    driver.write_text(DRIVER)
    log = tmp_path / "requests.jsonl"
    completed = subprocess.run(
        ["node", str(driver), plugin.as_uri(), scenario],
        cwd=tmp_path,
        env={
            "PATH": str(Path(shutil.which("node") or "node").parent),
            "STUB_LOG": str(log),
            **stub,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    requests = (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )
    return json.loads(completed.stdout.strip().splitlines()[-1]), requests


def kinds(requests: list[dict[str, Any]]) -> list[str]:
    return [request["kind"] for request in requests]


def published(requests: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Each event request as its session, root, location, type and destination."""
    return [
        (
            request["session"]["id"],
            request["session"]["root"],
            request["session"]["location"],
            request["event"]["type"],
            request["event"].get("to"),
        )
        for request in requests
        if request["kind"] == "event"
    ]


def test_a_scenario_counts_a_request_once_its_log_line_is_complete(
    tmp_path: Path,
) -> None:
    result, requests = drive(tmp_path, "log-partial-line")

    # Half a line, then all of it but its newline, and then the newline.
    assert result["seen"] == [1, 1, 2]
    assert kinds(requests) == ["event", "event"]


def test_a_complete_log_line_that_is_not_json_fails_the_scenario(
    tmp_path: Path,
) -> None:
    with pytest.raises(AssertionError, match="SyntaxError"):
        drive(tmp_path, "log-not-json")


def test_the_plugin_observes_opencode_v2_only(tmp_path: Path) -> None:
    result, requests = drive(tmp_path, "guard")

    # OpenCode 1.x calls `setup` with no `app`; neither it nor another major
    # release registers, subscribes, or prepares a shell. Its `server` entry
    # publishes nothing, and tells each shell why it cannot opt in.
    assert result == {
        "v1": {
            "hooks": ["shell.env"],
            "env": {
                "PATH": "/bin",
                "DASHPOT_AGENT_SESSION": "",
                "CODEX_THREAD_ID": "",
                "CLAUDE_CODE_SESSION_ID": "",
                "CLAUDE_PID": "",
                "OPENCODE_SESSION_ID": "ses_outer",
                "OPENCODE": "1",
                "DASHPOT_OPENCODE_PID": "",
                OPENCODE_REFUSAL_VARIABLE: OPENCODE_V1_REFUSAL,
            },
        },
        "id": "dashpot.observation",
        "cleanups": ["function", "function"],
        "hooks": 0,
        "subscribers": 0,
    }
    assert requests == []
    # What the v1 entry leaves is no claim, and reads as the v1 refusal.
    refusal = opencode_shell_refusal(result["v1"]["env"], in_opencode=True)
    assert refusal is not None
    assert "runs in OpenCode v1" in refusal


def test_every_request_names_the_protocol_server_and_instance(tmp_path: Path) -> None:
    _result, requests = drive(tmp_path, "cleanup")

    for request in requests:
        assert request["protocol"] == 2
        assert 0 < request["deadlineMs"] <= 3000
    # One server: every request names the same pid; one generation per instance.
    assert len({request["pid"] for request in requests}) == 1
    registrations = [request for request in requests if request["kind"] == "register"]
    assert len({request["generation"] for request in registrations}) == 3


def test_a_shell_carries_only_the_claim_opencode_gives_a_models_shell(
    tmp_path: Path,
) -> None:
    result, _requests = drive(tmp_path, "shell")

    assert result["hooks"] == ["create.before"]
    # The plugin removes OpenCode's variables, which OpenCode sets again for
    # a model's shell only, and blanks every inherited claim.
    assert result["model"]["env"] == {
        "PATH": "/bin",
        "DASHPOT_AGENT_SESSION": "",
        "CODEX_THREAD_ID": "",
        "CLAUDE_CODE_SESSION_ID": "",
        "CLAUDE_PID": "",
        "DASHPOT_OPENCODE_PID": str(result["pid"]),
    }
    assert result["user"]["env"]["DASHPOT_OPENCODE_PID"] == str(result["pid"])
    assert result["user"]["elapsed"] < 500


def test_a_shell_waits_for_the_publications_already_admitted(tmp_path: Path) -> None:
    result, requests = drive(tmp_path, "shell-wait", STUB_DELAY_MS="800")

    assert 600 <= result["model"]["elapsed"] < 2500
    assert kinds(requests)[:2] == ["register", "event"]


def test_a_shell_waits_no_longer_than_three_seconds(tmp_path: Path) -> None:
    result, _requests = drive(tmp_path, "shell-wait", STUB_DELAY_MS="10000")

    assert 2500 <= result["model"]["elapsed"] < 3600


def test_a_childs_event_never_overtakes_its_roots_move(tmp_path: Path) -> None:
    _result, requests = drive(
        tmp_path,
        "child-after-move",
        STUB_DELAY_MS="600",
        STUB_SLOW_TYPE="session.moved",
    )

    events = [request for request in requests if request["kind"] == "event"]
    assert [
        (request["session"]["id"], request["event"]["type"]) for request in events
    ] == [
        ("ses_root", "session.created"),
        ("ses_child", "session.created"),
        ("ses_root", "session.moved"),
        ("ses_child", "session.execution.started"),
    ]
    moved, started = events[2], events[3]
    # Admitted after the move, the child's event waits for it to be written,
    # and is written where its root now is.
    assert started["started"] - moved["started"] >= 500
    assert started["session"] == {
        "id": "ses_child",
        "root": "ses_root",
        "location": "/repo/wt",
    }


def test_each_event_is_published_once_and_routed_to_its_root(tmp_path: Path) -> None:
    _result, requests = drive(tmp_path, "route")

    assert kinds(requests).count("register") == 2
    assert sorted(published(requests)) == sorted(
        [
            ("ses_root", "ses_root", "/repo", "session.created", None),
            ("ses_root", "ses_root", "/repo", "session.execution.started", None),
            ("ses_child", "ses_root", "/repo", "session.created", None),
            ("ses_child", "ses_root", "/repo", "session.execution.started", None),
            ("ses_late", "ses_root", "/other", "session.execution.started", None),
            ("ses_fork", "ses_fork", "/repo", "session.forked", None),
            ("ses_root", "ses_root", "/repo", "session.execution.interrupted", None),
            # A move is written by where its session was, naming where it went.
            ("ses_root", "ses_root", "/repo", "session.moved", "/other"),
            ("ses_root", "ses_root", "/other", "session.execution.started", None),
            ("ses_child", "ses_root", "/other", "session.deleted", None),
        ]
    )
    # One session's publications reach the helper in the order it emitted them.
    root = [
        request["event"]["sequence"]
        for request in requests
        if request["kind"] == "event" and request["session"]["id"] == "ses_root"
    ]
    assert root == sorted(root)
    (interrupted,) = [
        request
        for request in requests
        if request["kind"] == "event"
        and request["event"]["type"] == "session.execution.interrupted"
    ]
    assert interrupted["event"]["reason"] == "user"


def test_the_last_instance_marks_what_it_routed_unobserved(tmp_path: Path) -> None:
    result, requests = drive(tmp_path, "cleanup")

    assert "unobserved" not in result["afterFirst"]
    assert result["afterLast"][-1] == "unobserved"
    (marking, *_later) = [
        request for request in requests if request["kind"] == "unobserved"
    ]
    assert marking["locations"] == ["/repo"]
    # The next instance's publication follows the marking.
    marked_at = requests.index(marking)
    assert "event" in kinds(requests[marked_at + 1 :])


# The tag OpenCode gives a missing session, before and since 2.6.0.
@pytest.mark.parametrize("not_found", ["Session.NotFoundError", "SessionNotFoundError"])
def test_registration_recovers_only_what_opencode_says_it_deleted(
    tmp_path: Path, not_found: str
) -> None:
    roots = [
        {"id": "ses_gone", "subagents": ["ses_gone_child"]},
        {"id": "ses_alive", "subagents": ["ses_broken"]},
        {"id": "ses_slow", "subagents": []},
    ]

    _result, requests = drive(
        tmp_path,
        "recover",
        STUB_SESSIONS=json.dumps(roots),
        STUB_NOT_FOUND=not_found,
    )

    gone = [
        (request["session"]["id"], request["session"]["root"])
        for request in requests
        if request["kind"] == "gone"
    ]
    # A failed read, or one that does not answer in time, is never read as a
    # deletion.
    assert gone == [("ses_gone_child", "ses_gone"), ("ses_gone", "ses_gone")]
    assert {
        request["session"]["location"]
        for request in requests
        if request["kind"] == "gone"
    } == {"/repo"}


def test_a_sessions_queue_admits_at_most_sixteen_publications(tmp_path: Path) -> None:
    _result, requests = drive(tmp_path, "queue", STUB_DELAY_MS="20")

    events = [request for request in requests if request["kind"] == "event"]
    assert [request["event"]["sequence"] for request in events] == list(range(16))
    assert [request["event"]["type"] for request in events] == [
        "session.execution.started",
        "session.execution.succeeded",
    ] * 8


def test_at_most_eight_helpers_run_at_once(tmp_path: Path) -> None:
    _result, requests = drive(tmp_path, "helpers", STUB_DELAY_MS="600")

    started = sorted(
        request["started"] for request in requests if request["kind"] == "event"
    )
    assert len(started) == 10
    # The ninth waits for a slot an earlier helper releases.
    assert started[8] - started[0] >= 400


MESSAGE = "Dashpot: this Agent Session's Issue work is orphaned"


def asked(requests: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """The sessions the plugin asked about, and where it placed each."""
    return [
        (request["session"]["id"], request["session"]["location"])
        for request in requests
        if request["kind"] == "orphaned"
    ]


def test_a_session_another_server_ran_is_told_once_that_its_run_is_orphaned(
    tmp_path: Path,
) -> None:
    """Before its first prompt is admitted, or after its resumed turn's first tool call."""
    result, requests = drive(tmp_path, "orphaned", STUB_CONTEXT=MESSAGE)

    assert asked(requests) == [("ses_root", "/repo"), ("ses_resumed", "/repo/wt")]
    assert result["synthetics"] == [
        {
            "sessionID": session,
            "text": MESSAGE,
            "description": "Dashpot: Agent Run orphaned",
            # It never starts the agent by itself.
            "resume": False,
        }
        for session in ("ses_root", "ses_resumed")
    ]


@pytest.mark.parametrize(
    ("stub", "asks", "adds"),
    [
        ({}, 2, 0),
        ({"STUB_CONTEXT": MESSAGE, "STUB_REFUSED_KIND": "orphaned"}, 2, 0),
        ({"STUB_CONTEXT": MESSAGE, "STUB_SYNTHETIC_FAILS": "1"}, 2, 2),
        ({"STUB_CONTEXT": MESSAGE, "STUB_NO_SYNTHETIC": "1"}, 0, 0),
        ({"STUB_CONTEXT": MESSAGE, "STUB_NO_SESSION_HOOK": "1"}, 0, 0),
    ],
    ids=["no-message", "older-helper", "call-fails", "no-synthetic", "no-hooks"],
)
def test_a_session_that_cannot_be_told_is_left_as_it_was(
    tmp_path: Path, stub: dict[str, str], asks: int, adds: int
) -> None:
    """No hook fails, nothing is tried again, and its events are still published."""
    result, requests = drive(tmp_path, "orphaned", **stub)

    assert len(asked(requests)) == asks
    assert len(result["synthetics"]) == adds
    assert published(requests)[-1][:4] == (
        "ses_root",
        "ses_root",
        "/repo",
        "session.execution.started",
    )


def test_hooks_that_run_while_the_question_is_open_wait_for_its_answer(
    tmp_path: Path,
) -> None:
    """Each goes on with the message in place, which is asked for and added once."""
    result, requests = drive(
        tmp_path,
        "orphaned-at-once",
        STUB_CONTEXT=MESSAGE,
        STUB_SLOW_TYPE="orphaned",
        STUB_DELAY_MS="300",
    )

    assert result["added"] == [1, 1, 1]
    assert result["resumed"] == 2
    assert [session for session, _ in asked(requests)] == ["ses_root", "ses_resumed"]


def test_a_queued_prompt_and_one_after_an_undo_leave_the_message_to_the_next_hook(
    tmp_path: Path,
) -> None:
    result, requests = drive(tmp_path, "orphaned-later", STUB_CONTEXT=MESSAGE)

    assert result["added"] == [0, 1, 1, 2]
    assert [session for session, _ in asked(requests)] == ["ses_root", "ses_undone"]


def test_a_session_that_began_on_this_server_is_not_asked_about(
    tmp_path: Path,
) -> None:
    """Known by its own times, where its creation reached no plugin instance."""
    _result, requests = drive(tmp_path, "orphaned-begun", STUB_CONTEXT=MESSAGE)

    assert [session for session, _ in asked(requests)] == [
        "ses_running",
        "ses_ended",
        "ses_older",
    ]


def test_a_prompt_waits_two_seconds_at_most_and_a_late_answer_is_dropped(
    tmp_path: Path,
) -> None:
    result, requests = drive(
        tmp_path,
        "orphaned",
        STUB_CONTEXT=MESSAGE,
        STUB_SLOW_TYPE="orphaned",
        STUB_DELAY_MS="2400",
    )

    assert 1900 <= result["first"] < 2400
    # Nor is the session asked about again.
    assert result["again"] < 500
    assert len(asked(requests)) == 2
    assert result["synthetics"] == []


def caught_up(requests: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The sessions the plugin published as already running when it loaded."""
    return [request["session"] for request in requests if request["kind"] == "busy"]


def test_a_load_publishes_only_the_turns_this_server_is_already_running(
    tmp_path: Path,
) -> None:
    result, requests = drive(tmp_path, "catch-up")

    # Not the idle session, the one this process does not run, the one whose
    # end is recorded, the child, or the one at another location, whose own
    # instance publishes it.
    assert caught_up(requests) == [
        {"id": "ses_root", "root": "ses_root", "location": "/repo"}
    ]
    # A catch-up is no event: it names none, and claims no sequence.
    (busy,) = [request for request in requests if request["kind"] == "busy"]
    assert "event" not in busy
    # The caught-up start is not published again when its event arrives; the
    # turn's end and the next turn's start are, after it.
    after = requests[requests.index(busy) + 1 :]
    assert [event[3] for event in published(after)] == [
        "session.execution.succeeded",
        "session.execution.started",
    ]
    assert published(requests) == published(after)
    # Both instances that asked let go of their `wait`; the third had no need
    # to ask about a turn already caught up.
    assert result["aborted"] == 2


def test_what_happens_while_a_load_catches_up_settles_the_session_itself(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "catch-up-raced")

    assert caught_up(requests) == []
    assert sorted((event[0], event[3]) for event in published(requests)) == [
        ("ses_drifted", "session.moved"),
        ("ses_moved", "session.moved"),
        ("ses_moving", "session.moved"),
        ("ses_placed", "session.moved"),
        ("ses_replaced", "session.execution.started"),
        ("ses_replaced", "session.execution.succeeded"),
        ("ses_root", "session.execution.succeeded"),
        ("ses_settling", "session.execution.succeeded"),
    ]


def test_a_load_after_the_server_went_unobserved_catches_up_on_a_known_turn(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "catch-up-seen")

    # The last cleanup marked the running session unobserved, so the instance
    # set up later publishes it again, though its start was received.
    assert sorted(kinds(requests)[:3]) == ["event", "register", "unobserved"]
    assert [session["id"] for session in caught_up(requests)] == ["ses_root"]
    assert [event[3] for event in published(requests)] == ["session.execution.started"]


def test_a_reload_catches_up_only_on_a_start_no_instance_received(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "catch-up-reload", STUB_DELAY_MS="300")

    assert "unobserved" not in kinds(requests)[:-1]
    assert [session["id"] for session in caught_up(requests)] == ["ses_missed"]
    # The start of a later turn than the one caught up is no duplicate.
    assert [(event[0], event[3]) for event in published(requests)][-1] == (
        "ses_missed",
        "session.execution.started",
    )


def test_an_instance_cleaned_up_while_it_asks_catches_up_on_nothing(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "catch-up-gone")

    assert kinds(requests) == ["register"]


def test_a_reload_after_an_upgrade_catches_up_on_the_older_registry(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "catch-up-older-registry")

    assert [session["id"] for session in caught_up(requests)] == ["ses_root"]
    assert [event[3] for event in published(requests)] == [
        "session.execution.succeeded"
    ]


def test_a_resumed_turns_first_shell_waits_for_its_catch_up(tmp_path: Path) -> None:
    result, requests = drive(tmp_path, "catch-up-shell", STUB_DELAY_MS="700")

    (busy,) = [request for request in requests if request["kind"] == "busy"]
    # The shell is prepared only once the helper has answered.
    assert result["answered"] - busy["started"] >= 600
    assert result["model"]["elapsed"] < 2500
    # The last cleanup marks a session only a catch-up published, too.
    (unobserved,) = [item for item in requests if item["kind"] == "unobserved"]
    assert unobserved["locations"] == ["/repo"]


# A release that offers no listing, a listing that fails or never answers, and
# a session whose second read fails.
@pytest.mark.parametrize(
    "stub",
    [
        {"STUB_NO_LISTING": "1"},
        {"STUB_LISTING_FAILS": "1"},
        {"STUB_LISTING_HANGS": "1"},
        {"STUB_READ_FAILS": "1"},
    ],
    ids=["no-listing", "listing-fails", "listing-hangs", "read-fails"],
)
def test_a_failed_catch_up_publishes_nothing_and_reaches_no_one(
    tmp_path: Path, stub: dict[str, str]
) -> None:
    result, requests = drive(tmp_path, "catch-up-failed", **stub)

    assert caught_up(requests) == []
    assert result["shell"]["elapsed"] < 500
    # The instance goes on publishing what it receives.
    assert [event[3] for event in published(requests)] == [
        "session.execution.succeeded"
    ]


def asks(requests: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    """Each permission request as its ask, session, root and type."""
    return [
        (
            request["event"]["request"],
            request["session"]["id"],
            request["session"]["root"],
            request["event"]["type"],
        )
        for request in requests
        if request["kind"] == "event" and "request" in request["event"]
    ]


def test_a_tools_ask_and_its_answer_are_published_once_on_the_askers_root(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "asks")

    assert asks(requests) == [
        ("per_root", "ses_root", "ses_root", "permission.asked"),
        ("per_child", "ses_child", "ses_root", "permission.asked"),
        ("per_child", "ses_child", "ses_root", "permission.replied"),
    ]
    # In order among the root's other publications, and with no sequence.
    assert [event[3] for event in published(requests)] == [
        "session.created",
        "session.created",
        "session.execution.started",
        "permission.asked",
        "permission.asked",
        "permission.replied",
        "session.execution.interrupted",
        "session.execution.started",
    ]
    assert all(
        "sequence" not in request["event"]
        for request in requests
        if request["kind"] == "event" and "request" in request["event"]
    )


def test_a_reloaded_location_settles_the_asks_its_last_instance_left(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "asks-reload")

    opened, later = asks(requests)[:3], asks(requests)[3:]
    assert {ask[3] for ask in opened} == {"permission.asked"}
    # The lost answer is made up for, the open ask is said again, and the
    # other location's is left to the instance there.
    assert sorted(later[:2]) == [
        ("per_lost", "ses_child", "ses_root", "permission.replied"),
        ("per_open", "ses_root", "ses_root", "permission.asked"),
    ]
    assert later[2:] == [("per_open", "ses_root", "ses_root", "permission.replied")]


def test_asks_that_cannot_be_read_after_a_reload_are_taken_to_be_cancelled(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "asks-reload", STUB_ASKS_FAIL="1")

    # A reload cancels every ask, and one wrongly kept would read asking.
    assert sorted((ask[0], ask[3]) for ask in asks(requests)[3:]) == [
        ("per_lost", "permission.replied"),
        ("per_open", "permission.replied"),
    ]


def test_a_full_queue_refuses_no_answer_and_no_event_for_an_answer(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "asks-burst")

    answered = [ask[0] for ask in asks(requests) if ask[3] == "permission.replied"]
    assert answered == [f"per_{step}" for step in range(20)]
    assert published(requests)[-1][3] == "session.execution.succeeded"


def test_an_answer_the_helper_did_not_acknowledge_is_published_again(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "asks", STUB_LOSE_FIRST="permission.replied")

    assert [ask[3] for ask in asks(requests)] == [
        "permission.asked",
        "permission.asked",
        "permission.replied",
        "permission.replied",
    ]
    # An ask, like any other event, is published once.
    again = tmp_path / "again"
    again.mkdir()
    _result, requests = drive(again, "asks", STUB_LOSE_FIRST="permission.asked")
    assert [ask[3] for ask in asks(requests)] == [
        "permission.asked",
        "permission.asked",
        "permission.replied",
    ]


def test_a_childs_answer_never_overtakes_the_ask_that_placed_the_child(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "asks-unknown-child", STUB_DELAY_MS="300")

    events = [request for request in requests if request["kind"] == "event"]
    *opened, answered, ended = [request["event"]["type"] for request in events]
    # Set up just before, the instance may settle the ask and say it again.
    assert set(opened) == {"permission.asked"}
    assert (answered, ended) == ("permission.replied", "session.execution.interrupted")
    assert {request["session"]["root"] for request in events} == {"ses_root"}
    # Each waited for the one before it to be acknowledged.
    starts = [request["started"] for request in events]
    assert all(later - earlier >= 300 for earlier, later in pairwise(starts))


def told(requests: list[dict[str, Any]], session: str) -> list[tuple[Any, ...]]:
    """What the helper was told of ``session``, in order: each publication and where."""
    return [
        (
            request.get("event", {}).get("type", request["kind"]),
            request["session"]["location"],
            request.get("to", request.get("event", {}).get("to")),
        )
        for request in requests
        if request.get("session", {}).get("id") == session
    ]


def test_a_running_session_moved_while_no_instance_was_loaded_is_caught_up(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "unheard-move", STUB_DELAY_MS="300")

    # The move no instance received is published first, from where the session
    # was last known, so nothing leaves it there as well.
    assert told(requests, "ses_root") == [
        ("session.created", "/repo", None),
        ("session.execution.started", "/repo", None),
        ("moved", "/repo", "/repo/wt"),
        ("busy", "/repo/wt", None),
        ("session.execution.succeeded", "/repo/wt", None),
    ]
    # The last cleanup marks what runs at either location.
    assert requests[-1]["kind"] == "unobserved"
    assert set(requests[-1]["locations"]) == {"/repo", "/repo/wt"}


def test_the_next_event_of_a_session_moved_unheard_publishes_the_move_first(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "unheard-move-idle", STUB_DELAY_MS="100")

    later = [request for request in requests if "session" in request][2:]
    # A Sub-agent's event follows its root: the root's move comes before it.
    assert [
        (
            request["session"]["id"],
            request["session"]["root"],
            request.get("event", {}).get("type", request["kind"]),
            request["session"]["location"],
        )
        for request in later
    ] == [
        ("ses_root", "ses_root", "moved", "/repo"),
        ("ses_child", "ses_root", "session.execution.started", "/repo/wt"),
        ("ses_root", "ses_root", "session.execution.started", "/repo/wt"),
        ("ses_root", "ses_root", "session.execution.succeeded", "/repo/wt"),
    ]


@pytest.mark.parametrize("stub", ["STUB_READ_FAILS", "STUB_READ_UNPLACED"])
def test_a_session_opencode_does_not_place_stays_where_it_was_until_it_does(
    tmp_path: Path, stub: str
) -> None:
    _result, requests = drive(tmp_path, "unheard-move-idle", **{stub: "1"})

    assert told(requests, "ses_root")[1:] == [
        ("session.execution.started", "/repo", None),
        ("moved", "/repo", "/repo/wt"),
        ("session.execution.succeeded", "/repo/wt", None),
    ]


def test_an_instance_set_up_during_the_last_cleanup_publishes_a_missed_move(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "unheard-move-draining", STUB_DELAY_MS="300")

    assert "unobserved" not in kinds(requests)[:-1]
    # The start admitted before the move goes where the session was then.
    assert told(requests, "ses_root")[1:] == [
        ("session.execution.started", "/repo", None),
        ("moved", "/repo", "/repo/wt"),
        ("busy", "/repo/wt", None),
        ("session.execution.succeeded", "/repo/wt", None),
    ]


def test_a_move_heard_after_a_missed_one_is_published_behind_it(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "unheard-move-then-heard")

    assert told(requests, "ses_root")[1:] == [
        ("moved", "/repo", "/repo/wt"),
        ("session.moved", "/repo/wt", "/other"),
        ("session.execution.succeeded", "/other", None),
    ]


@pytest.mark.parametrize("missed", [False, True])
def test_a_move_heard_while_its_session_is_read_redirects_no_earlier_event(
    tmp_path: Path, missed: bool
) -> None:
    scenario = "unheard-move-start-then-heard" if missed else "unheard-start-then-heard"
    _result, requests = drive(tmp_path, scenario)

    left = "/repo/wt" if missed else "/repo"
    # The start goes where the session was then, though OpenCode, asked where
    # it is, already names where the move took it.
    assert told(requests, "ses_root")[1:] == [
        *([("moved", "/repo", "/repo/wt")] if missed else []),
        ("session.execution.started", left, None),
        ("session.moved", left, "/other"),
        ("session.execution.succeeded", "/other", None),
    ]


@pytest.mark.parametrize("draining", [False, True])
def test_nothing_overtakes_a_missed_move_that_a_new_sub_agent_uncovers(
    tmp_path: Path, draining: bool
) -> None:
    # The Sub-agent's first event is published apart from its root's own.
    slow = {"STUB_SLOW_TYPE": "session.execution.started"} if draining else {}
    _result, requests = drive(
        tmp_path, "unheard-move-new-child", STUB_DELAY_MS="300", **slow
    )

    published = [request for request in requests if "session" in request][2:]
    start, move, *later = published
    assert [told([request], "ses_root") for request in (start, move)] == [
        [("session.execution.started", "/repo", None)],
        [("moved", "/repo", "/repo/wt")],
    ]
    assert move["started"] - start["started"] >= 300
    assert sorted(
        (entry["session"]["id"], entry["event"]["type"]) for entry in later
    ) == [
        ("ses_new", "session.execution.started"),
        ("ses_new", "session.execution.succeeded"),
        ("ses_root", "session.execution.succeeded"),
    ]
    assert {request["session"]["location"] for request in later} == {"/repo/wt"}
    if not draining:
        # Each of them waited for the move to be acknowledged.
        assert min(entry["started"] for entry in later) - move["started"] >= 300


def test_a_new_sub_agent_waits_for_a_missed_move_and_the_heard_one_behind_it(
    tmp_path: Path,
) -> None:
    _result, requests = drive(
        tmp_path, "unheard-move-new-child-then-heard", STUB_DELAY_MS="300"
    )

    published = [request for request in requests if "session" in request][2:]
    assert [
        (session, *entry)
        for request in published
        for session in [request["session"]["id"]]
        for entry in told([request], session)
    ] == [
        ("ses_root", "moved", "/repo", "/repo/wt"),
        ("ses_root", "session.moved", "/repo/wt", "/other"),
        ("ses_new", "session.execution.started", "/other", None),
    ]
    starts = [request["started"] for request in published]
    assert all(later - earlier >= 300 for earlier, later in pairwise(starts))


def test_a_session_its_ask_placed_is_caught_up_where_it_went(tmp_path: Path) -> None:
    _result, requests = drive(tmp_path, "unheard-move-ask-first", STUB_DELAY_MS="300")

    assert "unobserved" not in kinds(requests)[:-1]
    assert told(requests, "ses_root")[1:] == [
        ("session.execution.started", "/repo", None),
        ("permission.asked", "/repo", None),
        ("moved", "/repo", "/repo/wt"),
        ("permission.asked", "/repo/wt", None),
        ("busy", "/repo/wt", None),
        ("session.execution.succeeded", "/repo/wt", None),
    ]


def test_an_end_heard_before_the_catch_up_leaves_only_the_move_to_publish(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "unheard-move-ended")

    assert told(requests, "ses_root")[2:] == [
        ("moved", "/repo", "/repo/wt"),
        ("session.execution.succeeded", "/repo/wt", None),
    ]


def test_a_session_moved_away_and_back_unheard_has_not_moved(tmp_path: Path) -> None:
    _result, requests = drive(tmp_path, "unheard-move-back")

    assert told(requests, "ses_root")[2:] == [
        ("busy", "/repo", None),
        ("session.execution.succeeded", "/repo", None),
    ]


def test_a_reload_after_an_upgrade_finds_a_move_the_older_plugin_missed(
    tmp_path: Path,
) -> None:
    result, requests = drive(tmp_path, "unheard-older-registry")

    # What a plugin from before missed moves keeps of each session.
    assert result["known"] == [
        ["ses_root", {"location": "/repo", "parentID": None}],
        ["ses_child", {"location": "/repo", "parentID": "ses_root"}],
    ]
    assert told(requests, "ses_root")[1:] == [
        ("moved", "/repo", "/repo/wt"),
        ("session.execution.started", "/repo/wt", None),
    ]


def test_an_older_helper_that_knows_no_missed_move_loses_only_the_move(
    tmp_path: Path,
) -> None:
    # It exits with no acknowledgment, as for any request it cannot read.
    _result, requests = drive(tmp_path, "unheard-move", STUB_REFUSED_KIND="moved")

    assert told(requests, "ses_root")[2:] == [
        ("moved", "/repo", "/repo/wt"),
        ("moved", "/repo", "/repo/wt"),
        ("busy", "/repo/wt", None),
        ("session.execution.succeeded", "/repo/wt", None),
    ]


def test_a_missed_move_the_helper_did_not_acknowledge_is_published_again(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "unheard-move", STUB_LOSE_FIRST="moved")

    assert [entry[0] for entry in told(requests, "ses_root")][2:] == [
        "moved",
        "moved",
        "busy",
        "session.execution.succeeded",
    ]


def test_a_session_that_ended_and_moved_unheard_is_left_to_its_next_event(
    tmp_path: Path,
) -> None:
    result, _requests = drive(tmp_path, "unheard-end")

    assert "moved" not in result["settled"]
    assert "busy" not in result["settled"]
    # The last cleanup marked it, so it reads unknown until then.
    assert "ended" not in result["settled"]


def ended(requests: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """The turns published as having ended unheard: session, root and location."""
    return sorted(
        (
            request["session"]["id"],
            request["session"]["root"],
            request["session"]["location"],
        )
        for request in requests
        if request["kind"] == "ended"
    )


# Every publication takes long enough to hold the last cleanup's marking up.
SLOW = {"STUB_DELAY_MS": "300"}


def test_a_load_publishes_the_ends_of_known_turns_that_no_instance_received(
    tmp_path: Path,
) -> None:
    result, requests = drive(tmp_path, "missed-end", **SLOW)

    assert "unobserved" not in result["kinds"]
    # Neither the turns that still run, one of them begun unheard, nor those of
    # which OpenCode does not clearly say that they are over.
    assert ended(requests) == [
        ("ses_child", "ses_busy", "/repo"),
        ("ses_root", "ses_root", "/repo"),
        ("ses_twice", "ses_twice", "/repo"),
    ]
    assert [session["id"] for session in caught_up(requests)] == ["ses_again"]
    (missed,) = [
        request
        for request in requests
        if request["kind"] == "ended" and request["session"]["id"] == "ses_root"
    ]
    # It is no event: it names none, and claims no sequence.
    assert "event" not in missed
    # An end received after it publishes nothing more, and the next turn does.
    assert [entry[0] for entry in told(requests, "ses_root")] == [
        "session.created",
        "session.execution.started",
        "ended",
        "session.execution.started",
    ]
    # It let go of the `wait` of each session this process still runs.
    assert result["aborted"] == 2


def test_an_end_that_arrives_while_a_load_asks_settles_its_turn_itself(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "missed-end-raced", **SLOW)

    assert ended(requests) == []
    assert [entry[0] for entry in told(requests, "ses_root")][2:] == [
        "session.execution.succeeded"
    ]
    assert [entry[0] for entry in told(requests, "ses_replaced")][2:] == [
        "session.execution.succeeded",
        "session.execution.started",
    ]


def test_a_missed_end_an_older_helper_refuses_loses_no_end_that_is_received(
    tmp_path: Path,
) -> None:
    # It exits with no acknowledgment, as for any request it cannot read.
    result, requests = drive(
        tmp_path, "missed-end-refused", STUB_REFUSED_KIND="ended", **SLOW
    )

    assert sorted(result["first"]) == ["ses_heard"] * 2 + ["ses_root"] * 2
    assert [entry[0] for entry in told(requests, "ses_heard")][2:] == [
        "ended",
        "ended",
        "session.execution.succeeded",
    ]
    # The turn still not known to be over is found again by the next load.
    assert [entry[0] for entry in told(requests, "ses_root")][2:] == ["ended"] * 4


def test_a_missed_end_the_helper_wrote_nothing_for_hides_no_end_that_is_received(
    tmp_path: Path,
) -> None:
    result, requests = drive(
        tmp_path, "missed-end-refused", STUB_ENDED_RESULT="stale", **SLOW
    )

    assert sorted(result["first"]) == ["ses_heard", "ses_root"]
    assert [entry[0] for entry in told(requests, "ses_heard")][2:] == [
        "ended",
        "session.execution.succeeded",
    ]
    # The helper answered, so no later load asks again.
    assert [entry[0] for entry in told(requests, "ses_root")][2:] == ["ended"]


def test_a_missed_end_the_helper_rejected_is_found_again_by_the_next_load(
    tmp_path: Path,
) -> None:
    # As when it cannot tell which server called it.
    _result, requests = drive(
        tmp_path, "missed-end-refused", STUB_ENDED_RESULT="rejected", **SLOW
    )

    assert [entry[0] for entry in told(requests, "ses_heard")][2:] == [
        "ended",
        "session.execution.succeeded",
    ]
    assert [entry[0] for entry in told(requests, "ses_root")][2:] == ["ended"] * 2


def test_a_turn_that_ended_unheard_ends_where_its_session_was_last_known(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "missed-end-moved", **SLOW)

    # Its record is there, and its next event publishes the move first.
    assert told(requests, "ses_root")[2:] == [
        ("ended", "/repo", None),
        ("moved", "/repo", "/repo/wt"),
        ("session.execution.started", "/repo/wt", None),
    ]


def test_a_full_queue_refuses_no_missed_end(tmp_path: Path) -> None:
    result, requests = drive(tmp_path, "missed-end-full-queue", **SLOW)

    assert result["full"]
    assert ended(requests) == [("ses_child", "ses_root", "/repo")]


def test_a_load_whose_instance_goes_while_it_asks_publishes_no_missed_end(
    tmp_path: Path,
) -> None:
    result, requests = drive(tmp_path, "missed-end-unloaded", **SLOW)

    assert result["read"]
    assert ended(requests) == []
    # That cleanup marks the session instead.
    assert requests[-1]["kind"] == "unobserved"


def test_a_reload_after_an_upgrade_ends_no_turn_the_older_plugin_knew(
    tmp_path: Path,
) -> None:
    _result, requests = drive(tmp_path, "missed-end-older-registry", **SLOW)

    # It kept only when each turn last changed, not whether that was its start.
    assert ended(requests) == []


def test_a_deletion_after_no_instance_was_loaded_goes_where_its_record_is(
    tmp_path: Path,
) -> None:
    roots = [{"id": "ses_root", "subagents": ["ses_child"]}]

    _result, requests = drive(
        tmp_path, "unheard-deletion", STUB_SESSIONS=json.dumps(roots)
    )

    assert ("gone", "/repo", None) in told(requests, "ses_root")
    # OpenCode can no longer say where the child's root is, but it was here.
    assert ("session.deleted", "/repo", None) in told(requests, "ses_child")
    assert "moved" not in kinds(requests)
