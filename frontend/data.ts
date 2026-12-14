import type { Issuer, WorkshopSnapshot } from "./types.ts"
import { date, escape, quantity } from "./format.ts"
import { metric } from "./view.ts"
import { correlation, histogram, numeric, paired, summarize } from "./statistics.ts"
import "./data.css"

const indicators = [
  { key: "return1m", label: "1M return", short: "1M", unit: "%" },
  { key: "return1y", label: "1Y return", short: "1Y", unit: "%" },
  { key: "revenueGrowth", label: "Revenue growth", short: "Rev.", unit: "%" },
  { key: "operatingMargin", label: "Operating margin", short: "Margin", unit: "%" },
  { key: "evToEbitda", label: "EV / EBITDA", short: "EV", unit: "×" },
  { key: "netDebtToEbitda", label: "Net debt / EBITDA", short: "Debt", unit: "×" },
] as const
type Indicator = typeof indicators[number]

function compare(rows: Issuer[], x: Indicator, y: Indicator, ranked: boolean) {
  return paired(rows, row => row[x.key], row => row[y.key], ranked)
}

function heatmap(rows: Issuer[], x: Indicator, y: Indicator, ranked: boolean) {
  const cells = indicators.map((row, i) => {
    const values = indicators.map((col, j) => {
      const points = compare(rows, col, row, ranked)
      const r = correlation(points)
      const label = r === null ? "—" : r.toFixed(2)
      const title = `${row.label} × ${col.label} · ${label} · n = ${points.length}`
      const color = r === null ? "transparent" :
        `color-mix(in srgb, ${r < 0 ? "#db765f" : "#41bfb9"} ${Math.abs(r) * 100}%, #222b30)`
      const style = `background:${color};color:${r !== null && Math.abs(r) > .62 ? "#070d10" : "#fff"}`
      return `<td>${i === j ? `<span title="${title}" style="${style}">${label}</span>` :
        `<button type="button" data-row="${i}" data-col="${j}" aria-label="${title}" title="${title}"
          aria-pressed="${row === y && col === x}" style="${style}">${label}</button>`}</td>`
    })
    return `<tr><th scope="row">${row.label}</th>${values.join("")}</tr>`
  })
  return `<div class="table-scroll"><table class="heat" aria-label="Indicator correlations">
    <thead><tr><th scope="col">Y ↓ &nbsp; X →</th>${indicators.map(col =>
      `<th scope="col" title="${col.label}">${col.short}</th>`).join("")}</tr></thead>
    <tbody>${cells.join("")}</tbody></table></div>
    <div class="heat-key muted">−1 <i></i> +1 <span>— insufficient data or no variation</span></div>`
}

function scale(values: number[], start: number, end: number) {
  const min = Math.min(...values)
  const max = Math.max(...values)
  const pad = (max - min) * .05 || 1
  const low = min - pad, high = max + pad
  return {
    project: (v: number) => start + (v - low) / (high - low) * (end - start),
    ticks: min === max ? [min] : Array.from({ length: 5 }, (_, i) => min + (max - min) * i / 4),
  }
}

function scatter(rows: Issuer[], x: Indicator, y: Indicator, ranked: boolean) {
  const points = compare(rows, x, y, ranked)
  if (!points.length) return '<p class="empty">No complete pairs for this selection.</p>'
  const r = correlation(points)
  const sx = scale(points.map(p => p.x), 66, 504)
  const sy = scale(points.map(p => p.y), 248, 16)
  const axis = (item: Indicator) => `${item.label} (${ranked ? "rank" : item.unit})`
  const marks = points.sort((a, b) => Number(!!a.row.fundWeight) - Number(!!b.row.fundWeight)).map(({ row, x: vx, y: vy }) => {
    const title = `${escape(row.name)} · ${x.label} ${quantity(row[x.key], x.unit)} · ${y.label} ${quantity(row[y.key], y.unit)}`
    return `<a href="#research/${encodeURIComponent(row.id)}" aria-label="${title}">
      <title>${title}</title><circle cx="${sx.project(vx)}" cy="${sy.project(vy)}" r="${row.fundWeight ? 5 : 4}"
        class="${row.fundWeight ? "holding" : ""}"/></a>`
  })
  return `<div class="panel-heading"><span>↑ ${axis(y)}</span>
    <span class="number">${ranked ? "ρ" : "r"} = ${r?.toFixed(2) ?? "—"} · n = ${points.length}</span></div>
    <svg class="scatter" viewBox="0 0 530 300" aria-label="${axis(x)} versus ${axis(y)}">
      ${sy.ticks.map(t => `<g transform="translate(0 ${sy.project(t)})"><path d="M66 0H504"/>
        <text x="58" y="4" text-anchor="end">${quantity(t)}</text></g>`).join("")}
      ${sx.ticks.map(t => `<g transform="translate(${sx.project(t)} 0)"><path d="M0 16V248"/>
        <text y="266">${quantity(t)}</text></g>`).join("")}
      <text x="285" y="293">${axis(x)} →</text>
      ${marks.join("")}
    </svg>
    <p class="muted"><span class="dot">●</span> Other issuers &nbsp; <span class="dot holding">●</span> Simulated holdings · Select a point to open Research.</p>`
}

