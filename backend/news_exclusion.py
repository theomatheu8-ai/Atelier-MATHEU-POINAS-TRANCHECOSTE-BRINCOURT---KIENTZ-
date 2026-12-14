import json
import os
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
import urllib.error
import xml.etree.ElementTree as ET
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FALLBACK_PATH = ROOT / "data" / "news_fallback.json"

DEFAULT_TICKERS = ["AAPL", "MSFT", "NVDA", "OR.PA", "MC.PA", "SIKA.SW", "ITX.MC", "7203.T", "SONY", "NESN.SW"]

RISK_KEYWORDS = {
    "supply_chain_gvc": ["supply chain", "manufacturing", "semiconductor", "shortage", "tariff", "geopolitical", "chip", "factory", "disruption"],
    "regulatory_antitrust": ["antitrust", "regulatory", "fine", "investigation", "lawsuit", "scrutiny", "court", "probe", "sanction"],
    "earnings_credit": ["earnings", "warning", "degradation", "debt", "credit", "revenue drop", "profit", "loss", "miss", "bankruptcy", "default"],
    "climate_esg": ["climate", "carbon", "esg", "controversy", "emission", "sustainability", "pollution", "green"]
}

CRITICAL_TERMS = ["ban", "fraud", "bankruptcy", "default", "shutdown", "sanction", "blockade", "recall", "indictment"]
MAJOR_TERMS = ["antitrust", "fine", "lawsuit", "probe", "investigation", "tariff", "shortage", "disruption", "downgrade", "profit warning", "miss", "strike", "scrutiny"]
MODERATE_TERMS = ["delay", "pressure", "concern", "headwind", "emission", "pollution", "esg", "regulatory"]

TIER_1_SOURCES = ["reuters", "bloomberg", "financial times", "wall street journal", "wsj", "cnbc"]

_NEWS_CACHE = {
    "timestamp": 0.0,
    "data": None
}
CACHE_TTL = 600.0

def compute_news_severity(title, category, source="", published_at=""):
    title_lower = title.lower()
    score = 0.20 if category else 0.10

    for term in CRITICAL_TERMS:
        if term in title_lower:
            score += 0.50
            break
    else:
        for term in MAJOR_TERMS:
            if term in title_lower:
                score += 0.35
                break
        else:
            for term in MODERATE_TERMS:
                if term in title_lower:
                    score += 0.20
                    break

    source_lower = source.lower()
    is_tier_1 = any(src in source_lower for src in TIER_1_SOURCES)
    credibility_mult = 1.0 if is_tier_1 else 0.90
    score *= credibility_mult

    return min(1.0, round(score, 2))

def load_fallback_news():
    if FALLBACK_PATH.exists():
        try:
            with FALLBACK_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("fallback_news", [])
        except Exception:
            pass
    return []

def fetch_live_news(tickers):
    with ThreadPoolExecutor(max_workers=5) as pool:
        return [item for batch in pool.map(_fetch_ticker, tickers) for item in batch]


def _fetch_ticker(ticker):
    articles = []
    query = urllib.parse.quote(f"{ticker} stock news")
    url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            xml_data = resp.read()
            root = ET.fromstring(xml_data)
            for item in root.findall(".//item")[:3]:
                title_elem = item.find("title")
                pub_elem = item.find("pubDate")
                source_elem = item.find("source")
                title = title_elem.text if title_elem is not None else ""
                if title:
                    articles.append({
                        "ticker": ticker,
                        "title": title,
                        "source": (source_elem.text if source_elem is not None else None) or "Google News RSS",
                        "published_at": parsedate_to_datetime(pub_elem.text).date().isoformat()
                        if pub_elem is not None and pub_elem.text else ""
                    })
    except Exception:
        return articles
    return articles

def _lexical_score(title, category="", source="", published_at=""):
    cat = category or next((risk for risk, terms in RISK_KEYWORDS.items()
                            if any(term in title.lower() for term in terms)), "other")
    return cat, compute_news_severity(title, cat, source, published_at)

def classify_news_batch(news_items, selected_risks):
    api_key = os.environ.get("GEMINI_API_KEY")
    if api_key:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={api_key}"
        prompt = f"""
        Analyze the following news items. For each item, classify its primary category from: {list(RISK_KEYWORDS.keys())}.
        Return a strict JSON list of objects with keys: ticker, title, source, published_at, category.
        News items: {json.dumps(news_items)}
        """
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"}
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                text_resp = res_data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(text_resp)
                if isinstance(parsed, list):
                    scored_ai = []
                    for item in parsed:
                        t = item.get("title", "")
                        c = item.get("category", "supply_chain_gvc")
                        s = item.get("source", "")
                        p = item.get("published_at", "")
                        sev = compute_news_severity(t, c, s, p)
                        scored_ai.append({
                            "ticker": item.get("ticker"),
                            "title": t,
                            "source": s or "Gemini Analysis",
                            "published_at": p or datetime.now().strftime("%Y-%m-%d"),
                            "category": c,
                            "severity": sev
                        })
                    return scored_ai
        except Exception:
            pass

    scored = []
    for item in news_items:
        t = item.get("title", "")
        c = item.get("category", "")
        s = item.get("source", "Fallback RSS")
        p = item.get("published_at", datetime.now().strftime("%Y-%m-%d"))
        cat, _ = _lexical_score(t, c, s, p)
        sev = compute_news_severity(t, cat, s, p)
        scored.append({
            "ticker": item.get("ticker"),
            "title": t,
            "source": s,
            "published_at": p,
            "category": cat,
            "severity": sev
        })
    return scored

