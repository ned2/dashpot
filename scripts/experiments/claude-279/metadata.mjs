// What a sub-agent's `agent-<id>.meta.json` holds: every key, and the values
// of the fields that say who started it, where it runs, and how it ended. Its
// `description` is task content, so its value never enters the trace, nor
// does that of any field not named here.
import { readFileSync } from "node:fs";

const retained = ["agentType", "parentAgentId", "spawnDepth", "toolUseId", "cwd", "worktreePath", "worktreeBranch", "spawnedWithWorktree",
  "spawnMode", "isFork", "finished", "stoppedByUser", "requestShape", "requestNonInteractive"];
export const metadata = (file) => {
  let raw;
  try { raw = readFileSync(file, "utf8"); } catch (error) { return { file, error: error.code }; }
  let parsed;
  // A file caught part-written would show here, so it is recorded, not hidden.
  try { parsed = JSON.parse(raw); } catch { return { file, error: "unparsable", bytes: raw.length }; }
  return { file, keys: Object.keys(parsed).sort(), values: Object.fromEntries(retained.filter((key) => key in parsed).map((key) => [key, parsed[key]])) };
};
