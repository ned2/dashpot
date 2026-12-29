// The synthetic credentials of the Claude Code 659 run. Every value is one
// marker padded to a length of its own, so a length names the source a value
// came from, and no record ever needs the value itself.
export const MARKER = "not-a-real-value-";
export const LENGTHS = {
  // The terminals that launch clients and supervisors, by number.
  "launch-1": 41, "launch-2": 42, "launch-3": 43, "launch-4": 44, "launch-5": 45, "launch-6": 46,
  // `env` of a `settings.local.json`: the main checkout's, and one linked Worktree's own.
  "local-main": 51, "local-own": 52,
  // What hooks write to `CLAUDE_ENV_FILE`, by the event and its `source`.
  "envfile-startup": 61, "envfile-resume": 62, "envfile-cwd": 63,
  // `--settings`, given as JSON on the command line and as a file's path.
  "settings-inline": 71, "settings-file": 72,
  // GitHub credentials: a `GH_TOKEN`, `gh`'s own login, and one login per project.
  "gh-token": 81, "gh-own-login": 82, "gh-project-login": 83,
};
export const NAMES = ["DASHPOT_SPIKE_LAUNCH_TOKEN", "DASHPOT_SPIKE_LOCAL_TOKEN", "DASHPOT_SPIKE_OWN_TOKEN", "DASHPOT_SPIKE_ENVFILE_TOKEN", "DASHPOT_SPIKE_CWDFILE_TOKEN", "DASHPOT_SPIKE_SETTINGS_TOKEN", "GH_TOKEN"];
export const value = (source) => MARKER.padEnd(LENGTHS[source], "x");
const pattern = new RegExp(`${MARKER}x*`, "g");
const sourceOf = (length) => Object.keys(LENGTHS).find((source) => LENGTHS[source] === length) ?? `unknown-${length}`;
export const redact = (text) => text.replace(pattern, (found) => `<${sourceOf(found.length)}>`);
export const sourcesIn = (text) => [...new Set([...text.matchAll(pattern)].map(([found]) => sourceOf(found.length)))].sort();
// Which source each synthetic variable of an environment came from, and
// whether it names a `gh` directory.
export const held = (env) => ({
  ...Object.fromEntries(NAMES.filter((name) => env[name] !== undefined).map((name) => [name, env[name].startsWith(MARKER) ? sourceOf(env[name].length) : "other"])),
  ...(env.GH_CONFIG_DIR === undefined ? {} : { GH_CONFIG_DIR: "set" }),
});
