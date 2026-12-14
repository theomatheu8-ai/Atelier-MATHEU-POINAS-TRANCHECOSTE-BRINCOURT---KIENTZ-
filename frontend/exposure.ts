import { date, escape, quantity, webUrl } from "./format.ts"
import type { Funds, SymbolId } from "./allocation.ts"
import { appleExposure } from "./screen.ts"

const pct = (n: number) => quantity(n * 100, "%")

export function exposureCard(ids: SymbolId[], w: number[], funds: Funds, capital: number, apple: number) {
  const active = appleExposure(ids, w, funds)
  const passive = appleExposure(["AAPL", "ACWI"], [apple, 1 - apple], funds)
  const row = (label: string, exposure: typeof active) => {
    const { direct, indirect, total, missing } = exposure
    return `<div class="exposure-item"><div><strong>${label}</strong>
      <b class="number">${missing ? "≥ " : ""}${pct(total)}</b></div>
      <div class="stack"><i style="width:${direct * 100}%"></i><i style="width:${indirect * 100}%"></i></div>
      <small>${pct(direct)} direct · ${pct(indirect)} via funds${missing ? " · " + pct(missing) + " unknown" : ""}
      · ${quantity(total * capital, "USD", false, true)} known</small></div>`
  }
  const sources = [...new Set([...ids.filter((s, i) => s !== "AAPL" && w[i] > 0), "ACWI" as const])]
  return `<section class="apple-card surface">
    <h2>Apple exposure</h2>${row("Target", active)}${row("Passive mix", passive)}
    <details><summary>Fund weights &amp; sources</summary>
      <p>Reported stock weights, rounded by the providers. No derivative exposure. GLD is treated as physical gold.</p>
      ${sources.map(id => {
        if (id === "GLD") return ""
        const f = funds[id]
        const url = webUrl(f?.url ?? null)
        const source = id.startsWith("XL") ? "State Street" : "iShares"
        return `<div class="lab-line"><strong>${escape(id)}</strong>${f ?
          `<span>${pct(f.weights.AAPL ?? 0)} · ${date(f.date)} · ${url ? `<a href="${url}" target="_blank" rel="noopener noreferrer">${source} ↗</a>` : source}</span>` : "Unavailable"}</div>`
      }).join("")}
    </details></section>`
}
