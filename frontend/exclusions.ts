import type { WorkshopSnapshot, ExclusionsData } from "./types.ts"
import { escape } from "./format.ts"
import "./exclusions.css"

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

  // Region mapping for tickers
  const tickerRegions: Record<string, string> = {
    "AAPL": "US", "MSFT": "US", "NVDA": "US",
    "OR.PA": "EU", "MC.PA": "EU", "SIKA.SW": "EU", "ITX.MC": "EU", "NESN.SW": "EU",
    "7203.T": "ASIE", "SONY": "ASIE"
  }

  // Calculate KPI values
  const aaplBefore = (exclusions.weights_before["AAPL"] ?? 0.65) * 100
  const aaplAfter = (exclusions.weights_after["AAPL"] ?? 0.0) * 100
  const aaplDelta = aaplAfter - aaplBefore
  
  const totalTickers = allTickers.length
  const eligibleCount = exclusions.eligible_tickers.length
  const excludedCount = exclusions.excluded_tickers.length

  const maxWeightParam = (params.max_weight ?? 0.10) * 100
  const keepAaplVal = params.keep_aapl_weight !== null && params.keep_aapl_weight !== undefined ? params.keep_aapl_weight * 100 : null
  const complianceStatus = keepAaplVal !== null ? `Pulpic AAPL @ ${keepAaplVal.toFixed(1)}%` : (aaplAfter <= maxWeightParam + 0.1 ? "Conforme (Cap OK)" : "Ajusté par Cap")

  const sumAfter = Object.values(exclusions.weights_after).reduce((acc, w) => acc + w, 0) * 100

  // Helper for severity badge style
  const getSeverityBadgeClass = (sev: number) => {
    if (sev >= 0.75) return "excl-sev-red"
    if (sev >= 0.45) return "excl-sev-amber"
    return "excl-sev-green"
  }

  const availableRisks = [
    { id: "supply_chain_gvc", label: "Supply Chain / GVC" },
    { id: "regulatory_antitrust", label: "Regulatory / Antitrust" },
    { id: "earnings_credit", label: "Earnings / Credit" },
    { id: "climate_esg", label: "Climate / ESG" }
  ]

  container.innerHTML = `
    <div class="excl-wrapper">
      <div class="excl-heading">
        <h1>Dynamic Exclusions & News Risk Coverage</h1>
        <p>Hedge concentrated AAPL position through global universe filtering, manual weight pinning, and proportional reallocation.</p>
      </div>

      <div id="error-banner" class="excl-error-banner" role="alert"></div>

      <!-- KPI Banner -->
      <div class="excl-kpi-grid">
        <div class="excl-kpi-card ${aaplDelta < 0 ? 'excl-kpi-green' : 'excl-kpi-amber'}">
          <div class="excl-kpi-label">Exposition AAPL Avant → Après</div>
          <div class="excl-kpi-value">
            ${aaplBefore.toFixed(1)}% → ${aaplAfter.toFixed(1)}%
            <span class="excl-kpi-sub ${aaplDelta <= 0 ? 'excl-up' : 'excl-down'}">
              (${aaplDelta > 0 ? '+' : ''}${aaplDelta.toFixed(1)} pts)
            </span>
          </div>
        </div>

        <div class="excl-kpi-card excl-kpi-green">
          <div class="excl-kpi-label">Actifs Éligibles vs Exclus</div>
          <div class="excl-kpi-value">
            ${eligibleCount} <span style="font-size: 1rem; color: var(--excl-muted);">/ ${totalTickers}</span>
            <span class="excl-kpi-sub excl-muted">${excludedCount} exclus</span>
          </div>
        </div>

        <div class="excl-kpi-card">
          <div class="excl-kpi-label">Plafond Max & Conformité</div>
          <div class="excl-kpi-value" style="font-size: 1.25rem;">
            ${maxWeightParam.toFixed(0)}% max
            <span class="excl-kpi-sub" style="font-size: 0.75rem; color: var(--excl-accent); background: var(--excl-accent-subtle); padding: 0.15rem 0.5rem; border-radius: 4px;">${complianceStatus}</span>
          </div>
        </div>

        <div class="excl-kpi-card excl-kpi-green">
          <div class="excl-kpi-label">Somme Portefeuille (Couverture)</div>
          <div class="excl-kpi-value">
            ${sumAfter.toFixed(1)}%
            <span class="excl-kpi-sub excl-up">100.0% Cible</span>
          </div>
        </div>
      </div>

      <form id="exclusion-config-form">
        <div class="excl-layout">
          <!-- Control Panel (Left Column) -->
          <section class="excl-panel">
            <h2>Risk & Keyword Filters</h2>
            <div class="excl-risk-pills">
              ${availableRisks.map(r => {
                const isActive = params.selected_risks.includes(r.id)
                return `
                  <label class="excl-risk-pill ${isActive ? 'excl-active' : ''}">
                    <input type="checkbox" name="risk" value="${r.id}" ${isActive ? 'checked' : ''}>
                    <span>${r.label}</span>
                  </label>
                `
              }).join("")}
            </div>

            <div class="excl-form-group">
              <label for="custom-keywords">Custom Keywords (comma separated):</label>
              <input id="custom-keywords" class="excl-input" type="text" value="${escape((params.custom_keywords ?? []).join(", "))}" placeholder="e.g. antitrust, shortage, tariff" autocomplete="off">
            </div>

            <div class="excl-form-group">
              <label for="min-severity-input">Minimum Severity Threshold (0.00 - 1.00):</label>
              <div class="excl-severity-row">
                <input id="min-severity-slider" type="range" min="0" max="1" step="0.05" value="${params.min_severity}" class="excl-severity-slider">
                <input id="min-severity-input" class="excl-input excl-severity-number" type="number" min="0" max="1" step="0.05" value="${params.min_severity}">
                <span id="sev-badge-preview" class="excl-sev-badge ${getSeverityBadgeClass(params.min_severity)}">${Number(params.min_severity).toFixed(2)}</span>
              </div>
            </div>

            <div class="excl-form-group">
              <label for="max-weight-input">Max Weight Cap per Asset (%):</label>
              <input id="max-weight-input" class="excl-input" type="number" min="1" max="100" step="1" value="${Math.round(params.max_weight * 100)}">
            </div>

            <div class="excl-form-group">
              <label for="keep-aapl-input">Forcer un % cible sur AAPL (optionnel):</label>
              <input id="keep-aapl-input" class="excl-input" type="number" min="0" max="100" step="0.1" value="${params.keep_aapl_weight !== null && params.keep_aapl_weight !== undefined ? (params.keep_aapl_weight * 100).toFixed(1) : ""}" placeholder="ex: 25">
            </div>

            <button type="submit" class="excl-btn-primary" id="submit-btn">
              <span>Recalculer la couverture</span>
            </button>
          </section>

          <!-- Initial Weights & Table (Right Column - Part 1) -->
          <section class="excl-panel">
            <h2>
              Initial Portfolio Weights (%)
              <span id="initial-sum-counter" class="excl-sum-counter">Total saisi : 100.0 %</span>
            </h2>
            <p class="excl-muted">Customize starting weights before dynamic coverage.</p>
            
            <div class="excl-table-scroll">
              <table class="excl-table">
                <thead>
                  <tr>
                    <th>Ticker & Région</th>
                    <th class="excl-number">Initial Weight (%)</th>
                  </tr>
                </thead>
                <tbody id="initial-weights-tbody">
                  ${allTickers.map(t => {
                    const reg = tickerRegions[t] || "US"
                    const regClass = reg === "US" ? "excl-region-us" : (reg === "EU" ? "excl-region-eu" : "excl-region-asia")
                    const wVal = ((exclusions.weights_before[t] ?? (t === 'AAPL' ? 0.65 : 0.35 / (allTickers.length - 1))) * 100).toFixed(1)
                    return `
                      <tr>
                        <td>
                          <strong>${escape(t)}</strong>
                          <span class="excl-region-badge ${regClass}">${reg}</span>
                        </td>
                        <td class="excl-number">
                          <input type="number" class="excl-input init-weight-input" data-ticker="${escape(t)}" min="0" max="100" step="0.1" value="${wVal}" style="width: 85px; text-align: right; padding: 0.3rem 0.5rem; display: inline-block;">
                        </td>
                      </tr>
                    `
                  }).join("")}
                </tbody>
              </table>
            </div>

            <div class="excl-normalize-row">
              <button type="button" id="normalize-btn" class="excl-btn-secondary">Normaliser à 100 %</button>
              <span style="font-size: 0.8rem; color: var(--excl-muted);">Ajuste proportionnellement à 100%</span>
            </div>
          </section>
        </div>
      </form>

      <!-- Visualisation Avant / Après & Table unifiée -->
      <div class="excl-layout" style="margin-top: 1.5rem;">
        <!-- Excluded Issuers & Motifs -->
        <section class="excl-panel">
          <h2>Excluded Issuers & Motifs</h2>
          <div class="excl-table-scroll" style="max-height: 240px; margin-bottom: 0;">
            <table class="excl-table">
              <thead>
                <tr>
                  <th>Ticker</th>
                  <th>Motif / Source</th>
                  <th class="excl-number">Severity</th>
                </tr>
              </thead>
              <tbody>
                ${exclusions.excluded_tickers.length ? exclusions.excluded_tickers.map(ex => `
                  <tr>
                    <td><strong>${escape(ex.ticker)}</strong></td>
                    <td style="font-size: 0.825rem; color: var(--excl-muted);">${escape(ex.motif)}</td>
                    <td class="excl-number">
                      <span class="excl-sev-badge ${getSeverityBadgeClass(ex.severity)}">${(ex.severity * 100).toFixed(0)}%</span>
                    </td>
                  </tr>
                `).join("") : '<tr><td colspan="3" style="text-align: center; padding: 2rem; color: var(--excl-muted);">No exclusions under current filters.</td></tr>'}
              </tbody>
            </table>
          </div>
        </section>

        <!-- Eligible Global Universe & Reallocation with Bar Chart -->
        <section class="excl-panel">
          <h2>Eligible Global Universe & Reallocation</h2>
          <div class="excl-universe-summary">
            ${allTickers.map(t => {
              const isEligible = exclusions.eligible_tickers.includes(t)
              return `<span class="excl-ticker-pill ${isEligible ? 'eligible' : 'excluded'}">${escape(t)}</span>`
            }).join("")}
          </div>

          <h3 style="font-size: 0.95rem; font-weight: 600; margin-bottom: 0.75rem; color: var(--excl-text);">Comparison Bar Chart (Before vs After)</h3>
          
          <div class="excl-chart-container">
            ${allTickers.map(t => {
              const bVal = (exclusions.weights_before[t] ?? 0) * 100
              const aVal = (exclusions.weights_after[t] ?? 0) * 100
              const maxScale = Math.max(70, ...allTickers.map(x => Math.max((exclusions.weights_before[x]||0)*100, (exclusions.weights_after[x]||0)*100)))
              const bPct = Math.min(100, (bVal / maxScale) * 100)
              const aPct = Math.min(100, (aVal / maxScale) * 100)
              return `
                <div class="excl-chart-row">
                  <div><strong>${escape(t)}</strong></div>
                  <div class="excl-chart-bars">
                    <div class="excl-bar-track" title="Before: ${bVal.toFixed(1)}%">
                      <div class="excl-bar-fill-before" style="width: ${bPct}%;"></div>
                    </div>
                    <div class="excl-bar-track" title="After: ${aVal.toFixed(1)}%">
                      <div class="excl-bar-fill-after" style="width: ${aPct}%;"></div>
                    </div>
                  </div>
                  <div class="excl-number" style="font-size: 0.775rem;">
                    <span style="color: var(--excl-muted);">${bVal.toFixed(1)}%</span> → <span style="color: var(--excl-accent); font-weight: 600;">${aVal.toFixed(1)}%</span>
                  </div>
                </div>
              `
            }).join("")}
          </div>

          <div class="excl-table-scroll" style="max-height: 220px;">
            <table class="excl-table">
              <thead>
                <tr>
                  <th>Ticker</th>
                  <th class="excl-number">Before (%)</th>
                  <th class="excl-number">After (%)</th>
                  <th style="text-align: center;">Statut</th>
                </tr>
              </thead>
              <tbody>
                ${allTickers.map(t => {
                  const bVal = (exclusions.weights_before[t] ?? 0) * 100
                  const aVal = (exclusions.weights_after[t] ?? 0) * 100
                  const isEligible = exclusions.eligible_tickers.includes(t)
                  const isExcluded = !isEligible
                  const isAaplFloor = t === "AAPL" && keepAaplVal !== null && keepAaplVal > 0
                  
                  let statusBadge = `<span class="excl-status-badge excl-status-eligible">Éligible</span>`
                  if (isExcluded) {
                    statusBadge = `<span class="excl-status-badge excl-status-excluded">Exclu</span>`
                  } else if (isAaplFloor) {
                    statusBadge = `<span class="excl-status-badge excl-status-floor">Plancher AAPL</span>`
                  }

                  return `
                    <tr>
                      <td><strong>${escape(t)}</strong></td>
                      <td class="excl-number">${bVal.toFixed(1)}%</td>
                      <td class="excl-number" style="font-weight: 600; color: var(--excl-accent);">${aVal.toFixed(1)}%</td>
                      <td style="text-align: center;">${statusBadge}</td>
                    </tr>
                  `
                }).join("")}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <!-- Sourced News Alerts Flow -->
      <section class="excl-panel" style="margin-top: 1.5rem;">
        <h2>
          Sourced News Alerts & Severity (0.00 - 1.00)
          <span style="font-size: 0.8rem; font-weight: 400; color: var(--excl-muted);">Badge rouge EXCLU sur articles franchissant les critères</span>
        </h2>
        <div class="excl-news-grid" style="margin-top: 1rem;">
          ${exclusions.alerts.map(a => {
            const sev = Number(a.severity)
            const isExcludedTicker = exclusions.excluded_tickers.some(ex => ex.ticker === a.ticker)
            const matchesRiskOrKw = (params.selected_risks.includes(a.category)) || 
              ((params.custom_keywords ?? []).some(kw => kw.trim() && a.title.toLowerCase().includes(kw.trim().toLowerCase())))
            const actuallyExcluded = isExcludedTicker && matchesRiskOrKw && sev >= params.min_severity

            return `
              <div class="excl-news-card ${actuallyExcluded ? 'excl-news-excluded' : ''}">
                <div class="excl-news-header">
                  <div class="excl-news-meta">
                    <span style="font-family: ui-monospace, monospace; font-weight: 700; color: var(--excl-text);">${escape(a.ticker)}</span>
                    <span>•</span>
                    <span>${escape(a.publishedAt)}</span>
                    <span>•</span>
                    <span style="background: var(--excl-bg); padding: 0.1rem 0.4rem; border-radius: 4px; border: 1px solid var(--excl-border);">${escape(a.category)}</span>
                  </div>
                  <div style="display: flex; align-items: center; gap: 0.75rem;">
                    ${actuallyExcluded ? `<span class="excl-badge-excluded-tag">Exclu</span>` : ''}
                    <span class="excl-sev-badge ${getSeverityBadgeClass(sev)}">${sev.toFixed(2)}</span>
                  </div>
                </div>
                <div class="excl-news-title">
                  <em>${escape(a.source)}</em>: ${escape(a.title)}
                </div>
              </div>
            `
          }).join("")}
        </div>
      </section>
    </div>
  `

  const form = container.querySelector<HTMLFormElement>("#exclusion-config-form")!
  const sevSlider = container.querySelector<HTMLInputElement>("#min-severity-slider")!
  const sevInput = container.querySelector<HTMLInputElement>("#min-severity-input")!
  const sevBadgePreview = container.querySelector<HTMLElement>("#sev-badge-preview")!
  const submitBtn = container.querySelector<HTMLButtonElement>("#submit-btn")!
  const errorBanner = container.querySelector<HTMLElement>("#error-banner")!
  const sumCounter = container.querySelector<HTMLElement>("#initial-sum-counter")!

  // Update initial weights sum counter dynamically
  function updateInitialSum() {
    const inputs = Array.from(container.querySelectorAll<HTMLInputElement>(".init-weight-input"))
    const sum = inputs.reduce((acc, inp) => acc + Math.max(0, parseFloat(inp.value) || 0), 0)
    sumCounter.textContent = `Total saisi : ${sum.toFixed(1)} %`
    if (Math.abs(sum - 100) > 0.1) {
      sumCounter.style.color = "var(--excl-amber)"
    } else {
      sumCounter.style.color = "var(--excl-green)"
    }
  }

  container.querySelectorAll<HTMLInputElement>(".init-weight-input").forEach(inp => {
    inp.addEventListener("input", updateInitialSum)
  })
  updateInitialSum()

  // Sync Slider and Number input for severity
  sevSlider.addEventListener("input", () => {
    const val = parseFloat(sevSlider.value).toFixed(2)
    sevInput.value = val
    sevBadgePreview.textContent = val
    sevBadgePreview.className = `excl-sev-badge ${getSeverityBadgeClass(parseFloat(val))}`
  })

  sevInput.addEventListener("input", () => {
    let val = parseFloat(sevInput.value)
    if (isNaN(val)) val = 0.5
    val = Math.max(0, Math.min(1, val))
    sevSlider.value = String(val)
    const formatted = val.toFixed(2)
    sevBadgePreview.textContent = formatted
    sevBadgePreview.className = `excl-sev-badge ${getSeverityBadgeClass(val)}`
  })

  // Risk Pill Toggle interactivity
  container.querySelectorAll<HTMLElement>(".excl-risk-pill").forEach(pill => {
    const checkbox = pill.querySelector<HTMLInputElement>("input[type='checkbox']")!
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        pill.classList.add("excl-active")
      } else {
        pill.classList.remove("excl-active")
      }
      void executeEvaluation()
    })
  })

  container.querySelector("#normalize-btn")?.addEventListener("click", () => {
    const inputs = Array.from(container.querySelectorAll<HTMLInputElement>(".init-weight-input"))
    const sum = inputs.reduce((acc, inp) => acc + Math.max(0, parseFloat(inp.value) || 0), 0)
    if (sum > 0) {
      inputs.forEach(inp => {
        const val = Math.max(0, parseFloat(inp.value) || 0)
        inp.value = ((val / sum) * 100).toFixed(1)
      })
      updateInitialSum()
      void executeEvaluation()
    }
  })

  async function executeEvaluation() {
    errorBanner.style.display = "none"
    submitLoading(submitBtn, true)

    const checkedRisks = Array.from(form.querySelectorAll<HTMLInputElement>("input[name='risk']:checked"))
      .map(i => i.value)
    const keywords = (container.querySelector<HTMLInputElement>("#custom-keywords")?.value ?? "").split(",")
    
    let rawSev = (container.querySelector<HTMLInputElement>("#min-severity-input")?.value ?? "0.5").replace(",", ".")
    let minSeverity = parseFloat(rawSev)
    if (isNaN(minSeverity)) minSeverity = 0.5
    if (minSeverity > 1.0) minSeverity /= 100.0

    const maxWeight = parseFloat(container.querySelector<HTMLInputElement>("#max-weight-input")?.value ?? "10") / 100.0
    
    const keepAaplStr = container.querySelector<HTMLInputElement>("#keep-aapl-input")?.value ?? ""
    const keepAaplWeight = keepAaplStr.trim() !== "" ? parseFloat(keepAaplStr) / 100.0 : null

    const initWeights: Record<string, number> = {}
    container.querySelectorAll<HTMLInputElement>(".init-weight-input").forEach(inp => {
      const ticker = inp.dataset.ticker!
      initWeights[ticker] = Math.max(0, parseFloat(inp.value) || 0) / 100.0
    })

    const paramsQuery = new URLSearchParams()
    paramsQuery.set("risks", checkedRisks.join(","))
    paramsQuery.set("keywords", keywords.join(","))
    paramsQuery.set("min_severity", String(minSeverity))
    paramsQuery.set("max_weight", String(maxWeight))
    paramsQuery.set("initial_weights", JSON.stringify(initWeights))
    if (keepAaplWeight !== null && !isNaN(keepAaplWeight)) {
      paramsQuery.set("keep_aapl_weight", String(keepAaplWeight))
    }

    try {
      const res = await fetch(new URL(`api/exclusions?${paramsQuery.toString()}`, document.baseURI))
      if (!res.ok) throw new Error(`HTTP error ${res.status}`)
      const data = await res.json() as ExclusionsData
      snapshot.exclusions = data
      renderExclusions(container, snapshot)
    } catch (err) {
      errorBanner.textContent = "Impossible de joindre l'API Python (serveur arrêté ou injoignable). Vérifiez que `npm run dev` ou le serveur backend tourne."
      errorBanner.style.display = "block"
      submitLoading(submitBtn, false)
    }
  }

  function submitLoading(btn: HTMLButtonElement, loading: boolean) {
    btn.disabled = loading
    if (loading) {
      btn.innerHTML = `<span class="excl-spinner"></span><span>Calcul en cours…</span>`
    } else {
      btn.innerHTML = `<span>Recalculer la couverture</span>`
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault()
    void executeEvaluation()
  })

  // Auto-recalculate on range or number change
  sevInput.addEventListener("change", () => {
    void executeEvaluation()
  })
}
