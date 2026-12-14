import { spawnSync } from "node:child_process"
import { existsSync } from "node:fs"
import { homedir } from "node:os"
import { isAbsolute, join } from "node:path"

// Probe the interpreter, not just the executable name (Windows Store aliases).
export function findPython() {
  const win = process.platform === "win32"
  const local = win ? "Scripts/python.exe" : "bin/python"
  const candidates = [
    process.env.MERIDIAN_PYTHON,
    join(process.cwd(), ".venv", local),
    process.env.VIRTUAL_ENV && join(process.env.VIRTUAL_ENV, local),
    process.env.CONDA_PREFIX && join(process.env.CONDA_PREFIX, win ? "python.exe" : "bin/python"),
    ...(win ? ["py", "python", "python3"] : ["python3", "python"]),
    ...(win ? [
      join(homedir(), "miniconda3", "python.exe"),
      join(homedir(), "anaconda3", "python.exe"),
      process.env.ProgramData && join(process.env.ProgramData, "anaconda3", "python.exe"),
    ] : []),
  ]
  const probe = "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')"
  for (const command of new Set(candidates)) {
    if (!command || (isAbsolute(command) && !existsSync(command))) continue
    const result = spawnSync(command, [...(command === "py" ? ["-3"] : []), "-c", probe], {
      encoding: "utf8", windowsHide: true, timeout: 5000,
      env: { ...process.env, PYTHONIOENCODING: "utf-8" },
    })
    if (result.status === 0 && existsSync(result.stdout.trim())) return result.stdout.trim()
  }
  throw new Error("Python 3.9+ introuvable. Installez Python ou activez votre environnement Conda, puis relancez npm start.")
}
