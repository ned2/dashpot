// Hook command for the Claude Code 518 headless-exit run: hands the hook input
// to Dashpot's real Claude Code publisher and appends what it was given and
// what the publisher answered to a file, synchronously, so an exiting client
// cannot lose a record whose hook got that far. The shell that starts this
// file has already written a mark of its own (see `run.mjs`), so a hook killed
// before it reaches here still shows as invoked. A `SessionEnd` waits
// `SPIKE_SLOW_END` ms before its publisher starts, where the runner sets it.
import { spawnSync } from "node:child_process";
import { appendFileSync, readFileSync } from "node:fs";
import { ancestry } from "../claude-162/ancestry.mjs";

const [mark] = process.argv.slice(2);
const startedAt = Date.now();
const raw = readFileSync(0, "utf8");
let payload = {};
try { payload = JSON.parse(raw || "{}"); } catch (error) { payload = { parseError: String(error) }; }
const delayed = payload.hook_event_name === "SessionEnd" ? Number(process.env.SPIKE_SLOW_END ?? 0) : 0;
if (delayed) await new Promise((resolve) => setTimeout(resolve, delayed));
const published = spawnSync(process.env.SPIKE_PUBLISHER, [], { input: raw, encoding: "utf8", timeout: 20000 });
// Prompts, transcripts and tool responses stay out of the trace.
const retained = ["session_id", "hook_event_name", "cwd", "source", "reason", "agent_id", "tool_name", "stop_hook_active"];
appendFileSync(process.env.SPIKE_HOOKS, JSON.stringify({
  mark, event: payload.hook_event_name,
  payload: Object.fromEntries(retained.filter((key) => key in payload).map((key) => [key, payload[key]])),
  // The commands Claude Code reports still running as a turn stops.
  running: payload.background_tasks?.filter((task) => task.status === "running").map((task) => task.type),
  publisher: { status: published.status, signal: published.signal, stdout: published.stdout?.slice(0, 2000), stderr: published.stderr?.slice(-2000) },
  // The Claude Code process this hook ran under.
  host: ancestry(process.ppid).find((entry) => entry.comm === "claude")?.pid ?? null,
  startedAt, delayed, publishedAt: Date.now(),
}) + "\n");
if (published.stdout) process.stdout.write(published.stdout);
process.exitCode = published.status ?? 1;
