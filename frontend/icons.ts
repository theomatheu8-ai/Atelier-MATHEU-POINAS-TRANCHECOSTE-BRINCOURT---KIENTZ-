import { LayoutDashboard, BriefcaseBusiness, ChartNoAxesCombined, ShieldCheck, Database,
  Search, Layers, Wallet, TrendingUp, Activity, TrendingDown,
  SlidersHorizontal, ArrowUpRight, ArrowRight, X, Menu } from "lucide"

const icons = {
  overview: LayoutDashboard, portfolio: BriefcaseBusiness, backtest: ChartNoAxesCombined,
  exclusions: ShieldCheck, data: Database, research: Search, investment: Layers,
  Wallet, TrendingUp, Activity, TrendingDown, SlidersHorizontal,
  ArrowUpRight, ArrowRight, X, Menu,
}

export function icon(name: keyof typeof icons) {
  const shape = icons[name].map(([tag, attrs]) => {
    const props = Object.entries(attrs).map(([k, v]) => `${k}="${v}"`).join(" ")
    return `<${tag} ${props}/>`
  }).join("")
  return `<svg aria-hidden="true" class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${shape}</svg>`
}

export function mountIcons() {
  document.querySelectorAll<HTMLElement>("[data-view], [data-icon]").forEach(el => {
    const name = el.dataset.icon ?? el.dataset.view
    el.insertAdjacentHTML("afterbegin", icon(name as keyof typeof icons))
  })
}
