import { createHash } from "node:crypto"
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs"
import { spawnSync } from "node:child_process"

if (Number(process.versions.node.split(".")[0]) < 24) {
  console.error("Meridian requiert Node.js 24 avec npm. Version détectée", process.version)
  process.exit(1)
}

// npm ci replaces node_modules. A running Vite instance can lock native files on Windows.
const locks = "node_modules/.vite/lock"
for (const name of existsSync(locks) ? readdirSync(locks) : []) {
  if (!name.endsWith(".json")) continue
  try {
    const lock = JSON.parse(readFileSync(`${locks}/${name}`, "utf8"))
    if (lock.command !== "dev" || !Number.isInteger(lock.pid) || lock.pid <= 0) continue
    process.kill(lock.pid, 0)
    console.error("Serveur déjà lancé. Ouvrez", lock.urls?.local?.[0] ?? "la page Vite", "ou arrêtez-le avec Ctrl+C.")
    process.exit(1)
  } catch {
    // Ignore stale or incomplete locks.
  }
}

const { findPython } = await import("./python.ts")
const python = findPython()
console.log("Python", python)

// Use the checked-in lockfile for both the UI and the platform-specific Vite binaries.
const stamp = "node_modules/.meridian-install"
const signature = createHash("sha256").update(readFileSync("package.json"))
  .update(readFileSync("package-lock.json")).update(process.platform + process.arch).digest("hex")
const pkg = JSON.parse(readFileSync("package.json", "utf8"))
const packages = Object.keys({ ...pkg.dependencies, ...pkg.devDependencies })
const ready = existsSync(stamp) && readFileSync(stamp, "utf8") === signature &&
  packages.every(name => existsSync(`node_modules/${name}/package.json`))
if (!ready) {
  console.log("Installation des dépendances", packages.join(", "))
  const install = spawnSync(process.execPath, [
    process.env.npm_execpath, "ci", "--include=dev", "--include=optional", "--no-audit", "--no-fund",
  ], { stdio: "inherit" })
  if (install.status !== 0) {
    console.error("Installation interrompue. Vérifiez le réseau et fermez les serveurs Vite de ce dossier.")
    process.exit(1)
  }
  writeFileSync(stamp, signature)
}

if (!existsSync("data/local/apple-history.json")) {
  console.log("Premier chargement des cours et des compositions des ETF…")
  const history = spawnSync(python, ["-m", "backend.history"], { stdio: "inherit" })
  if (history.status !== 0) {
    console.warn("Historique indisponible. Le tableau Investment reste accessible. Réessayez avec npm run history.")
  }
}
