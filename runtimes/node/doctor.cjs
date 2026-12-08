#!/usr/bin/env node
"use strict";

const help = "Usage: traceforge doctor [--send]\n--send submits one synthetic trace to the configured workspace.";
const args = process.argv.slice(2);
if (args.includes("--help") || args.includes("-h")) {
  console.log(help);
} else if (args[0] !== "doctor" || args.length > 2 || (args[1] !== undefined && args[1] !== "--send")) {
  console.error(help);
  process.exitCode = 2;
} else {
  require("./preload.cjs").doctor(args[1] === "--send").then(
    code => { process.exitCode = code; },
    () => {
      console.error("TraceForge could not load its dependencies. Check the installed package and run npm ls.");
      process.exitCode = 1;
    },
  );
}
