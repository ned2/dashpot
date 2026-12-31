// The fixture's language server: answers what Claude Code needs to start one,
// and says in a log which process it is, where it works, which files it is
// told of and what ended it. It ends as the protocol asks, on `exit` or when
// its input closes, so it shows what Claude Code does with a server and
// nothing of how a real one behaves.
//
// Usage: node language-server.mjs <log.jsonl>
import { appendFileSync } from "node:fs";
import path from "node:path";

const log = (event, fields = {}) => appendFileSync(process.argv[2], JSON.stringify({ event, pid: process.pid, at: Date.now(), ...fields }) + "\n");
const end = (by) => { log("end", { by }); process.exit(0); };
const send = (message) => {
  const body = JSON.stringify({ jsonrpc: "2.0", ...message });
  process.stdout.write(`Content-Length: ${Buffer.byteLength(body)}\r\n\r\n${body}`);
};
const receive = ({ id, method, params }) => {
  const uri = params?.textDocument?.uri;
  log("message", { method, file: uri && path.basename(uri) });
  if (method === "exit") end("exit");
  if (id === undefined || method === undefined) return;
  send({ id, result: method === "initialize" ? { capabilities: { textDocumentSync: 1 } } : null });
};

log("start", { ppid: process.ppid, cwd: process.cwd() });
for (const signal of ["SIGTERM", "SIGHUP", "SIGINT"]) process.on(signal, () => end(signal));
process.stdout.on("error", () => {});
let buffer = Buffer.alloc(0);
process.stdin.on("data", (chunk) => {
  buffer = Buffer.concat([buffer, chunk]);
  for (;;) {
    const header = buffer.indexOf("\r\n\r\n");
    if (header < 0) return;
    const start = header + 4;
    const length = Number(/content-length: *(\d+)/i.exec(buffer.toString("utf8", 0, header))[1]);
    if (buffer.length < start + length) return;
    const message = JSON.parse(buffer.toString("utf8", start, start + length));
    buffer = buffer.subarray(start + length);
    receive(message);
  }
});
process.stdin.on("end", () => end("input closed"));
