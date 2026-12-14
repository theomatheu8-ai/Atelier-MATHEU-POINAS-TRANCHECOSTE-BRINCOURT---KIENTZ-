import { test } from "node:test"
import assert from "node:assert/strict"
import { correlation, histogram, numeric, paired, summarize } from "../frontend/statistics.ts"

test("summary uses equal weights, population deviation and strictly positive values", () => {
  assert.deepEqual(summarize([4, 0, -2, 2]), {
    average: 1, median: 1, deviation: Math.sqrt(5), positive: 50,
  })
  assert.equal(summarize([5, 1, 3])?.median, 3)
  assert.equal(summarize([]), null)
  assert.equal(numeric(" "), null)
  assert.equal(numeric("NaN"), null)
  assert.equal(numeric("0"), 0)
})

const rows = [["1", "3"], ["2", "2"], ["2", "1"], [null, "20"], ["4", ""]]
const pairs = (ranked: boolean) => paired(rows, row => row[0], row => row[1], ranked)

test("Pearson uses complete pairs and handles constant or insufficient data", () => {
  const points = pairs(false)
  assert.equal(points.length, 3)
  assert.ok(Math.abs(correlation(points)! + Math.sqrt(3) / 2) < 1e-10)
  assert.equal(correlation(points.slice(1)), null)
  assert.equal(correlation(points.map(p => ({ ...p, x: 0.1 }))), null)
  assert.equal(correlation(points.map(p => ({ ...p, x: p.y }))), 1)
})

test("Spearman ranks after pairwise deletion and averages ties", () => {
  assert.deepEqual(pairs(true).map(p => [p.x, p.y]), [[1, 3], [2.5, 2], [2.5, 1]])
  const nonlinear = [["1", "100"], ["2", "4"], ["3", "0"]]
  assert.equal(correlation(paired(nonlinear, p => p[0], p => p[1], true)), -1)
})

test("histogram includes upper endpoint once and handles constant data", () => {
  assert.deepEqual(histogram([-1, 0, 1, 2, 3], 2).map(b => b.size), [2, 3])
  assert.deepEqual(histogram([2, 2], 8), [{ low: 2, high: 2, size: 2 }])
  assert.deepEqual(histogram([], 4), [])
})
