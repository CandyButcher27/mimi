#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

// The skills come from GitHub, so a new mimi release needs no new npm version.
const cli = fileURLToPath(new URL("bin/cli.mjs", import.meta.resolve("skills/package.json")));
const args = [cli, "add", "CandyButcher27/mimi", "-g", "--skill", "*", ...process.argv.slice(2)];
process.exit(spawnSync(process.execPath, args, { stdio: "inherit" }).status ?? 1);
