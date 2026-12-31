// The shell command of one case, for run.mjs: what a Worker does with a `gh`
// login that is only in the keyring. The runner runs it once outside Codex,
// and the fixture model has a Worker run it in each case. It runs `gh` and
// `git` only by the fixture's guarded commands (guard.sh), and prints one
// `STEP {json}` line for each step, whatever the step before it did.
//
// A report holds names, exit codes, error words, refs, commit hashes, the
// login's account name and which store `gh` says it came from. Of the token,
// which `gh` and the credential helper print, it holds only the length, and
// the synthetic value is cut out of what a failed command says.
//
//   node step.mjs <label> <fixture root> <host> <branch>
import { spawnSync } from "node:child_process";
import { appendFileSync, closeSync, openSync, writeFileSync } from "node:fs";
import path from "node:path";

const [label, root, host, branch] = process.argv.slice(2);
const report = (step, fields) => console.log(`STEP ${JSON.stringify({ label, step, ...fields })}`);
// Input comes from a file: with network access off, Codex's sandbox denies the
// `shutdown` that ends Node's pipe to a child, which is no error of the child's.
const run = (command, args, inputFile = "/dev/null") => {
  const input = openSync(inputFile);
  const ran = spawnSync(command, args, { encoding: "utf8", stdio: [input, "pipe", "pipe"], timeout: 60000, maxBuffer: 1 << 24 });
  closeSync(input);
  return { exit: ran.status, error: ran.error?.code ?? null, stdout: ran.stdout ?? "", stderr: ran.stderr ?? "" };
};
const guard = path.join(root, "probes", "guard.sh");
const refused = run("/bin/bash", [guard, root, "/usr/bin/true"]);
if (refused.exit !== 0) {
  report("guard", { refused: true, exit: refused.exit, said: refused.stderr.trim().slice(0, 200) });
  process.exit(97);
}
// Time for the runner to find the processes above this one, whatever fails.
Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 1000);
const gh = (args, inputFile) => run(path.join(root, "bin", "gh"), args, inputFile);
const git = (...args) => run(path.join(root, "bin", "git"), args);
const words = (text) => text.replace(/not-a-real-value-x*/g, "<synthetic>").replace(/\s+/g, " ").trim().slice(0, 300);
// What a failed command said, on one line.
const said = (ran) => ran.exit === 0 ? null : words(`${ran.stderr} ${ran.stdout}`);
const writes = (file) => { try { writeFileSync(file, ""); return "ok"; } catch (error) { return error.code; } };

// The step a client of the session bus fails at: the socket, or the connection.
const connect = run("/usr/bin/python3", ["-I", "-c", `
import errno, socket, sys
step = "socket"
try:
    client = socket.socket(socket.AF_UNIX)
    step = "connect"
    client.connect(sys.argv[1])
    print("connected")
except OSError as error:
    print(step, errno.errorcode[error.errno])
`, path.join(root, "run", "bus")]);
report("probe", { bus: connect.stdout.trim(), networkDisabled: process.env.CODEX_SANDBOX_NETWORK_DISABLED ?? null, thread: process.env.CODEX_THREAD_ID ?? null,
  wroteInside: writes("inside.tmp"), wroteOutside: writes(path.join(root, "outside", label)), tokenVariables: Object.keys(process.env).filter((name) => name.includes("TOKEN")) });

const token = gh(["auth", "token", "--hostname", host]);
report("gh-auth-token", { exit: token.exit, error: token.error, length: token.stdout.trim().length, said: said(token) });
const status = gh(["auth", "status", "--hostname", host]);
const shown = `${status.stdout}${status.stderr}`;
report("gh-auth-status", { exit: status.exit, error: status.error, source: shown.includes("(keyring)") ? "keyring" : shown.includes("hosts.yml)") ? "file" : null, said: said(status) });
const api = gh(["api", "user", "--hostname", host, "--jq", ".login"]);
report("gh-api-user", { exit: api.exit, error: api.error, login: api.exit === 0 ? api.stdout.trim() : null, said: said(api) });
// The credential helper as Git asks it, which also shows its answer where Git
// fails before it asks.
writeFileSync("helper-input.tmp", `protocol=https\nhost=${host}\n\n`);
const helper = gh(["auth", "git-credential", "get"], "helper-input.tmp");
report("credential-helper", { exit: helper.exit, error: helper.error, length: /^password=(.*)$/m.exec(helper.stdout)?.[1].length ?? 0, said: said(helper) });

const head = () => git("rev-parse", "HEAD").stdout.trim();
const ref = `refs/heads/${branch}`;
const listed = git("ls-remote", "origin");
report("ls-remote", { exit: listed.exit, error: listed.error, refs: listed.stdout.trim().split("\n").filter(Boolean).map((line) => line.split("\t")[1]), said: said(listed) });
appendFileSync("fixture.txt", `${label}\n`);
const committed = git("commit", "--quiet", "-m", `Fixture commit of ${label}`, "fixture.txt");
const first = head();
const push = git("push", "origin", `HEAD:${ref}`);
report("push", { commitExit: committed.exit, exit: push.exit, error: push.error, head: first, said: said(push) });
appendFileSync("fixture.txt", `${label} amended\n`);
const amended = git("commit", "--quiet", "--amend", "--no-edit", "fixture.txt");
const lease = git("push", `--force-with-lease=${ref}:${first}`, "origin", `HEAD:${ref}`);
report("lease-push", { commitExit: amended.exit, exit: lease.exit, error: lease.error, replaces: first, head: head(), said: said(lease) });
