import { assets, describe, dot, estimate, sum, windowSize, year } from "./allocation.ts"
import type { Funds, Mandate, SymbolId } from "./allocation.ts"
import { exposureCard } from "./exposure.ts"
import { appleExposure } from "./screen.ts"
import { date, quantity } from "./format.ts"
import { metric } from "./view.ts"
import { strategies } from "./backtest.ts"

const pct = (n: number) => quantity(n * 100, "%")
const usd = (n: number) => quantity(Math.round(n), "USD")
const groups = ["Apple", "US sectors", "International", "Treasuries", "Gold"]
const colors = ["#007f75", "#7297ed", "#8d73cb", "#f0ac55", "#ea7789", "#55bfb5"]
groups.push("Global equities")
function group(id: SymbolId) {
  return id === "AAPL" ? 0 : id.startsWith("XL") ? 1 : id === "IEF" ? 3 : id === "GLD" ? 4 : id === "ACWI" ? 5 : 2
}

export function allocationRing(ids: SymbolId[], w: number[]) {
  const buckets = groups.map((_, g) => sum(w.filter((_, j) => group(ids[j]) === g)))
  let angle = 0
  const stops = buckets.map((v, i) => {
    const start = angle
    angle += v * 360
    return `${colors[i]} ${start}deg ${angle}deg`
  })
  return `<div class="exposure-ring" style="background:conic-gradient(${stops.join(",")})">
    <div><strong>${w.filter(v => v > 1e-8).length}</strong>holdings</div></div>
    ${groups.map((label, i) => buckets[i] > 1e-8 ? `<div class="lab-line"><span><i style="background:${colors[i]}"></i>${label}</span>
      <span class="number">${pct(buckets[i])}</span></div>` : "").join("")}`
}

export type Model = "minimum" | "cvar" | "equal"

function matrix(ids: SymbolId[], cov: number[][], annual: boolean) {
  const headers = ids.map(id => `<th scope="col">${id}</th>`).join("")
  const cells = cov.map((row, i) => {
    const values = row.map((value, j) => {
      const scale = Math.sqrt(cov[i][i] * cov[j][j])
      const r = scale ? value / scale : 0
      const intensity = Math.min(100, Math.abs(r) * 100)
      const background = `color-mix(in srgb, ${r < 0 ? "#db765f" : "#41bfb9"} ${intensity}%, #222b30)`
      const label = annual ? (year * value * 10_000).toFixed(1) : scale ? r.toFixed(2) : "—"
      return `<td title="${ids[i]} × ${ids[j]}" style="background:${background};color:${intensity > 62 ? "#070d10" : "#fff"}">${label}</td>`
    })
    return `<tr><th scope="row">${ids[i]}</th>${values.join("")}</tr>`
  })
  return `<p>${annual ? "Annualised covariance · percentage points squared" : "Daily Pearson correlation · −1 to +1"}.
    Colour indicates correlation in both views. Teal is positive, orange negative.</p>
    <div class="table-scroll" tabindex="0"><table class="asset-matrix">
    <thead><tr><th>USD</th>${headers}</tr></thead><tbody>${cells.join("")}</tbody></table></div>`
}

