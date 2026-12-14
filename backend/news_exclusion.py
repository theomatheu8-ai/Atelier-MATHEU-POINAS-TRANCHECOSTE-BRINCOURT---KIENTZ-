import json
import os
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FALLBACK_PATH = ROOT / "data" / "news_fallback.json"

DEFAULT_TICKERS = ["AAPL", "MSFT", "NVDA", "OR.PA", "MC.PA", "SIKA.SW", "ITX.MC", "7203.T", "SONY", "NESN.SW"]

def load_fallback_news():
    if FALLBACK_PATH.exists():
        try:
            with FALLBACK_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("fallback_news", [])
        except Exception:
            pass
    return []

def evaluate_exclusions(
    tickers=None,
    selected_risks=None,
    custom_keywords=None,
    min_severity=0.5,
    initial_weights=None,
    max_weight=0.10,
    keep_aapl_weight=None
):
    if tickers is None:
        tickers = DEFAULT_TICKERS
    if selected_risks is None:
        selected_risks = ["supply_chain_gvc", "regulatory_antitrust"]
    if custom_keywords is None:
        custom_keywords = []
    
    custom_kw_lower = [k.strip().lower() for k in custom_keywords if k and k.strip()]

    raw_news = load_fallback_news()
    
    excluded_tickers_map = {}
    alerts_out = []

    for item in raw_news:
        ticker = item.get("ticker")
        if ticker not in tickers:
            continue
        category = item.get("category")
        severity = float(item.get("severity", 0.0))
        title = item.get("title", "")
        source = item.get("source", "")
        
        alerts_out.append({
            "ticker": ticker,
            "title": title,
            "source": source,
            "publishedAt": item.get("published_at", "2026-12-12"),
            "category": category,
            "severity": severity
        })

        triggered_by_risk = category in selected_risks and severity >= min_severity
        triggered_by_kw = False
        if custom_kw_lower:
            title_lower = title.lower()
            if any(kw in title_lower for kw in custom_kw_lower) and severity >= min_severity:
                triggered_by_kw = True

        if triggered_by_risk or triggered_by_kw:
            motif_parts = []
            if triggered_by_risk:
                motif_parts.append(f"Risk '{category}' (sev {severity:.2f})")
            if triggered_by_kw:
                motif_parts.append(f"Keyword match (sev {severity:.2f})")
            motif = " & ".join(motif_parts) + f" via {source}: {title}"

            if ticker not in excluded_tickers_map or severity > excluded_tickers_map[ticker]["severity"]:
                excluded_tickers_map[ticker] = {
                    "ticker": ticker,
                    "motif": motif,
                    "severity": severity
                }

    excluded_tickers = list(excluded_tickers_map.values())
    excluded_set = set(excluded_tickers_map.keys())

    # If keep_aapl_weight is specified and > 0, override exclusion for AAPL so its lower bound constraint can be applied
    has_keep_aapl = keep_aapl_weight is not None and float(keep_aapl_weight) > 0.0
    if has_keep_aapl and "AAPL" in excluded_set:
        excluded_set.remove("AAPL")

    eligible_tickers = [t for t in tickers if t not in excluded_set]

    # Normalize initial_weights so sum == 1.0 and store in weights_before
    if initial_weights is None or not isinstance(initial_weights, dict):
        weights_before = {t: (0.65 if t == "AAPL" else (0.35 / max(1, len(tickers) - 1))) for t in tickers}
    else:
        w_sum = sum(float(initial_weights.get(t, 0.0)) for t in tickers)
        if w_sum <= 0:
            weights_before = {t: 1.0 / len(tickers) for t in tickers}
        else:
            weights_before = {t: float(initial_weights.get(t, 0.0)) / w_sum for t in tickers}

    for t in tickers:
        if t not in weights_before:
            weights_before[t] = 0.0

    # Portfolio reallocation after coverage with proportional weights and iterative capping
    weights_after = {}
    for t in tickers:
        if t in excluded_set:
            weights_after[t] = 0.0

    min_aapl = float(keep_aapl_weight) if has_keep_aapl else None

    current_eligible = [t for t in eligible_tickers if weights_after.get(t, 1.0) != 0.0]

    if not current_eligible:
        for t in tickers:
            weights_after[t] = 0.0
    else:
        if min_aapl is not None and "AAPL" in current_eligible:
            remaining_budget = max(0.0, 1.0 - min_aapl)
            other_eligible = [t for t in current_eligible if t != "AAPL"]
            
            if not other_eligible:
                weights_after["AAPL"] = 1.0
            else:
                effective_max = max(max_weight, remaining_budget / len(other_eligible))
                other_init_sum = sum(weights_before.get(t, 0.0) for t in other_eligible)
                rel_weights = {}
                if other_init_sum > 0:
                    for t in other_eligible:
                        rel_weights[t] = weights_before.get(t, 0.0) / other_init_sum
                else:
                    for t in other_eligible:
                        rel_weights[t] = 1.0 / len(other_eligible)

                raw_allocated = {t: 0.0 for t in other_eligible}
                rem = remaining_budget
                active_eligible = list(other_eligible)

                for _ in range(50):
                    if not active_eligible or rem <= 1e-6:
                        break
                    active_rel_sum = sum(rel_weights[t] for t in active_eligible)
                    if active_rel_sum <= 0:
                        add_per = rem / len(active_eligible)
                        for t in active_eligible:
                            raw_allocated[t] += add_per
                        rem = 0.0
                        break

                    next_active = []
                    redistribute_budget = 0.0

                    for t in active_eligible:
                        share = rel_weights[t] / active_rel_sum
                        potential = raw_allocated[t] + rem * share
                        if potential > effective_max + 1e-6:
                            excess = potential - effective_max
                            raw_allocated[t] = effective_max
                            redistribute_budget += excess
                        else:
                            raw_allocated[t] = potential
                            next_active.append(t)

                    rem = redistribute_budget
                    active_eligible = next_active

                for t in other_eligible:
                    weights_after[t] = raw_allocated[t]
                
                allocated_others_sum = sum(weights_after[t] for t in other_eligible)
                actual_aapl = max(min_aapl, 1.0 - allocated_others_sum)
                weights_after["AAPL"] = actual_aapl
        else:
            effective_max = max(max_weight, 1.0 / len(current_eligible))
            eligible_init_sum = sum(weights_before.get(t, 0.0) for t in current_eligible)
            rel_weights = {}
            if eligible_init_sum > 0:
                for t in current_eligible:
                    rel_weights[t] = weights_before.get(t, 0.0) / eligible_init_sum
            else:
                for t in current_eligible:
                    rel_weights[t] = 1.0 / len(current_eligible)

            raw_allocated = {t: 0.0 for t in current_eligible}
            remaining = 1.0
            active_eligible = list(current_eligible)

            for _ in range(50):
                if not active_eligible or remaining <= 1e-6:
                    break
                active_rel_sum = sum(rel_weights[t] for t in active_eligible)
                if active_rel_sum <= 0:
                    add_per = remaining / len(active_eligible)
                    for t in active_eligible:
                        raw_allocated[t] += add_per
                    remaining = 0.0
                    break

                next_active = []
                redistribute_budget = 0.0

                for t in active_eligible:
                    share = rel_weights[t] / active_rel_sum
                    potential = raw_allocated[t] + remaining * share
                    if potential > effective_max + 1e-6:
                        excess = potential - effective_max
                        raw_allocated[t] = effective_max
                        redistribute_budget += excess
                    else:
                        raw_allocated[t] = potential
                        next_active.append(t)

                remaining = redistribute_budget
                active_eligible = next_active

            for t in current_eligible:
                weights_after[t] = raw_allocated[t]

    for t in tickers:
        if t not in weights_after:
            weights_after[t] = 0.0

    after_sum = sum(weights_after.values())
    if after_sum > 0:
        for t in weights_after:
            weights_after[t] /= after_sum

    return {
        "eligible_tickers": eligible_tickers,
        "excluded_tickers": excluded_tickers,
        "alerts": alerts_out,
        "weights_before": weights_before,
        "weights_after": weights_after,
        "parameters": {
            "selected_risks": selected_risks,
            "custom_keywords": custom_keywords,
            "min_severity": min_severity,
            "max_weight": max_weight,
            "keep_aapl_weight": keep_aapl_weight
        }
    }
