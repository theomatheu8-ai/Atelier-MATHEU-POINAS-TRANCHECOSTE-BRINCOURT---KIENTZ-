import { spawnSync } from "node:child_process"
import { findPython } from "./python.ts"

const result = spawnSync(findPython(), process.argv.slice(2), { stdio: "inherit" })
if (result.error) throw result.error
process.exitCode = result.status ?? 1
