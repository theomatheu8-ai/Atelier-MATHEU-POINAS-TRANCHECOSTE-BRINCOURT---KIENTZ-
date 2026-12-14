import type { WorkshopSnapshot, ExclusionsData } from "./types.ts"
import { escape } from "./format.ts"

export function renderExclusions(container: HTMLElement, snapshot: WorkshopSnapshot) {
  const exclusions = snapshot.exclusions ?? {
    eligible_tickers: [],
    excluded_tickers: [],
    alerts: [],
    weights_before: {},
    weights_after: {},
    parameters: {
      selected_risks: ["supply_chain_gvc", "regulatory_antitrust"],
      custom_keywords: [],
      min_severity: 0.5,
      max_weight: 0.10,
      keep_aapl_weight: null
    }
  }

  const params = exclusions.parameters ?? {
    selected_risks: ["supply_chain_gvc", "regulatory_antitrust"],
    custom_keywords: [],
    min_severity: 0.5,
    max_weight: 0.10,
    keep_aapl_weight: null
  }

  const allTickers = Object.keys(exclusions.weights_before).length ? Object.keys(exclusions.weights_before) : ["AAPL", "MSFT", "NVDA", "OR.PA", "MC.PA", "SIKA.SW", "ITX.MC", "7203.T", "SONY", "NESN.SW"]

  container.innerHTML = `
    <div class="heading">
      <div>
        <h1>Dynamic Exclusions & News Risk Coverage</h1>
        <p>Hedge concentrated AAPL position through global universe filtering, manual weight pinning, and proportional reallocation.</p>
      </div>
    </div>
    <div id="error-banner" role="alert" style="display: none; background: #fee2e2; color: #991b1b; padding: 0.75rem 1rem; border-radius: 4px; margin-bottom: 1rem; font-weight: 500;"></div>
    <form id="exclusion-config-form">
      <div class="issuer-grid">
        <section class="panel">
          <h2>Risk & Keyword Filters</h2>
          <div style="display: flex; flex-direction: column; gap: 0.75rem; margin-bottom: 1rem;">
            <label><input type="checkbox" name="risk" value="supply_chain_gvc" ${params.selected_risks.includes("supply_chain_gvc") ? "checked" : ""}> Supply Chain / GVC</label>
            <label><input type="checkbox" name="risk" value="regulatory_antitrust" ${params.selected_risks.includes("regulatory_antitrust") ? "checked" : ""}> Regulatory / Antitrust</label>
            <label><input type="checkbox" name="risk" value="earnings_credit" ${params.selected_risks.includes("earnings_credit") ? "checked" : ""}> Earnings / Credit</label>
            <label><input type="checkbox" name="risk" value="climate_esg" ${params.selected_risks.includes("climate_esg") ? "checked" : ""}> Climate / ESG</label>
          </div>
          <label style="display: block; margin-bottom: 0.75rem;">
            Custom Keywords (comma separated):
            <input id="custom-keywords" type="text" value="${escape((params.custom_keywords ?? []).join(", "))}" placeholder="e.g. antitrust, shortage, tariff" style="width: 100%; margin-top: 0.25rem; padding: 0.4rem;" autocomplete="off">
          </label>
          <label style="display: block; margin-bottom: 0.75rem;">
            Minimum Severity Threshold: <span id="sev-val">${params.min_severity}</span>
            <input id="min-severity" type="range" min="0.0" max="1.0" step="0.05" value="${params.min_severity}" style="width: 100%; margin-top: 0.25rem;">
          </label>
          <label style="display: block; margin-bottom: 0.75rem;">
            Max Weight Cap per Asset (%):
            <input id="max-weight-input" type="number" min="1" max="100" step="1" value="${Math.round(params.max_weight * 100)}" style="width: 100%; margin-top: 0.25rem; padding: 0.4rem;">
          </label>
          <label style="display: block; margin-bottom: 1rem;">
            Forcer un % cible sur AAPL (optionnel):
            <input id="keep-aapl-input" type="number" min="0" max="100" step="0.1" value="${params.keep_aapl_weight !== null && params.keep_aapl_weight !== undefined ? (params.keep_aapl_weight * 100).toFixed(1) : ""}" placeholder="ex: 25" style="width: 100%; margin-top: 0.25rem; padding: 0.4rem;">
          </label>
          <button type="submit" class="button" id="submit-btn" style="width: 100%;">Recalculer la couverture</button>
        </section>

        <section class="panel">
          <h2>Initial Portfolio Weights (%)</h2>
          <p class="muted">Customize starting weights before dynamic coverage.</p>
          <div class="table-scroll" style="max-height: 250px; overflow-y: auto; margin-bottom: 1rem;">
            <table>
              <thead><tr><th>Ticker</th><th class="number">Initial Weight (%)</th></tr></thead>
              <tbody id="initial-weights-tbody">
                ${allTickers.map(t => `
                  <tr>
                    <td><strong>${escape(t)}</strong></td>
                    <td class="number">
                      <input type="number" class="init-weight-input" data-ticker="${escape(t)}" min="0" max="100" step="0.1" value="${((exclusions.weights_before[t] ?? (t === 'AAPL' ? 0.65 : 0.35 / (allTickers.length - 1))) * 100).toFixed(1)}" style="width: 80px; text-align: right;">
                    </td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
          <button type="button" id="normalize-btn" class="button" style="background: var(--surface-muted); color: var(--text); border: 1px solid var(--border);">Normaliser à 100 %</button>
        </section>
      </div>
    </form>

    <div class="issuer-grid" style="margin-top: 1.5rem;">
      <section class="panel">
        <h2>Excluded Issuers & Motifs</h2>
        <table>
          <thead><tr><th>Ticker</th><th>Motif / Source</th><th class="number">Severity</th></tr></thead>
          <tbody>
            ${exclusions.excluded_tickers.length ? exclusions.excluded_tickers.map(ex => `
              <tr>
                <td><strong>${escape(ex.ticker)}</strong></td>
                <td>${escape(ex.motif)}</td>
                <td class="number">${(ex.severity * 100).toFixed(0)}%</td>
              </tr>
            `).join("") : '<tr><td colspan="3" class="empty">No exclusions under current filters.</td></tr>'}
          </tbody>
        </table>
      </section>
      <section class="panel">
        <h2>Eligible Global Universe & Reallocation</h2>
        <p>Eligible tickers: <strong>${exclusions.eligible_tickers.join(", ")}</strong></p>
        <h3 style="margin-top: 1rem;">Portfolio Weights (Before vs After)</h3>
        <table>
          <thead><tr><th>Ticker</th><th class="number">Before (%)</th><th class="number">After (%)</th></tr></thead>
          <tbody>
            ${allTickers.map(t => `
              <tr>
                <td><strong>${escape(t)}</strong></td>
                <td class="number">${((exclusions.weights_before[t] ?? 0) * 100).toFixed(1)}%</td>
                <td class="number">${((exclusions.weights_after[t] ?? 0) * 100).toFixed(1)}%</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </section>
    </div>

    <section class="panel" style="margin-top: 1.5rem;">
      <h2>Sourced News Alerts</h2>
      <table>
        <thead><tr><th>Date</th><th>Ticker</th><th>Category</th><th>Source & Title</th><th class="number">Severity</th></tr></thead>
        <tbody>
          ${exclusions.alerts.map(a => `
            <tr>
              <td>${escape(a.publishedAt)}</td>
              <td><strong>${escape(a.ticker)}</strong></td>
              <td>${escape(a.category)}</td>
              <td><em>${escape(a.source)}</em>: ${escape(a.title)}</td>
              <td class="number">${(a.severity * 100).toFixed(0)}%</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </section>
  `

  const form = container.querySelector<HTMLFormElement>("#exclusion-config-form")!
  const sevRange = container.querySelector<HTMLInputElement>("#min-severity")!
  const sevVal = container.querySelector<HTMLElement>("#sev-val")!
  const submitBtn = container.querySelector<HTMLButtonElement>("#submit-btn")!
  const errorBanner = container.querySelector<HTMLElement>("#error-banner")!

  sevRange.addEventListener("input", () => {
    sevVal.textContent = sevRange.value
  })

  container.querySelector("#normalize-btn")?.addEventListener("click", () => {
    const inputs = Array.from(container.querySelectorAll<HTMLInputElement>(".init-weight-input"))
    const sum = inputs.reduce((acc, inp) => acc + Math.max(0, parseFloat(inp.value) || 0), 0)
    if (sum > 0) {
      inputs.forEach(inp => {
        const val = Math.max(0, parseFloat(inp.value) || 0)
        inp.value = ((val / sum) * 100).toFixed(1)
      })
    }
  })

  async function executeEvaluation() {
    errorBanner.style.display = "none"
    submitText(submitBtn, true)

    const checkedRisks = Array.from(form.querySelectorAll<HTMLInputElement>("input[name='risk']:checked"))
      .map(i => i.value)
    const keywords = (container.querySelector<HTMLInputElement>("#custom-keywords")?.value ?? "").split(",")
    const minSeverity = parseFloat(container.querySelector<HTMLInputElement>("#min-severity")?.value ?? "0.5")
    const maxWeight = parseFloat(container.querySelector<HTMLInputElement>("#max-weight-input")?.value ?? "10") / 100.0
    
    const keepAaplStr = container.querySelector<HTMLInputElement>("#keep-aapl-input")?.value ?? ""
    const keepAaplWeight = keepAaplStr.trim() !== "" ? parseFloat(keepAaplStr) / 100.0 : null

    const initWeights: Record<string, number> = {}
    container.querySelectorAll<HTMLInputElement>(".init-weight-input").forEach(inp => {
      const ticker = inp.dataset.ticker!
      initWeights[ticker] = Math.max(0, parseFloat(inp.value) || 0) / 100.0
    })

    const params = new URLSearchParams()
    params.set("risks", checkedRisks.join(","))
    params.set("keywords", keywords.join(","))
    params.set("min_severity", String(minSeverity))
    params.set("max_weight", String(maxWeight))
    params.set("initial_weights", JSON.stringify(initWeights))
    if (keepAaplWeight !== null && !isNaN(keepAaplWeight)) {
      params.set("keep_aapl_weight", String(keepAaplWeight))
    }

    try {
      const res = await fetch(new URL(`api/exclusions?${params.toString()}`, document.baseURI))
      if (!res.ok) throw new Error(`HTTP error ${res.status}`)
      const data = await res.json() as ExclusionsData
      snapshot.exclusions = data
      renderExclusions(container, snapshot)
    } catch (err) {
      errorBanner.textContent = "Impossible de joindre l'API Python (serveur arrêté ou injoignable). Vérifiez que `npm run dev` ou le serveur backend tourne."
      errorBanner.style.display = "block"
      submitText(submitBtn, false)
    }
  }

  function submitText(btn: HTMLButtonElement, loading: boolean) {
    btn.disabled = loading
    btn.textContent = loading ? "Calcul en cours…" : "Recalculer la couverture"
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault()
    void executeEvaluation()
  })

  form.querySelectorAll("input[name='risk'], #min-severity").forEach(el => {
    el.addEventListener("change", () => {
      void executeEvaluation()
    })
  })
}