def _allocate_with_cap(current_eligible, weights_before, max_weight):
    if not current_eligible:
        return {}
    effective_max = max(max_weight, 1.0 / len(current_eligible))
    init_sum = sum(weights_before.get(t, 0.0) for t in current_eligible)

    rel_weights = {}
    if init_sum > 0:
        for t in current_eligible:
            rel_weights[t] = weights_before.get(t, 0.0) / init_sum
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

    return raw_allocated

def evaluate_exclusions(
    tickers=None,
    selected_risks=None,
    custom_keywords=None,
    min_severity=0.5,
    initial_weights=None,
    max_weight=0.10,
    keep_aapl_weight=None,
    use_live=True
):
    global _NEWS_CACHE
    if tickers is None:
        tickers = DEFAULT_TICKERS
    if selected_risks is None:
        selected_risks = ["supply_chain_gvc", "regulatory_antitrust"]
    if custom_keywords is None:
        custom_keywords = []

    custom_kw_lower = [k.strip().lower() for k in custom_keywords if k and k.strip()]

    now = time.time()
    cached = _NEWS_CACHE
    if use_live and cached["data"] and cached["symbols"] == tuple(tickers) and now - cached["timestamp"] < CACHE_TTL:
        analyzed_alerts = cached["data"]
        feed = cached["feed"]
    else:
        raw_news = fetch_live_news(tickers) if use_live else []
        feed = "rss" if raw_news else "sample"
        analyzed_alerts = classify_news_batch(raw_news, selected_risks) if raw_news else load_fallback_news()
        if use_live:
            _NEWS_CACHE = {"timestamp": now, "data": analyzed_alerts, "feed": feed, "symbols": tuple(tickers)}

    excluded_tickers_map = {}
    alerts_out = []

    for item in analyzed_alerts:
        ticker = item.get("ticker")
        if ticker not in tickers:
            continue
        category = item.get("category")
        title = item.get("title", "")
        source = item.get("source", "")
        published_at = item.get("published_at", "2026-12-12")

        severity = compute_news_severity(title, category, source, published_at)

        alerts_out.append({
            "ticker": ticker,
            "title": title,
            "source": source,
            "publishedAt": published_at,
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

    has_keep_aapl = keep_aapl_weight is not None and float(keep_aapl_weight) > 0.0
    if has_keep_aapl and "AAPL" in excluded_tickers_map:
        del excluded_tickers_map["AAPL"]

    excluded_tickers = list(excluded_tickers_map.values())
    excluded_set = set(excluded_tickers_map.keys())
    eligible_tickers = [t for t in tickers if t not in excluded_set]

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

    weights_after = {t: 0.0 for t in tickers}
    min_aapl = float(keep_aapl_weight) if has_keep_aapl else None
    current_eligible = [t for t in eligible_tickers]

    if current_eligible:
        if min_aapl is not None and "AAPL" in current_eligible:
            remaining_budget = max(0.0, 1.0 - min_aapl)
            other_eligible = [t for t in current_eligible if t != "AAPL"]

            if not other_eligible:
                weights_after["AAPL"] = 1.0
            else:
                effective_max = max(max_weight, remaining_budget / len(other_eligible))
                raw_allocated = _allocate_with_cap(other_eligible, weights_before, effective_max)
                alloc_sum = sum(raw_allocated.values())
                if alloc_sum > 0:
                    for t in other_eligible:
                        raw_allocated[t] = (raw_allocated[t] / alloc_sum) * remaining_budget
                for t, w in raw_allocated.items():
                    weights_after[t] = w

                allocated_others_sum = sum(weights_after[t] for t in other_eligible)
                weights_after["AAPL"] = max(min_aapl, 1.0 - allocated_others_sum)
        else:
            raw_allocated = _allocate_with_cap(current_eligible, weights_before, max_weight)
            for t, w in raw_allocated.items():
                weights_after[t] = w

    for t in tickers:
        if t not in weights_after:
            weights_after[t] = 0.0

    after_sum = sum(weights_after.values())
    if after_sum > 0:
        for t in weights_after:
            weights_after[t] /= after_sum

    return {
        "feed": feed,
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
            "keep_aapl_weight": keep_aapl_weight,
            "use_live": use_live
        }
    }
