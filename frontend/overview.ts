import { dailyReturns, estimate, universe, windowSize, year } from "./allocation.ts"
import type { Mandate, History } from "./allocation.ts"
import { strategies, runBacktest } from "./backtest.ts"
import { plot } from "./comparison.ts"
import { date, escape, quantity } from "./format.ts"
import { allocationRing } from "./portfolio.ts"
import type { Model } from "./portfolio.ts"
import { exposureCard } from "./exposure.ts"
import { screen } from "./screen.ts"
import type { ExclusionsData } from "./types.ts"
import { icon } from "./icons.ts"

export function overview(root: HTMLElement, data: History, m: Mandate, selected: Model, news: ExclusionsData | undefined, enabled: boolean) {
  const { dates, funds = {} } = data
  const rows = dailyReturns(data, universe(m))
  const { ids, effective, blocked, feasible } = screen(m, funds, enabled ? news : undefined)
  const weights = feasible ? estimate(dailyReturns(data, ids).slice(-windowSize), effective)[selected] : null
  const flagged = news?.excluded_tickers ?? []
  const horizons = [1, 3, 5, 10].filter(n => rows.length - n * year > windowSize)
  root.classList.add("overview")
  root.innerHTML = `<div class="heading"><div><h1>Portfolio overview</h1>
    <p>Apple diversification · ${strategies[selected]} · USD</p></div>
    <a class="button lab-primary" href="#portfolio">${icon("SlidersHorizontal")} Edit portfolio</a></div>
    <div class="overview-stats" aria-live="polite"></div>
    <div class="overview-grid">
      <section class="surface curve"><div class="lab-title"><h2>Performance</h2>
        <div class="segments">${horizons.map(n => `<button data-period="${n}">${n}Y</button>`).join("")}</div></div>
        <div class="plot-meta"><span>${strategies[selected]}</span><span>Passive mix</span></div>
        <div class="chart"></div>
        <div class="curve-foot"><small></small><a href="#backtest">Full backtest ${icon("ArrowRight")}</a></div>
      </section>
      <section class="surface allocation-summary">
        <div class="lab-title"><h2>Target allocation</h2><a href="#portfolio" aria-label="View target holdings">${icon("ArrowUpRight")}</a></div>
        ${weights ? allocationRing(ids, weights) : '<a href="#portfolio">Review the cap and exclusions</a>'}
      </section>
      ${weights ? exposureCard(ids, weights, funds, m.capital, m.apple) : ""}
      <section class="surface news-summary"><div class="lab-title"><h2>News exclusions</h2><a href="#exclusions" aria-label="Review exclusions">${icon("ArrowUpRight")}</a></div>
        <p>${news?.feed === "rss" ? "Google News RSS" : "Sample headlines"} · ${enabled ? "Applied to current targets" : "Filter off"}</p>
        <div class="alert-list">${flagged.slice(0, 3).map(item =>
          `<div><b>${escape(item.ticker)}</b><span>${escape(item.motif)}</span></div>`).join("") || "No issuers flagged."}</div>
        <a href="#exclusions">${enabled ? blocked.length + " instruments removed · " : ""}Review rules ${icon("ArrowRight")}</a>
      </section>
    </div><p class="lab-note">Yahoo Finance adjusted closes · ${date(dates.at(-1)!)}. Performance simulates the original mandate without today’s news filters. Targets use the latest settings.</p>`
  const btns = root.querySelectorAll<HTMLButtonElement>("[data-period]")
  function show(n: number) {
    btns.forEach(b => b.setAttribute("aria-pressed", String(n === Number(b.dataset.period))))
    const start = rows.length - n * year
    const results = runBacktest(rows, start, rows.length, m)
    const active = results.find(r => r.key === selected)!
    const passive = results[0]
    const ending = active.nav.at(-1)!
    const growth = (ending / m.capital - 1) * 100
    const delta = (ending - passive.nav.at(-1)!) / m.capital * 100
    const stats = [
      [icon("Wallet"), "Simulated value", "$" + quantity(Math.round(ending)), "$" + quantity(m.capital, "", false, true) + " initial"],
      [icon("TrendingUp"), "Total return", quantity(growth, "%", true), quantity(delta, "pp", true) + " vs passive"],
      [icon("Activity"), "Volatility", quantity(active.volatility * 100, "%"), "Annualised"],
      [icon("TrendingDown"), "Max drawdown", quantity(active.worst * 100, "%"), "Peak to trough"],
    ]
    root.querySelector(".overview-stats")!.innerHTML = stats.map(([glyph, label, value, note]) =>
      `<div class="surface"><span>${glyph}${label}</span><strong>${value}</strong><small>${note}</small></div>`).join("")
    plot(root.querySelector(".chart")!, dates.slice(start), [active, passive], false, true)
    root.querySelector(".curve-foot small")!.textContent = date(dates[start]) + " – " + date(dates.at(-1)!)
  }
  btns.forEach(b => b.onclick = () => show(Number(b.dataset.period)))
  show(1)
}
