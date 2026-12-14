export const assets = {
  AAPL: "Apple", ACWI: "Global equities",
  XLV: "US health care", XLP: "US staples", XLI: "US industrials", XLU: "US utilities", XLE: "US energy",
  EWJ: "Japan", EZU: "Eurozone", EEM: "Emerging markets", EWC: "Canada", EWA: "Australia",
  IEF: "US Treasuries 7–10Y", GLD: "Gold",
}
export type SymbolId = keyof typeof assets
export const symbols = Object.keys(assets) as SymbolId[]
export type Funds = Partial<Record<SymbolId, {date: string; weights: Record<string, number>; url: string}>>
export type History = { dates: string[]; prices: Record<SymbolId, number[]>; funds?: Funds }
export type Mandate = {
  capital: number
  apple: number
  cap: number
  defensive: boolean
  costBps: number
  budget: number
  includeACWI?: boolean
}
export const defaults: Mandate = {
  capital: 10_000_000, apple: .3, cap: .15, defensive: true, costBps: 5, budget: .015,
}
export const windowSize = 504
export const year = 252
export const quarter = 63

export function validate(data: History) {
  const { dates, prices } = data
  if (Object.values(data.funds ?? {}).some(fund =>
    !/^\d{4}-\d{2}-\d{2}$/.test(fund.date) || !Number.isFinite(Date.parse(fund.date)) ||
    !fund.weights || typeof fund.weights !== "object" || typeof fund.url !== "string" ||
    Object.values(fund.weights).some(w => !Number.isFinite(w) || w < 0 || w > 1))) {
    throw new Error("Invalid fund data")
  }
  if (!Array.isArray(dates) || dates.length < windowSize + year + 2 ||
      dates.some((d, i) => !/^\d{4}-\d{2}-\d{2}$/.test(d) || !Number.isFinite(Date.parse(d)) || (i && d <= dates[i - 1])) ||
      symbols.some(s => !Array.isArray(prices[s]) || prices[s].length !== dates.length ||
        prices[s].some(p => !Number.isFinite(p) || p <= 0))) {
    throw new Error("Invalid or insufficient history")
  }
}

export function universe(m: Mandate) {
  const selected = symbols.filter(s => m.defensive || (s !== "GLD" && s !== "IEF"))
  if ((selected.length - 2) * m.cap < 1 - 1e-10) throw new Error("The ETF cap is too low to invest the sleeve.")
  return selected
}

// Each row holds synchronous adjusted close returns in the order of the selected universe.
export function dailyReturns(data: History, selected: SymbolId[]) {
  return data.dates.slice(1).map((_, i) => selected.map(s => data.prices[s][i + 1] / data.prices[s][i] - 1))
}

export const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
export const mean = (xs: number[]) => sum(xs) / xs.length
export function dot(a: number[], b: number[]) {
  let total = 0
  for (let i = 0; i < a.length; i++) total += a[i] * b[i]
  return total
}

export function deviation(xs: number[]) {
  const mu = mean(xs)
  return Math.sqrt(sum(xs.map(x => (x - mu) ** 2)) / (xs.length - 1))
}

// Empirical lower 5% tail. A fractional observation completes the tail at the boundary.
export function tail(xs: number[]) {
  const order = xs.map((_, i) => i).sort((a, b) => xs[a] - xs[b])
  const mass = xs.length / 20
  const indices = order.slice(0, Math.ceil(mass))
  const weights = indices.map((_, i) => Math.min(1, mass - i) / mass)
  return {
    var95: -xs[indices[indices.length - 1]],
    es95: -dot(weights, indices.map(i => xs[i])),
    indices, weights,
  }
}

// Euclidean projection onto sum(w) = 1, 0 <= w <= cap.
export function project(values: number[], cap: number) {
  if (cap * values.length < 1 - 1e-10) throw new Error("Infeasible cap")
  let low = Math.min(...values) - cap, high = Math.max(...values)
  const clip = (v: number) => Math.min(cap, Math.max(0, v))
  for (let k = 0; k < 44; k++) {
    const mid = (low + high) / 2
    if (sum(values.map(v => clip(v - mid))) > 1) low = mid
    else high = mid
  }
  return values.map(v => clip(v - high))
}

// ACWI always occupies column 1, even when reserved for the benchmark.
export function estimate(sample: number[][], m: Mandate) {
  const columns = sample[0].map((_, i) => sample.map(row => row[i]))
  const centered = columns.map(col => {
    const avg = mean(col)
    return col.map(x => x - avg)
  })
  const covariance = centered.map(a => centered.map(b => dot(a, b) / (sample.length - 1)))
  const offset = m.includeACWI ? 1 : 2
  const sleeve = columns.slice(offset)
  const combine = (w: number[]) => [m.apple, ...(m.includeACWI ? [] : [0]), ...w.map(v => v * (1 - m.apple))]
  if (m.apple === 1) {
    const allApple = columns.map((_, i) => Number(i === 0))
    return { minimum: allApple, cvar: allApple, equal: allApple, covariance }
  }
  const equal = sleeve.map(() => 1 / sleeve.length)
  const bound = sum(covariance.slice(offset).map((row, i) => row[i + offset])) || 1
  let weights = equal
  for (let k = 0; k < 350; k++) {
    const full = combine(weights)
    const next = project(weights.map((v, j) => v - dot(covariance[j + offset], full) / bound), m.cap)
    const done = next.every((v, j) => Math.abs(v - weights[j]) < 1e-8)
    weights = next
    if (done) break
  }
  const minimum = combine(weights)

  // Projected subgradient on empirical ES. Keep the best feasible iterate, including equal weights.
  let best = combine(equal)
  let loss = tail(sample.map(r => dot(r, best))).es95
  for (let k = 1; k <= 90; k++) {
    const full = combine(weights)
    const risk = tail(sample.map(r => dot(r, full)))
    if (risk.es95 < loss) {
      best = full
      loss = risk.es95
    }
    const direction = sleeve.map(col => dot(risk.weights, risk.indices.map(i => col[i])))
    weights = project(weights.map((v, j) => v + 3 * direction[j] / Math.sqrt(k)), m.cap)
  }
  return { minimum, cvar: best, equal: combine(equal), covariance }
}

export function describe(returns: number[]) {
  const risk = tail(returns)
  return {
    annual: mean(returns) * year,
    volatility: deviation(returns) * Math.sqrt(year),
    var95: risk.var95, es95: risk.es95,
  }
}
