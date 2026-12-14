import type { Mandate, Funds } from "./allocation.ts"
import { appleExposure } from "./screen.ts"
import { windowSize, year } from "./allocation.ts"
import { keys, runBacktest, strategies } from "./backtest.ts"
import type { Strategy } from "./backtest.ts"
import type { Model } from "./portfolio.ts"
import { date, quantity } from "./format.ts"
import { metric } from "./view.ts"

const palette: Record<Strategy, string> = {
  passive: "#506ccc", world: "#975ab4", apple: "#c43a5b", equal: "#455d76",
  cvar: "#007d70", minimum: "#0279a1", put: "#a54479", collar: "#b06015",
}
const pct = (n: number) => quantity(n * 100, "%")
const money = (v: number) => quantity(v, "USD", false, true)
type Result = ReturnType<typeof runBacktest>[number]
let horizon = 10

export function plot(container: HTMLElement, dates: string[], series: Result[], drawdown: boolean, compact = false) {
  const values = series.map(s => drawdown ? s.drawdown : s.nav)
  const floor = Math.min(...values.map(v => Math.min(...v)))
  const max = drawdown ? 0 : Math.max(...values.map(v => Math.max(...v)))
  const min = drawdown ? floor : Math.max(0, floor - .1 * (max - floor || 1))
  const format = drawdown ? pct : money
  const width = compact ? 760 : 1110
  const left = compact ? 88 : 105
  const right = width - 38
  const x = (i: number) => left + i / (dates.length - 1) * (right - left)
  const y = (v: number) => 268 - 248 * (v - min) / (max - min || 1)
  const lines = values.map((arr, j) => {
    const points = arr.map((v, i) => `${x(i).toFixed(2)},${y(v).toFixed(2)}`)
    const fill = compact && !j ? `<polygon points="${left},268 ${points.join(" ")} ${right},268" fill="url(#chart-fill)"/>` : ""
    const stroke = compact ? j ? "#7186d7" : "#008578" : palette[series[j].key]
    return `${fill}<polyline points="${points.join(" ")}" fill="none" stroke="${stroke}" stroke-width="${compact && !j ? 2.4 : 1.8}" vector-effect="non-scaling-stroke"/>`
  })
  const ticks = Array.from({ length: 5 }, (_, i) => i / 4)
  container.innerHTML = `<div class="table-scroll"><svg class="performance" viewBox="0 0 ${width} 310" role="img"
    aria-label="${drawdown ? "Drawdown from peak" : "Portfolio value in USD"}">
    <defs><linearGradient id="chart-fill" x2="0%" y2="100%"><stop stop-color="#04b49c" stop-opacity=".24"/><stop offset="1" stop-color="#04b49c" stop-opacity=".01"/></linearGradient></defs>
    ${ticks.map(t => {
      const v = min + t * (max - min)
      const i = Math.round(t * (dates.length - 1))
      const label = compact ? "$" + quantity(v, "", false, true) : format(v)
      return `<path d="M${left} ${y(v)}H${right}"/><text x="${left - 8}" y="${y(v) + 5}" text-anchor="end">${label}</text>
        <text x="${x(i)}" y="296" text-anchor="${t === 1 ? "end" : "middle"}">${dates[i].slice(0, 7)}</text>`
    }).join("")}
    ${lines.join("")}
    <line y1="20" y2="268" stroke="var(--muted)" stroke-dasharray="4 4"/>
    </svg></div>
    <input type="range" min="0" max="${dates.length - 1}" value="${dates.length - 1}" aria-label="Inspection date">
    <div class="readout"></div>`
  const svg = container.querySelector("svg")!
  const cursor = svg.querySelector("line")!
  const slider = container.querySelector("input")!
  function inspect(i: number) {
    slider.value = String(i)
    slider.setAttribute("aria-valuetext", date(dates[i]))
    cursor.setAttribute("x1", String(x(i)))
    cursor.setAttribute("x2", String(x(i)))
    container.querySelector(".readout")!.innerHTML = `<strong>${date(dates[i])}</strong>${series.map((s, j) =>
      `<span style="color:${compact ? j ? "#536cc4" : "#007367" : palette[s.key]}">${strategies[s.key]} <b class="number">${format(values[j][i])}</b></span>`).join("")}`
  }
  slider.oninput = () => inspect(Number(slider.value))
  svg.onpointermove = event => {
    const box = svg.getBoundingClientRect()
    const pos = ((event.clientX - box.left) * width / box.width - left) / (right - left)
    inspect(Math.round(Math.min(1, Math.max(0, pos)) * (dates.length - 1)))
  }
  inspect(dates.length - 1)
}

