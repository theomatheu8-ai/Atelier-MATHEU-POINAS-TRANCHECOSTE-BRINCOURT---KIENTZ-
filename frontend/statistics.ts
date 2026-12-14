export function numeric(value: string | null) {
  return value?.trim() && Number.isFinite(Number(value)) ? Number(value) : null
}

const mean = (values: number[]) => values.reduce((sum, value) => sum + value, 0) / values.length

export function summarize(values: number[]) {
  if (!values.length) return null
  const sorted = [...values].sort((a, b) => a - b)
  const n = sorted.length
  const average = mean(sorted)
  return {
    average,
    median: (sorted[Math.floor((n - 1) / 2)] + sorted[Math.floor(n / 2)]) / 2,
    deviation: Math.sqrt(mean(sorted.map(v => (v - average) ** 2))),
    positive: 100 * sorted.filter(v => v > 0).length / n,
  }
}

// Ties share the average of their one-based ranks.
function ranks(values: number[]) {
  const order = values.map((value, i) => ({ value, i })).sort((a, b) => a.value - b.value)
  const result = new Array<number>(values.length)
  for (let start = 0; start < order.length;) {
    let end = start + 1
    while (end < order.length && order[end].value === order[start].value) end++
    for (let j = start; j < end; j++) result[order[j].i] = (start + 1 + end) / 2
    start = end
  }
  return result
}

export function paired<T>(rows: T[], readX: (row: T) => string | null, readY: (row: T) => string | null, ranked: boolean) {
  const points = rows.flatMap(row => {
    const x = numeric(readX(row))
    const y = numeric(readY(row))
    return x === null || y === null ? [] : [{ row, x, y }]
  })
  if (ranked) {
    const xs = ranks(points.map(p => p.x))
    const ys = ranks(points.map(p => p.y))
    points.forEach((p, i) => { p.x = xs[i]; p.y = ys[i] })
  }
  return points
}

export function correlation(points: { x: number; y: number }[]) {
  if (points.length < 3) return null
  const mx = mean(points.map(p => p.x))
  const my = mean(points.map(p => p.y))
  let xx = 0, yy = 0, xy = 0
  for (const { x, y } of points) {
    xx += (x - mx) ** 2
    yy += (y - my) ** 2
    xy += (x - mx) * (y - my)
  }
  if (points.every(p => p.x === points[0].x) || points.every(p => p.y === points[0].y)) return null
  return Math.max(-1, Math.min(1, xy / Math.sqrt(xx * yy)))
}

export function histogram(values: number[], count: number) {
  if (!values.length) return []
  const min = Math.min(...values)
  const max = Math.max(...values)
  if (min === max) return [{ low: min, high: max, size: values.length }]
  const step = (max - min) / count
  const bins = Array.from({ length: count }, (_, i) => ({
    low: min + i * step, high: min + (i + 1) * step, size: 0,
  }))
  for (const v of values) bins[Math.min(count - 1, Math.floor((v - min) / step))].size++
  return bins
}
