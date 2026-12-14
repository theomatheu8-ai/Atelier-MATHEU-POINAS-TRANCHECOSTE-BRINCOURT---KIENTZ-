import { spawn } from "node:child_process"
import { dirname } from "node:path"
import { defineConfig, type Plugin } from "vite"
import { findPython } from "../.environnement/python.ts"

const frontend = import.meta.dirname
const repo = dirname(frontend)
const apiPort = Number(process.env.MERIDIAN_API_PORT || 4178)

// En dev, Vite lance l’API Python et lui transmet /api.
const pythonApi = (): Plugin => ({
  name: "python-api",
  apply: "serve",
  configureServer(server) {
    const api = spawn(findPython(), ["-m", "backend", "--port", String(apiPort)], {
      cwd: repo,
      stdio: ["ignore", "ignore", "inherit"],
    })
    server.httpServer?.once("close", () => api.kill())
    process.once("exit", () => api.kill())
  },
})

export default defineConfig({
  root: frontend,
  base: "./",
  publicDir: false,
  plugins: [pythonApi()],
  server: { proxy: { "/api": `http://127.0.0.1:${apiPort}` } },
  build: { outDir: `${repo}/dist`, emptyOutDir: true },
})
