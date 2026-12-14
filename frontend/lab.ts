import { defaults, validate, universe, dailyReturns } from "./allocation.ts"
import type { History, Mandate } from "./allocation.ts"
import { date, quantity } from "./format.ts"
import { screen } from "./screen.ts"
import { overview } from "./overview.ts"
import type { ExclusionsData } from "./types.ts"
import { portfolio } from "./portfolio.ts"
import { comparison } from "./comparison.ts"
import "./lab.css"

let mandate = defaults
let history: History | undefined
let selectedModel: "minimum" | "cvar" | "equal" = "minimum"
type Page = "portfolio" | "backtest" | "overview"
let useScreen = false

export function applyNews() {
  useScreen = true
  location.hash = "portfolio"
}

function controls(m: Mandate) {
  return `<form class="lab-controls filters">
    <label>Initial capital · USD<input name="capital" type="number" min="1" max="10000000000" required value="${m.capital}"></label>
    <label>Direct AAPL · %<input name="apple" type="number" min="0" max="100" step="0.1" required value="${+(m.apple * 100).toFixed(1)}"></label>
    <label>ETF cap · % of sleeve<input name="cap" type="number" min="10" max="100" step="1" required value="${Math.round(m.cap * 100)}"></label>
    <label>Asset universe<select name="universe">
      <option value="multi">Equities, bonds &amp; gold</option>
      <option value="stocks" ${m.defensive ? "" : "selected"}>Equities only</option>
    </select></label>
    <label>Cost · bps per side<input name="bps" type="number" min="0" max="100" step="0.1" required value="${m.costBps}"></label>
    <label>Hedge budget · % / yr<input name="budget" type="number" min="0" max="10" step=".1" required value="${+(m.budget * 100).toFixed(1)}"></label>
    <label class="inline-check"><input name="acwi" type="checkbox" ${m.includeACWI ? "checked" : ""}>Allow ACWI in sleeve</label>
    <button class="lab-primary">Apply</button><button type="button" class="reset">Reset</button>
  </form>`
}

function mount(root: HTMLElement, data: History, view: Page, news?: ExclusionsData) {
  const funds = data.funds ?? {}
  if (view === "overview") {
    overview(root, data, mandate, selectedModel, news, useScreen)
    return
  }
  const backtest = view === "backtest"
  root.innerHTML = `<div class="heading"><div>
    <h1>${backtest ? "Backtest &amp; Benchmarks" : "Portfolio"}</h1>
    <p>Apple case study · Yahoo Finance adjusted closes in USD · ${date(data.dates.at(-1)!)} · Simulation</p></div>
    <a class="button" href="${backtest ? "#portfolio" : "#backtest"}">${backtest ? "View allocation" : "Compare strategies"} →</a>
    </div>${controls(mandate)}
    ${backtest ? '<p class="policy">Historical test · Current news and fund holdings do not affect past allocations.</p>' :
      `<div class="policy"><label><input id="use-screen" type="checkbox" ${useScreen ? "checked" : ""}> Apply news exclusions</label>
      <span class="screen-report" role="status"></span><a href="#exclusions">Review filters →</a></div>`}
    <div class="lab-results"></div>`
  const form = root.querySelector("form")!
  const output = root.querySelector<HTMLElement>(".lab-results")!
  function calculate() {
    if (backtest) {
      comparison(output, data.dates, dailyReturns(data, universe(mandate)), mandate, selectedModel, funds)
      return
    }
    const { ids, effective, blocked, feasible, count } = screen(mandate, funds, useScreen ? news : undefined)
    const summary = blocked.map(b => b.id + " (" + b.reasons.join(", ") + ")").join(" · ")
    const banned = news?.excluded_tickers.map(item => item.ticker).join(", ") || "none"
    const source = news?.feed === "rss" ? "RSS" : "Sample news"
    root.querySelector(".screen-report")!.textContent = [
      source + " · flagged issuers " + banned,
      useScreen ? summary ? "Removed " + summary : "No instrument removed" : "Filter off",
      effective.apple !== mandate.apple ? "Effective AAPL target " + quantity(effective.apple * 100, "%") : "",
    ].filter(Boolean).join(" · ")
    if (!feasible) {
      output.innerHTML = `<p class="empty" role="alert">Only ${count} ETFs remain. Set the sleeve cap to at least ${Math.ceil(100 / count)}% or change the filters.</p>`
      return
    }
    portfolio(output, data.dates, dailyReturns(data, ids), ids, effective, selectedModel,
      key => { selectedModel = key }, funds, mandate.apple)
  }
  const toggle = root.querySelector<HTMLInputElement>("#use-screen")
  if (toggle) toggle.onchange = () => { useScreen = toggle.checked; calculate() }
  form.addEventListener("submit", event => {
    event.preventDefault()
    const inputs = new FormData(form)
    mandate = {
      capital: Number(inputs.get("capital")), apple: Number(inputs.get("apple")) / 100,
      cap: Number(inputs.get("cap")) / 100, costBps: Number(inputs.get("bps")),
      budget: Number(inputs.get("budget")) / 100, defensive: inputs.get("universe") === "multi",
      includeACWI: inputs.has("acwi"),
    }
    calculate()
  })
  form.querySelector(".reset")!.addEventListener("click", () => {
    mandate = defaults
    selectedModel = "minimum"
    useScreen = false
    mount(root, data, view, news)
  })
  calculate()
}

export async function renderLab(content: HTMLElement, view: Page, news?: ExclusionsData) {
  const root = document.createElement("div")
  root.className = "lab"
  content.replaceChildren(root)
  root.innerHTML = '<p role="status">Loading USD history…</p>'
  if (!history) {
    try {
      const response = await fetch(new URL("api/history.json", document.baseURI))
      if (!response.ok) throw new Error()
      const data: History = await response.json()
      validate(data)
      history = data
    } catch {
      if (view === "overview" && root.isConnected && !location.hash) {
        location.replace("#investment")
        return
      }
      root.innerHTML = `<h1>Apple case study</h1>
        <p class="empty">The historical file stays private. Run <code>npm run history</code> locally, then retry.
        On a static site, open the generated <code>data/local/apple-history.json</code> below. It stays in this browser.</p>
        <button type="button">Retry</button> <label>Open local history <input type="file" accept=".json"></label><p role="alert"></p>`
      root.querySelector("button")!.onclick = () => void renderLab(content, view, news)
      const input = root.querySelector("input")!
      input.onchange = async () => {
        if (!input.files?.length) return
        try {
          const data: History = JSON.parse(await input.files[0].text())
          validate(data)
          history = data
          if (root.isConnected) mount(root, data, view, news)
        } catch {
          root.querySelector("[role=alert]")!.textContent = "Invalid file. Select an unmodified apple-history.json."
        }
      }
      return
    }
  }
  if (root.isConnected) mount(root, history, view, news)
}