function distribution(values: number[], unit: string) {
  const bins = histogram(values, Math.min(12, Math.ceil(Math.sqrt(values.length))))
  const peak = Math.max(...bins.map(bin => bin.size))
  if (!bins.length) return '<p class="empty">No values available.</p>'
  return `<div class="bins">${bins.map(({ low, high, size }, i) => {
    const title = `[${quantity(low, unit)}, ${quantity(high, unit)}${i === bins.length - 1 ? "]" : ")"} · ${size} issuers`
    return `<div title="${title}" aria-label="${title}" tabindex="0">
      ${size}<i style="height:${size / peak * 80}%"></i></div>`
  }).join("")}</div>
  <div class="panel-heading number muted"><span>${quantity(bins[0].low, unit)}</span>
    <span>${quantity(bins.at(-1)!.high, unit)}</span></div>`
}

function sectorBars(rows: Issuer[], indicator: Indicator) {
  const groups = new Map<string, number[]>()
  for (const row of rows) {
    const value = numeric(row[indicator.key])
    if (value === null) continue
    const name = row.sector ?? "Unclassified"
    if (!groups.has(name)) groups.set(name, [])
    groups.get(name)!.push(value)
  }
  const sectors = [...groups].map(([name, values]) => ({
    name, n: values.length, median: summarize(values)!.median,
  })).sort((a, b) => b.median - a.median)
  const min = Math.min(0, ...sectors.map(s => s.median))
  const max = Math.max(0, ...sectors.map(s => s.median))
  const width = 100 / (max - min || 1)
  return sectors.map(({ name, n, median }) => `<div class="sector-bar">
    <span>${escape(name)} <small class="muted">· ${n}</small></span>
    <div><i style="left:${(Math.min(0, median) - min) * width}%;width:${Math.abs(median) * width}%;background:var(--${median < 0 ? "down" : "accent"})"></i></div>
    <span class="number">${quantity(median, indicator.unit)}</span></div>`).join("") || '<p class="empty">No values available.</p>'
}

export function renderData(content: HTMLElement, data: WorkshopSnapshot) {
  const sectors = [...new Set(data.issuers.flatMap(row => row.sector ?? []))].sort()
  content.innerHTML = `<div class="heading data-heading">
    <div><h1>Data</h1><p>Financial Modeling Prep · ${date(data.marketAsOf)} · Simulated portfolio</p></div>
    <div class="filters">
      <label>Coverage<select id="coverage"><option>All issuers</option><option>Simulated holdings</option></select></label>
      <label>Sector<select id="data-sector"><option value="">All sectors</option>${sectors.map(s => `<option>${escape(s)}</option>`).join("")}</select></label>
      <label>Indicator (Y)<select id="indicator">${indicators.map(i => `<option>${i.label}</option>`).join("")}</select></label>
      <label>Correlation<select id="method"><option>Pearson</option><option>Spearman</option></select></label>
    </div></div>
    <div id="analysis"></div>`
  const select = (id: string) => content.querySelector<HTMLSelectElement>("#" + id)!
  const result = content.querySelector<HTMLElement>("#analysis")!
  const indicator = select("indicator")
  indicator.selectedIndex = 1
  let x: Indicator = indicators[0]
  let y: Indicator = indicators[1]

  function update() {
    const ranked = select("method").selectedIndex === 1
    const sector = select("data-sector").value
    const holdings = select("coverage").selectedIndex === 1
    const rows = data.issuers.filter(row => (!holdings || row.fundWeight) && (!sector || row.sector === sector))
    if (!rows.length) {
      result.innerHTML = '<p role="status">No issuers match these filters. Try all sectors or all issuers.</p>'
      return
    }
    const values = rows.flatMap(row => numeric(row[y.key]) ?? [])
    const stats = summarize(values)
    result.innerHTML = `<dl class="metrics" aria-live="polite">
      ${metric("Mean · " + y.label, quantity(stats?.average ?? null, y.unit), `${values.length} of ${rows.length} issuers`)}
      ${metric("Median", quantity(stats?.median ?? null, y.unit), "Equal issuer weights")}
      ${metric("Standard deviation", quantity(stats?.deviation ?? null, y.unit === "%" ? "pp" : "×"), "Across issuers")}
      ${metric("Positive share", quantity(stats?.positive ?? null, "%"), "Values above zero")}
    </dl>
    <div class="analysis-grid">
      <section><h2>Correlation matrix</h2>
        <p class="muted">Select a cell to plot two indicators across issuers.</p>
        ${heatmap(rows, x, y, ranked)}
      </section>
      <section><h2>${x.label} vs ${y.label}</h2>${scatter(rows, x, y, ranked)}</section>
      <section><h2>${y.label} · distribution</h2><p class="muted">Issuer count per interval</p>
        ${distribution(values, y.unit)}</section>
      <section><h2>${y.label} · sector medians</h2><p class="muted">Sector · issuer count</p>
        ${sectorBars(rows, y)}</section>
    </div>
    <p class="data-note muted">${ranked ? "Spearman uses ranks within each pair, averaging ties." : "Pearson uses raw values and is sensitive to outliers."}
      Correlations require three complete pairs and variation on both axes. Statistics use available raw values.
      Standard deviation measures population dispersion across issuers. pp = percentage points.</p>`
  }

  content.querySelector(".data-heading")!.addEventListener("change", () => {
    const next = indicators[indicator.selectedIndex]
    if (next === x) x = y
    y = next
    update()
  })
  result.addEventListener("click", event => {
    const button = (event.target as Element).closest<HTMLButtonElement>("button[data-row]")
    if (!button) return
    indicator.selectedIndex = Number(button.dataset.row)
    y = indicators[indicator.selectedIndex]
    x = indicators[Number(button.dataset.col)]
    update()
    result.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus({ preventScroll: true })
  })
  update()
}
