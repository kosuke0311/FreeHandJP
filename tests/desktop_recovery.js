"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const recovery = require("../desktop/recovery");
const root = fs.mkdtempSync(path.join(os.tmpdir(), "freehand-recovery-test-"));
const file = path.join(root, "recovery.json");
// Windows does not report POSIX permission bits. Check what the app requests at creation on every platform.
const write = fs.writeFileSync;
let mode;
fs.writeFileSync = (dest, data, options) => {
  if (dest === file + ".tmp") mode = options.mode;
  return write(dest, data, options);
};
try {
  recovery.save(file, { "freehand.drafts": { a: "first", b: "other" }, "freehand.sideWidth": "300" });
  recovery.save(file, { "freehand.drafts": { a: "latest" } });
  recovery.ack(file, { "freehand.drafts": { a: "first", b: "other" }, "freehand.sideWidth": "300" });
  assert.deepEqual(recovery.read(file), { "freehand.drafts": { a: "latest" } });
  recovery.ack(file, { "freehand.drafts": { a: "latest" } });
  assert.deepEqual(recovery.read(file), {});
  assert.throws(() => recovery.save(file, { credentials: "forbidden" }));
  assert.equal(mode, 0o600);
  if (process.platform !== "win32") assert.equal(fs.statSync(file).mode & 0o777, 0o600);   // no mode bits there
} finally { fs.rmSync(root, { recursive: true, force: true }); }
