import { test } from "node:test"
import assert from "node:assert/strict"
import { defaults, estimate, sum, symbols } from "../frontend/allocation.ts"
import { appleExposure, screen } from "../frontend/screen.ts"

const funds = Object.fromEntries(symbols.map(id => [id, {weights: {}}]))
funds.ACWI.weights = { AAPL: .0524, "7203.T": .002 }
funds.EWJ.weights = { "7203.T": .042 }
funds.EZU.weights = { "OR.PA": .015 }
const news = (...tickers: string[]) => ({excluded_tickers: tickers.map(ticker => ({ticker}))})

test("Apple exposure is weighted, with unknown holdings reported separately", () => {
  const x = appleExposure(["AAPL", "ACWI"], [.3, .7], funds)
  assert.ok(Math.abs(x.indirect - .03668) < 1e-10)
  assert.ok(Math.abs(x.total - .33668) < 1e-10)
  const partial = appleExposure(["AAPL", "EWJ", "GLD"], [.3, .6, .1], {})
  assert.equal(partial.missing, .6)
  assert.equal(partial.total, .3)
})

test("screen removes funds with excluded issuers without changing the historical mandate", () => {
  const original = {...defaults, includeACWI: true}
  const out = screen(original, funds, news("7203.T"))
  assert.equal(out.ids.includes("EWJ"), false)
  assert.equal(out.effective.includeACWI, false)
  assert.equal(out.ids[1], "ACWI")
  assert.equal(original.includeACWI, true)
  assert.equal(screen(original, funds).ids.includes("EWJ"), true)
  assert.equal(screen(original, funds, news("AAPL")).effective.apple, 0)
  assert.equal(screen(original, funds, { ...news(), parameters: {keep_aapl_weight: .25} }).effective.apple, .25)
})

test("unidentified funds are blocked and infeasible caps are surfaced", () => {
  const out = screen({...defaults, cap: .1, defensive: false}, funds, news("OR.PA"))
  assert.equal(out.feasible, false)
  assert.equal(out.count, 9)
  assert.equal(screen(defaults, {}, news("AAPL")).feasible, false)
})

test("all allocators honour the excluded Apple target and optional ACWI sleeve", () => {
  const original = {...defaults, includeACWI: true}
  const sample = Array.from({length: 80}, (_, i) => symbols.map((_, j) => .01 * Math.cos(i * j)))
  const out = estimate(sample, original)
  assert.ok(out.equal[1] > 0)
  assert.ok(appleExposure(symbols, out.equal, funds).total > original.apple)
  const filtered = estimate(sample, screen(original, funds, news("AAPL")).effective)
  for (const w of [filtered.equal, filtered.minimum, filtered.cvar]) {
    assert.equal(w[0], 0)
    assert.equal(w[1], 0)
    assert.ok(Math.abs(sum(w) - 1) < 1e-8)
  }
})
