import { describe, deviation, dot, estimate, mean, quarter, sum, windowSize, year } from "./allocation.ts"
import type { Mandate } from "./allocation.ts"

export const strategies = {
  passive: "AAPL + ACWI", apple: "Apple", world: "ACWI", equal: "Equal sleeve",
  minimum: "Min variance", cvar: "Min CVaR", put: "CVaR + put", collar: "CVaR + collar",
}
export type Strategy = keyof typeof strategies
export const keys = Object.keys(strategies) as Strategy[]

function normal(x: number) {
  const t = 1 / (1 + .2316419 * Math.abs(x))
  const poly = t * (.31938153 + t * (-.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
  const right = Math.exp(-x * x / 2) * poly / Math.sqrt(2 * Math.PI)
  return x < 0 ? right : 1 - right
}

// European option value per dollar of initial adjusted AAPL, r = q = 0.
export function hedgeValue(spot: number, days: number, vol: number, collar: boolean) {
  function call(strike: number) {
    const sigma = vol * Math.sqrt(days / year)
    if (!sigma) return Math.max(0, spot - strike)
    const d1 = Math.log(spot / strike) / sigma + sigma / 2
    return spot * normal(d1) - strike * normal(d1 - sigma)
  }
  const put = Math.max(0, call(.9) + .9 - spot)
  return put - (collar ? call(1.2) : 0)
}

export function drawdowns(nav: number[]) {
  let peak = nav[0]
  return nav.map(value => {
    peak = Math.max(value, peak)
    return value / peak - 1
  })
}

export function performance(nav: number[], benchmark: number[]) {
  const daily = nav.slice(1).map((v, i) => v / nav[i] - 1)
  const risk = describe(daily)
  const drawdown = drawdowns(nav)
  const worst = Math.min(...drawdown)
  const cagr = (nav[nav.length - 1] / nav[0]) ** (year / daily.length) - 1
  const downside = Math.sqrt(year * mean(daily.map(x => Math.min(0, x) ** 2)))
  return {
    ...risk, drawdown, worst, cagr,
    tracking: deviation(daily.map((r, i) => r - (benchmark[i + 1] / benchmark[i] - 1))) * Math.sqrt(year),
    sharpe: risk.volatility > 1e-12 ? risk.annual / risk.volatility : null,
    sortino: downside ? risk.annual / downside : null,
    calmar: worst ? cagr / -worst : null,
  }
}

function account(length: number, capital: number) {
  return {
    nav: [capital], balances: Array.from({ length }, (_, i) => i === 0 ? capital : 0),
    turnover: 0, fees: 0, premium: 0,
  }
}

function simulateBlock(book: ReturnType<typeof account>, key: Strategy, weights: number[],
  block: number[][], m: Mandate, vol: number) {
  const start = sum(book.balances)
  const traded = sum(weights.map((w, j) => Math.abs(w - book.balances[j] / start)))
  book.turnover += traded / 2
  const fee = start * traded * m.costBps / 10_000
  book.fees += fee
  const hedge = key === "collar" || key === "put"
  const price = hedge ? hedgeValue(1, quarter, vol, key === "collar") : 0
  // Premium is funded from current wealth. Notional cannot exceed the funded Apple position.
  const fraction = m.budget === 0 ? 0 : price > 0 ? Math.min(m.apple, m.budget / 4 / price) : m.apple
  const invested = (start - fee) / (1 + price * fraction)
  const notional = hedge ? invested * fraction : 0
  book.premium += notional * price
  book.balances = weights.map(w => invested * w)
  let spot = 1
  for (const [i, row] of block.entries()) {
    spot *= 1 + row[0]
    for (let j = 0; j < weights.length; j++) book.balances[j] *= 1 + row[j]
    const remaining = quarter - i - 1
    const option = notional ? notional * hedgeValue(spot, remaining, vol, key === "collar") : 0
    book.nav.push(sum(book.balances) + option)
    if (remaining === 0) book.balances[0] += option
  }
}

// start and end are indices of closing dates. Row i is the return from close i to i+1.
export function runBacktest(rows: number[][], start: number, end: number, m: Mandate) {
  if (start < windowSize + 1 || end > rows.length || end - start < 2) throw new Error("Insufficient dates")
  const books = Object.fromEntries(keys.map(k => [k, account(rows[0].length, m.capital)])) as
    Record<Strategy, ReturnType<typeof account>>
  for (let i = start; i < end; i += quarter) {
    // Lag inputs by one session before trading at the close.
    const past = rows.slice(i - 1 - windowSize, i - 1)
    const { minimum, cvar, equal } = estimate(past, m)
    const vol = deviation(past.slice(-quarter).map(r => r[0])) * Math.sqrt(year)
    const zeros = rows[0].slice(2).map(() => 0)
    const targets = {
      passive: [m.apple, 1 - m.apple, ...zeros], apple: [1, 0, ...zeros], world: [0, 1, ...zeros],
      equal, minimum, cvar, put: cvar, collar: cvar,
    }
    const block = rows.slice(i, Math.min(i + quarter, end))
    for (const key of keys) simulateBlock(books[key], key, targets[key], block, m, vol)
  }
  return keys.map(key => ({
    key, ...books[key], ...performance(books[key].nav, books.passive.nav),
  }))
}
