// The private tmux server the Issue #770 runners host harness clients in.
// Its socket is inside the fixture and it reads no configuration, so nothing
// here can reach the operator's own tmux server; TMUX and TMUX_PANE are never
// passed on. Each pane runs a plain shell, and a client is started by typing
// its command there, as a person does.
import { execFileSync, spawn, spawnSync } from "node:child_process";
import { readdirSync, readFileSync, readlinkSync } from "node:fs";
import path from "node:path";

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export const privateTmux = (root, env) => {
  const socket = path.join(root, "tmux.sock");
  const clean = { ...env, TERM: "xterm-256color", LC_ALL: "C.UTF-8" };
  delete clean.TMUX;
  delete clean.TMUX_PANE;
  const tmux = (...args) => execFileSync("tmux", ["-S", socket, "-f", "/dev/null", ...args], { env: clean, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).replace(/\n$/, "");
  const names = {};
  const open = (name, cwd) => {
    const place = ["-d", "-P", "-F", "#{pane_id} #{pane_tty}", "-c", cwd, "-x", "140", "-y", "45"];
    const shell = ["bash", "--noprofile", "--norc"];
    const [id, tty] = tmux("new-session", ...place, "-s", name, ...shell).split(" ");
    names[name] = { id, tty };
    return names[name];
  };
  const text = (name) => tmux("capture-pane", "-p", "-t", names[name].id);
  // A pause before Enter: a TUI takes a key that follows a burst as pasted.
  const type = async (name, line) => {
    tmux("send-keys", "-t", names[name].id, "-l", line);
    await delay(700);
    tmux("send-keys", "-t", names[name].id, "Enter");
  };
  const key = (name, ...keys) => tmux("send-keys", "-t", names[name].id, ...keys);
  const title = (name) => tmux("display-message", "-p", "-t", names[name].id, "#{pane_title}");
  const command = (name) => tmux("display-message", "-p", "-t", names[name].id, "#{pane_current_command}");
  // A person's terminal attached to the private server, for the prototype to switch.
  const attach = async (name) => {
    const child = spawn("script", ["-qfec", `tmux -S ${socket} -f /dev/null attach -t =${name}`, "/dev/null"], { env: clean, stdio: ["pipe", "ignore", "ignore"] });
    for (let tries = 0; tries < 50; tries++) {
      const client = tmux("list-clients", "-F", "#{client_name} #{session_name}").split("\n").find((line) => line.endsWith(` ${name}`));
      if (client) return { name: client.split(" ")[0], child };
      await delay(100);
    }
    throw new Error("the private tmux client did not attach");
  };
  const clientPane = (client) => tmux("list-clients", "-F", "#{client_name} #{pane_id}").split("\n").find((line) => line.startsWith(`${client} `))?.split(" ")[1];
  const nameOf = (id) => Object.keys(names).find((name) => names[name].id === id) ?? null;
  const stop = () => { try { tmux("kill-server"); } catch {} };
  return { socket, env: clean, tmux, names, open, text, type, key, title, command, attach, clientPane, nameOf, stop };
};

// Every process on a terminal, with whether it is in the foreground.
export const onTerminal = (tty) => {
  const ran = spawnSync("ps", ["-ww", "-t", tty.replace("/dev/", ""), "-o", "pid=,ppid=,pgid=,tpgid=,args="], { encoding: "utf8" });
  return (ran.stdout ?? "").split("\n").filter(Boolean).map((line) => {
    const [, pid, ppid, pgid, tpgid, args] = /^\s*(\d+)\s+(\d+)\s+(\d+)\s+(-?\d+)\s+(.*)$/.exec(line);
    return { pid: Number(pid), ppid: Number(ppid), foreground: pgid === tpgid, args };
  });
};
export const terminalOf = (pid) => spawnSync("ps", ["-o", "tty=", "-p", String(pid)], { encoding: "utf8" }).stdout.trim();

// What a process holds open, by what each descriptor names.
export const openFiles = (pid) => {
  const found = [];
  try {
    for (const fd of readdirSync(`/proc/${pid}/fd`)) { try { found.push(readlinkSync(`/proc/${pid}/fd/${fd}`)); } catch {} }
  } catch {}
  return found.toSorted();
};
export const environmentOf = (pid) => {
  try { return Object.fromEntries(readFileSync(`/proc/${pid}/environ`, "utf8").split("\0").filter(Boolean).map((entry) => [entry.slice(0, entry.indexOf("=")), entry.slice(entry.indexOf("=") + 1)])); } catch { return {}; }
};
export const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

// The connected Unix sockets between two processes, as `ss` pairs their inodes.
export const socketsBetween = (client, server) => {
  const lines = spawnSync("ss", ["-xpnH"], { encoding: "utf8" }).stdout.split("\n");
  const ends = lines.map((line) => /\s(\d+)\s+\S+\s+(\d+)\s+users:\((.*)\)/.exec(line)).filter(Boolean)
    .map(([, local, peer, users]) => ({ local, peer, pids: [...users.matchAll(/pid=(\d+)/g)].map((match) => Number(match[1])) }));
  const servers = new Map(ends.filter((end) => end.pids.includes(server)).map((end) => [end.local, end]));
  return ends.filter((end) => end.pids.includes(client) && servers.get(end.peer)?.peer === end.local).length;
};

// How many established TCP connections a process has to a local port.
export const connectionsTo = (pid, port) => spawnSync("ss", ["-tnpH", "state", "established", "dport", "=", `:${port}`], { encoding: "utf8" }).stdout
  .split("\n").filter((line) => line.includes(`pid=${pid},`)).length;

export { delay };
