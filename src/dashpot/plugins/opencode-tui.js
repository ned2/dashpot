// dashpot-managed-tui-plugin: opencode
// The Dashpot terminal plugin for OpenCode v2, written by `dashpot integrate
// opencode` and removed by `dashpot integrate opencode --remove`; an edit here
// is overwritten by the next integration.
//
// OpenCode runs it inside each terminal client, never in a server, so its
// process is the one a terminal shows. It keeps one record saying which session
// that client displays, for Dashpot's `Enter` to find the client's tmux pane
// by (ADR 0220). It reads the client's route and changes nothing in OpenCode.
//
// A record is good only while it is fresh. Each look that finds the record
// still true touches it, and Dashpot refuses one left untouched for two
// seconds. When a changed route cannot be written the old record is removed,
// and when that fails too nothing touches it, so it goes stale.
//
// Nothing here may reach the client: an exception in a timer would be thrown
// inside OpenCode, and output would be drawn over its screen.
import { execFile } from "node:child_process";
import { mkdirSync, readdirSync, readlinkSync, renameSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";

const RECORD_VERSION = 1;
const LOOK_MS = 250;
// `ps` works a start time out from the clock, so setting the clock, as waking
// a laptop can, changes what it answers for a running client.
const IDENTIFY_MS = 60_000;
const PS_DEADLINE_MS = 2000;
// No record can be written before the first answer, so that is asked for again
// sooner, as on a machine too busy to start `ps` in time.
const RETRY_MS = 3000;
// A running client touches its record several times a second, and writes it
// again if it is gone, so removing one this old can harm no client.
const ABANDONED_MS = 24 * 60 * 60 * 1000;
const RECORD_NAME = /^\.?(\d+)-(\d+)\.json(?:\.tmp)?$/;

// Dashpot's machine-local state directory, as `core/state_paths.py` finds it.
const stateDirectory = () => {
  const home = os.homedir();
  const configured = (process.env.XDG_STATE_HOME ?? "").replace(/^~(?=\/|$)/, home);
  if (path.isAbsolute(configured)) return path.join(configured, "dashpot");
  if (process.platform === "darwin") return path.join(home, "Library", "Application Support", "dashpot");
  return path.join(home, ".local", "state", "dashpot");
};

// Linux names a PID namespace; a host without /proc, such as macOS, does not.
const pidNamespace = () => {
  try {
    return readlinkSync("/proc/self/ns/pid");
  } catch {
    return null;
  }
};

// The session on the client's screen and its root, or null on any other route.
const displayedSession = (context) => {
  const route = context.ui.router.current();
  if (route.type !== "session" || !route.sessionID) return null;
  let rootSessionId;
  // Unknown until the client has loaded the session; asked again next time.
  try {
    rootSessionId = context.data.session.root(route.sessionID);
  } catch {}
  return { sessionId: route.sessionID, rootSessionId: rootSessionId || route.sessionID };
};

// Remove the records and temporaries clients left in this PID namespace when
// they were killed, and any no client has touched for a day, whose pid may
// belong to another process or another namespace.
const clearAbandoned = (directory, namespace) => {
  for (const name of readdirSync(directory)) {
    const named = RECORD_NAME.exec(name);
    if (!named || Number(named[2]) === process.pid) continue;
    const file = path.join(directory, name);
    try {
      let abandoned = Math.abs(Date.now() - statSync(file).mtimeMs) > ABANDONED_MS;
      if (!abandoned && named[1] === namespace) {
        try {
          process.kill(Number(named[2]), 0);
        } catch (error) {
          abandoned = error?.code === "ESRCH";
        }
      }
      if (abandoned) rmSync(file, { force: true });
    } catch {}
  }
};

const start = (context) => {
  const directory = path.join(stateDirectory(), "displayed-sessions");
  const namespace = pidNamespace();
  // The namespace is in the name because two clients that share a home
  // directory from different containers can have one pid.
  const namespaceKey = /\d+/.exec(namespace ?? "")?.[0] ?? "0";
  const name = `${namespaceKey}-${process.pid}.json`;
  const file = path.join(directory, name);
  const temporary = path.join(directory, `.${name}.tmp`);
  let startedAt = null;
  let identifiedAt = -Infinity;
  let probe = null;
  let stopped = false;
  // The record as last written whole, or null when the file may say otherwise.
  let written = null;
  // Whether a file may be there: an earlier client of this pid can have left one.
  let present = true;

  // Ask `ps` for this client's start time, rendered as Dashpot renders one:
  // the C locale, in UTC.
  const identify = () => {
    identifiedAt = performance.now();
    probe = execFile(
      "ps",
      ["-ww", "-p", String(process.pid), "-o", "lstart="],
      { encoding: "utf8", timeout: PS_DEADLINE_MS, env: { ...process.env, LC_ALL: "C", TZ: "UTC" } },
      (error, stdout) => {
        probe = null;
        if (stopped || error) return;
        const first = startedAt === null;
        startedAt = String(stdout).trim().split(/\s+/).join(" ") || startedAt;
        if (!first) return;
        try {
          clearAbandoned(directory, namespaceKey);
        } catch {}
      },
    );
  };

  const remove = () => {
    written = null;
    if (!present) return;
    rmSync(file, { force: true });
    present = false;
  };

  const publish = () => {
    const displayed = startedAt ? displayedSession(context) : null;
    if (!displayed) return remove();
    const record = JSON.stringify({ version: RECORD_VERSION, pid: process.pid, startedAt, pidNamespace: namespace, ...displayed });
    if (record === written) {
      const now = new Date();
      utimesSync(file, now, now);
      return;
    }
    written = null;
    present = true;
    mkdirSync(directory, { recursive: true });
    writeFileSync(temporary, record, { mode: 0o600 });
    renameSync(temporary, file);
    written = record;
  };

  const look = () => {
    try {
      if (!probe && performance.now() - identifiedAt >= (startedAt ? IDENTIFY_MS : RETRY_MS)) identify();
    } catch {}
    try {
      publish();
    } catch {
      try {
        remove();
      } catch {}
    }
  };

  look();
  const timer = setInterval(look, LOOK_MS);
  timer.unref?.();
  return () => {
    stopped = true;
    clearInterval(timer);
    try {
      probe?.kill();
    } catch {}
    try {
      remove();
    } catch {}
  };
};

export default {
  id: "dashpot-tui",
  setup(context) {
    try {
      return start(context);
    } catch {}
  },
};