export function portfolio(root: HTMLElement, dates: string[], rows: number[][], ids: SymbolId[], m: Mandate,
  selected: Model, onSelect: (key: Model) => void, funds: Funds, referenceApple: number) {
  const sample = rows.slice(-windowSize)
  const { minimum, cvar, equal, covariance } = estimate(sample, m)
  const models = (["minimum", "cvar", "equal"] as const).map(key =>
    ({ key, label: strategies[key], w: { minimum, cvar, equal }[key] }))
  root.innerHTML = `<div class="lab-title"><div><h2>Target allocation</h2>
    <p class="muted">From 100% Apple · Before trading costs and hedging</p></div>
    <div class="segments">${models.map((v, i) => `<button type="button" data-model="${i}">${v.label}</button>`).join("")}</div></div>
    <div class="allocation"></div>
    <details class="matrix-panel"><summary>Return correlations &amp; covariance · 504 sessions</summary>
      <label><input type="checkbox"> Show annualised covariance</label>
      <div class="matrix-content"></div>
    </details>`
  const toggle = root.querySelector<HTMLInputElement>(".matrix-panel input")!
  const renderMatrix = () => {
    root.querySelector(".matrix-content")!.innerHTML = matrix(ids, covariance, toggle.checked)
  }
  toggle.onchange = renderMatrix
  renderMatrix()
  const buttons = root.querySelectorAll<HTMLButtonElement>("[data-model]")
  function show(index: number) {
    onSelect(models[index].key)
    buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(i === index)))
    const { w } = models[index]
    const stats = describe(sample.map(r => dot(r, w)))
    const exposure = appleExposure(ids, w, funds)
    const ranked = ids.map((id, i) => ({ id, i, weight: w[i] }))
      .filter(row => row.id !== "ACWI" || m.includeACWI).sort((a, b) => b.weight - a.weight)
    const table = ranked.map(({ id, i, weight }) => {
      const vol = Math.sqrt(covariance[i][i] * year)
      const divisor = Math.sqrt(covariance[i][i] * covariance[0][0])
      return `<tr><th scope="row">${id}<small class="ticker">${assets[id]}</small></th>
        <td class="weight-cell"><i style="width:${100 * weight / Math.max(ranked[0].weight, .0001)}%;background:${colors[group(id)]}"></i></td>
        <td class="number">${pct(weight)}</td><td class="number">${usd(weight * m.capital)}</td>
        <td class="number">${pct(vol)}</td><td class="number">${divisor ? (covariance[i][0] / divisor).toFixed(2) : "—"}</td></tr>`
    })
    root.querySelector(".allocation")!.innerHTML = `<dl class="metrics" aria-live="polite">
      ${metric("Retain Apple", usd(m.apple * m.capital), pct(m.apple) + " direct weight")}
      ${metric("Reinvest", usd((1 - m.apple) * m.capital), pct(m.cap * (1 - m.apple)) + " maximum per ETF")}
      ${metric("Annualised volatility", pct(stats.volatility), "Historical estimate")}
      ${metric("Expected shortfall · 95%", pct(stats.es95), usd(stats.es95 * m.capital) + " · one day")}
    </dl>
    <div class="lab-grid"><section>
      <div class="lab-title"><h2>Holdings</h2><button class="download">Export CSV ↓</button></div>
      <div class="table-scroll" tabindex="0"><table><thead><tr><th scope="col" colspan="2">Instrument</th>
        <th class="number">Weight</th><th class="number">Target</th><th class="number">Vol / yr</th>
        <th class="number">ρ AAPL</th></tr></thead><tbody>${table.join("")}</tbody></table></div>
    </section>
    <aside><h2>Exposure by asset group</h2>
      ${allocationRing(ids, w)}
      ${exposureCard(ids, w, funds, m.capital, referenceApple)}
      <h2>Historical estimates</h2>
      <div class="lab-line">Annualised mean return <span class="number">${pct(stats.annual)}</span></div>
      <div class="lab-line">One-day VaR · 95% <span class="number">${pct(stats.var95)}</span></div>
      <div class="lab-line">One-day ES · 95% <span class="number">${pct(stats.es95)}</span></div>
      <h2>Apple stress test</h2>
      <label class="muted">AAPL shock · known direct and fund exposure
        <input aria-label="Apple shock" type="range" min="-80" max="30" value="-40" step="5"></label>
      <div class="lab-line"><span class="shock"></span><strong class="impact number"></strong></div>
    </aside></div>
    <p class="lab-note">${date(dates.at(-windowSize - 1)!)} – ${date(dates.at(-1)!)} · 504 daily returns, 252 sessions per year.
      The mean is historical, not a forecast. Volatility and Pearson correlations use sample covariance.
      Both optimisers include Apple risk. The ETF sleeve is long-only and fully invested.
      Min CVaR approximates the lowest average loss in the worst 5% of days.
      Current fund holdings are used for screening and the Apple stress test only.</p>`
    const shock = root.querySelector<HTMLInputElement>("[type=range]")!
    function stress() {
      const impact = exposure.total * Number(shock.value) / 100
      root.querySelector(".shock")!.textContent = `${shock.value}% → ${pct(impact)}`
      root.querySelector(".impact")!.textContent = usd(impact * m.capital)
    }
    shock.oninput = stress
    stress()
    root.querySelector<HTMLButtonElement>(".download")!.onclick = () => {
      const csv = ["as_of,model,ticker,weight_pct,target_usd", ...ranked.map(r =>
        [dates.at(-1), models[index].label, r.id, (100 * r.weight).toFixed(6), (m.capital * r.weight).toFixed(2)].join(","))]
      const a = document.createElement("a")
      a.href = "data:text/csv;charset=utf-8," + encodeURIComponent(csv.join("\r\n"))
      a.download = "allocation.csv"
      a.click()
    }
  }
  buttons.forEach((button, i) => button.onclick = () => show(i))
  show(models.findIndex(model => model.key === selected))
}