function summary(results: Result[], years: number, costs: boolean) {
  const headers = costs ? ["Turnover / yr", "Trading fees", "Net premiums", "Final NAV"] :
    ["CAGR", "Vol / yr", "Max DD", "Sharpe", "Sortino", "Calmar", "VaR 95%", "ES 95%", "TE / yr"]
  return `<table><thead><tr><th>Strategy</th>${headers.map(h => `<th class="number">${h}</th>`).join("")}</tr></thead>
    <tbody>${results.map(r => {
      const cells = costs ? [pct(r.turnover / years), money(r.fees), money(r.premium), money(r.nav.at(-1)!)] :
        [pct(r.cagr), pct(r.volatility), pct(r.worst), quantity(r.sharpe), quantity(r.sortino),
          quantity(r.calmar), pct(r.var95), pct(r.es95), pct(r.tracking)]
      return `<tr><th scope="row"><i style="background:${palette[r.key]}"></i>${strategies[r.key]}</th>
        ${cells.map(c => `<td class="number">${c}</td>`).join("")}</tr>`
    }).join("")}</tbody></table>`
}

export function comparison(root: HTMLElement, dates: string[], rows: number[][], m: Mandate, selected: Model, funds: Funds) {
  const exposure = appleExposure(["AAPL", "ACWI"], [m.apple, 1 - m.apple], funds)
  const available = [1, 3, 5, 10].filter(n => rows.length - n * year >= windowSize + 1)
  if (!available.includes(horizon)) horizon = available.at(-1)!
  root.innerHTML = `<div class="lab-title">
    <div><h2>Historical simulation</h2><p class="muted">Main benchmark · ${pct(m.apple)} Apple + ${pct(1 - m.apple)} ACWI</p>
    <p class="muted">${funds.ACWI ? `iShares · ${date(funds.ACWI.date)} · Apple at target ${pct(exposure.total)} including ${pct(exposure.indirect)} via ACWI` : "ACWI composition unavailable"}</p></div>
    <div class="segments">${available.map(n => `<button data-years="${n}">${n}Y</button>`).join("")}</div></div>
    <div class="run"></div>`
  const run = root.querySelector<HTMLElement>(".run")!
  const buttons = root.querySelectorAll<HTMLButtonElement>("[data-years]")
  const visible = new Set<Strategy>(["passive", selected, "collar", "world"])
  let drawdown = false
  let costs = false
  function refresh() {
    buttons.forEach(b => b.setAttribute("aria-pressed", String(horizon === Number(b.dataset.years))))
    const start = rows.length - horizon * year
    const results = runBacktest(rows, start, rows.length, m)
    const passive = results[0]
    const active = results.find(r => r.key === selected)!
    const name = strategies[selected]
    run.innerHTML = `<dl class="metrics">
      ${metric(name + " · final value", money(active.nav.at(-1)!), "Passive " + money(passive.nav.at(-1)!))}
      ${metric(name + " · CAGR", pct(active.cagr), "Passive " + pct(passive.cagr))}
      ${metric(name + " · max drawdown", pct(active.worst), "Passive " + pct(passive.worst))}
      ${metric(name + " · volatility / yr", pct(active.volatility), "Passive " + pct(passive.volatility))}
    </dl>
    <div class="lab-title"><h2>${date(dates[start])} – ${date(dates.at(-1)!)}</h2>
      <div class="segments"><button data-chart="value">Value · USD</button><button data-chart="loss">Drawdown</button></div></div>
    <div class="legend">${keys.map(k => `<button style="--ink:${palette[k]}" data-series="${k}">${strategies[k]}</button>`).join("")}</div>
    <div class="chart"></div>
    <div class="lab-title"><h2>All strategies</h2>
    <div class="segments"><button data-table="risk">Return &amp; risk</button><button data-table="fees">Turnover &amp; costs</button></div></div>
    <div class="table-scroll report" tabindex="0"></div>
    <p class="lab-note">Simulated net returns · ETF ACWI proxies MSCI ACWI. The passive benchmark targets the same direct Apple weight.
    Indirect exposure via funds is excluded from that target. Put and collar values are theoretical. No historical option quotes.</p>
    <details><summary>Method, units &amp; limitations</summary>
      <p>All strategies start in Apple. Every 63 sessions, targets are reset using 504 previous returns with a one-session lag.
        Weights drift in between. Direct Apple exposure is a target percentage, not a fixed share count. The current ETF universe is held constant throughout history. News filters are excluded.</p>
      <p>One year = 252 sessions. CAGR is geometric. Sharpe and Sortino use arithmetic returns, a zero cash rate and zero downside target.
        Calmar = CAGR / absolute maximum drawdown. VaR and expected shortfall are daily losses at 95%. Tracking error (TE) is annualised against the passive mix.</p>
      <p>Turnover is half the sum of absolute weight changes, including initial diversification. Costs apply per side to this traded allocation before premiums.
        Premiums are funded from capital. Totals in USD exclude tax, option spreads and market impact.</p>
      <p>Both hedges use the CVaR portfolio. Every quarter, a 90% put alone or with a short 120% call covers Apple up to the net budget (annual rate / 4).
        Black–Scholes uses adjusted AAPL as a proxy, zero rates and dividends, and trailing 63-session volatility fixed until expiry.
        European exercise, daily valuation. Actual option costs and payouts can differ.</p>
    </details>`
    function chart() {
      run.querySelectorAll<HTMLButtonElement>("[data-series]").forEach(b => {
        const on = visible.has(b.dataset.series as Strategy)
        b.setAttribute("aria-pressed", String(on))
        b.disabled = on && visible.size === 1
      })
      run.querySelectorAll<HTMLButtonElement>("[data-chart]").forEach(b =>
        b.setAttribute("aria-pressed", String(drawdown === (b.dataset.chart === "loss"))))
      plot(run.querySelector(".chart")!, dates.slice(start), results.filter(r => visible.has(r.key)), drawdown)
    }
    function table() {
      run.querySelectorAll<HTMLButtonElement>("[data-table]").forEach(b =>
        b.setAttribute("aria-pressed", String(costs === (b.dataset.table === "fees"))))
      run.querySelector(".report")!.innerHTML = summary(results, horizon, costs)
    }
    run.querySelectorAll<HTMLButtonElement>("[data-series]").forEach(b => b.onclick = () => {
      const key = b.dataset.series as Strategy
      if (visible.has(key)) visible.delete(key)
      else visible.add(key)
      chart()
    })
    run.querySelectorAll<HTMLButtonElement>("[data-chart]").forEach(b => b.onclick = () => {
      drawdown = b.dataset.chart === "loss"
      chart()
    })
    run.querySelectorAll<HTMLButtonElement>("[data-table]").forEach(b => b.onclick = () => {
      costs = b.dataset.table === "fees"
      table()
    })
    chart()
    table()
  }
  buttons.forEach(b => b.onclick = () => {
    horizon = Number(b.dataset.years)
    refresh()
  })
  refresh()
}
