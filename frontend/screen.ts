import { universe } from "./allocation.ts"
import type { Funds, Mandate, SymbolId } from "./allocation.ts"
import type { ExclusionsData } from "./types.ts"

// Current holdings are a snapshot. They must never determine a historical trading universe.
export function screen(m: Mandate, funds: Funds, news?: ExclusionsData) {
  const banned = news?.excluded_tickers.map(item => item.ticker) ?? []
  const blocked: { id: SymbolId; reasons: string[] }[] = []
  const ids = universe(m).filter(id => {
    if (id === "ACWI" && !m.includeACWI) return true
    const reasons = banned.filter(t => t === id || (funds[id]?.weights[t] ?? 0) > 0)
    if (banned.length && !funds[id] && id !== "AAPL" && id !== "GLD") reasons.push("unknown holdings")
    if (reasons.length) blocked.push({ id, reasons })
    // Keep both price series for covariance and reference calculations even if their targets are zero.
    return !reasons.length || id === "AAPL" || id === "ACWI"
  })
  const pin = news?.parameters?.keep_aapl_weight
  const apple = banned.includes("AAPL") ? 0 : pin && pin > 0 ? pin : m.apple
  const includeACWI = m.includeACWI && !blocked.some(b => b.id === "ACWI")
  const count = ids.length - (includeACWI ? 1 : 2)
  const feasible = apple === 1 || count * m.cap >= 1 - 1e-10
  return { ids, effective: { ...m, apple, includeACWI }, blocked, feasible, count }
}

export function appleExposure(ids: SymbolId[], weights: number[], funds: Funds) {
  let direct = 0, indirect = 0, missing = 0
  ids.forEach((id, i) => {
    if (id === "AAPL") direct += weights[i]
    else if (id === "GLD") return // Physical gold, no equity sleeve.
    else if (!funds[id]) missing += weights[i]
    else indirect += weights[i] * (funds[id]?.weights.AAPL ?? 0)
  })
  return { direct, indirect, total: direct + indirect, missing }
}
