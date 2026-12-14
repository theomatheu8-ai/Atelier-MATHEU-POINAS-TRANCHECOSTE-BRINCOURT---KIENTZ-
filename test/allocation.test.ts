import { test } from "node:test"
import assert from "node:assert/strict"
import { dailyReturns, defaults, estimate, project, sum, tail, universe, validate, windowSize } from "../frontend/allocation.ts"
import { drawdowns, hedgeValue, performance, runBacktest } from "../frontend/backtest.ts"

function close(a: number, b: number, error = 1e-8) {
  assert.ok(Math.abs(a - b) < error, `${a} differs from ${b}`)
}

test("daily returns use common close dates and the selected column order", () => {
  const mock = { dates: ["a", "b"], prices: { AAPL: [2, 3], ACWI: [4, 3] } }
  assert.deepEqual(dailyReturns(mock, ["ACWI", "AAPL"]), [[-.25, .5]])
  assert.throws(() => validate(mock))
  assert.ok(!universe({ ...defaults, defensive: false }).includes("GLD"))
})

test("projection respects the sleeve budget, non-negativity and caps", () => {
  const w = project([-2, 4, .5, .5], .4)
  w.forEach((v, i) => close(v, [0, .4, .3, .3][i]))
  assert.throws(() => project([1, 0], .4))
})

test("optimisation offsets fixed Apple risk and excludes ACWI", () => {
  const sample = Array.from({ length: 100 }, (_, i) => {
    const x = i % 2 ? .01 : -.01
    return [x, x, x, -x]
  })
  const { minimum, cvar } = estimate(sample, { ...defaults, apple: .3, cap: 1 })
  for (const w of [minimum, cvar]) {
    close(sum(w), 1)
    close(w[0], .3)
    close(w[1], 0)
    close(w[3], .5, .001)
  }
  for (const w of [estimate(sample, { ...defaults, cap: .6 }).minimum, estimate(sample, { ...defaults, cap: .6 }).cvar]) {
    close(w[3], .42)
  }
})

test("daily 95% historical losses include a fractional threshold day", () => {
  const result = tail([-.2, -.1, ...Array(28).fill(.05)])
  close(result.var95, .1)
  close(result.es95, .25 / 1.5)
})

test("European put and collar payoffs, zero volatility and at-the-money proxy pricing", () => {
  close(hedgeValue(.6, 0, .25, false), .3)
  close(hedgeValue(1.5, 0, .25, true), -.3)
  close(hedgeValue(1.5, 0, .25, false), 0)
  close(hedgeValue(1, 63, 0, false), 0)
  close(hedgeValue(1, 63, .2, false), .0071238, .000001)
})

test("drawdowns use running peaks and relative performance uses synchronous daily returns", () => {
  const nav = [100, 120, 90, 99]
  close(drawdowns(nav)[2], -.25)
  const p = performance(nav, nav)
  close(p.worst, -.25)
  close(p.tracking, 0)
  close(p.cagr, .99 ** 84 - 1)
  assert.equal(performance([100, 100, 100], [100, 100, 100]).sharpe, null)
})

const start = windowSize + 1
const m = { ...defaults, capital: 100, cap: 1, costBps: 0 }
const history = Array.from({ length: start }, (_, i) => {
  const x = i % 2 ? .015 : -.015
  return [x, 0, x, -x]
})
const flat = Array.from({ length: 63 }, () => [0, 0, 0, 0])
const result = (rows, params = m) => Object.fromEntries(
  runBacktest(rows, start, rows.length, params).map(r => [r.key, r]))

test("no future prices or same-close signals affect earlier trading", () => {
  const block = [[.2, 0, .05, -.05], ...flat]
  const first = result([...history, ...block])
  const future = result([...history, ...block, [-.5, .8, .3, .1]])
  const sameClose = result([...history.slice(0, -1), [-.7, 0, .8, -.5], ...block])
  for (const k in first) {
    assert.deepEqual(first[k].nav, future[k].nav.slice(0, -1))
    // At the second rebalance the modified observation legitimately enters the window.
    assert.deepEqual(first[k].nav.slice(0, 64), sameClose[k].nav.slice(0, 64))
  }
  close(first.passive.nav[1], 106)
  close(first.apple.nav[1], 120)
  close(first.minimum.nav[1], 104.5, .0001)
})

test("fees apply to both sides of initial sale and hedge premiums are funded", () => {
  const r = result([...history, ...flat], { ...m, costBps: 10 })
  close(r.passive.fees, .14)
  close(r.passive.turnover, .7)
  close(r.apple.fees, 0)
  close(r.passive.nav.at(-1), 99.86)
  assert.ok(r.put.premium > 0 && r.put.premium <= m.budget * 100 / 4)
  close(r.put.nav.at(-1) + r.put.premium + r.put.fees, 100)
  const off = result([...history, ...flat], { ...m, budget: 0 })
  assert.deepEqual(off.put.nav, off.cvar.nav)
  assert.deepEqual(off.collar.nav, off.cvar.nav)
})
