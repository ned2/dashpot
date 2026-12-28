// PROTOTYPE for Issue #770: an OpenCode TUI plugin that records which session
// its own client displays, for `locate.py` to read. Not part of Dashpot, and
// `dashpot integrate` does not install it.
//
// A TUI plugin runs in the client's process, so its pid is the process a
// terminal runs, and `ui.router.current()` is that client's own route. (The
// tab strip is not: OpenCode shares it between terminals.) The record names
// the client by pid and start time, as Dashpot identifies a Host Process, so
// one left by a killed client names no live process.
//
// A record is good only while it is fresh: each look that finds it still true
// touches it, and `locate.py` ignores one left untouched. When a changed route
// cannot be written, the old record is removed; when that fails too, nothing
// touches it, so it goes stale.
import { execFileSync } from "node:child_process";
import { mkdirSync, renameSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import path from "node:path";

const INTERVAL_MS = 250;

export default {
  id: "dashpot.presence-prototype",
  setup(context) {
    const directory = process.env.SPIKE_PRESENCE_DIR;
    if (!directory) return;
    const file = path.join(directory, `${process.pid}.json`);
    // Rendered as Dashpot renders a start time: the C locale, in UTC.
    const startedAt = execFileSync("ps", ["-o", "lstart=", "-p", String(process.pid)], { encoding: "utf8", env: { ...process.env, LC_ALL: "C", TZ: "UTC" } }).trim().split(/\s+/).join(" ");
    const remove = () => { try { rmSync(file, { force: true }); } catch {} };
    let written = null;
    const publish = () => {
      const route = context.ui.router.current();
      const sessionID = route.type === "session" ? route.sessionID : null;
      let rootID = sessionID;
      // Unknown until the client has loaded the session; asked again next time.
      try { if (sessionID) rootID = context.data.session.root(sessionID) ?? sessionID; } catch {}
      const tabs = context.ui.tabs.enabled() ? context.ui.tabs.list().map((tab) => tab.sessionID) : null;
      const record = JSON.stringify({ pid: process.pid, startedAt, sessionID, rootID, tabs });
      if (record === written) {
        const now = new Date();
        utimesSync(file, now, now);
        return;
      }
      written = null;
      mkdirSync(directory, { recursive: true, mode: 0o700 });
      writeFileSync(`${file}.tmp`, record, { mode: 0o600 });
      renameSync(`${file}.tmp`, file);
      written = record;
    };
    // A plugin must not break its client, whatever fails.
    const look = () => { try { publish(); } catch { written = null; remove(); } };
    look();
    const timer = setInterval(look, INTERVAL_MS);
    return () => { clearInterval(timer); remove(); };
  },
};
