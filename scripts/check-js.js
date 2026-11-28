import {readdirSync, readFileSync} from "node:fs";
import {join} from "node:path";
import {spawnSync} from "node:child_process";
import {createHash} from "node:crypto";

const files = readdirSync("extension").filter((name) => name.endsWith(".js"));
for (const name of files) {
  const check = spawnSync(process.execPath, ["--check", join("extension", name)], {stdio: "inherit"});
  if (check.status !== 0) process.exit(check.status || 1);
}
const manifest = JSON.parse(readFileSync(join("extension", "manifest.json"), "utf8"));
const id = [...createHash("sha256").update(Buffer.from(manifest.key, "base64")).digest().subarray(0, 16)]
  .map((byte) => String.fromCharCode(97 + (byte >> 4), 97 + (byte & 15))).join("");
if (id !== "lkpcfdojeppglfkcffphgpiapmgkmilo") {
  throw new Error(`Manifest public key does not match native origin: ${id}`);
}
for (const file of [manifest.background.service_worker, ...manifest.content_scripts.flatMap((item) => item.js)]) {
  readFileSync(join("extension", file));
}
console.log(`Checked ${files.length} extension scripts, manifest and native origin.`);
