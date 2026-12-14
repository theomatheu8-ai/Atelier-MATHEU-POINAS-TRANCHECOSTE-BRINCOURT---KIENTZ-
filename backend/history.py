"""Download aligned adjusted USD closes for the local Apple case study."""
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.request import Request, urlopen

from .workshop import ROOT
from .holdings import load_funds

HISTORY = ROOT / "data" / "local" / "apple-history.json"
SYMBOLS = ("AAPL", "ACWI", "XLV", "XLP", "XLI", "XLU", "XLE",
           "EWJ", "EZU", "EEM", "EWC", "EWA", "IEF", "GLD")


def parse_prices(symbol, result):
    if result["meta"]["currency"] != "USD" or result["meta"]["symbol"] != symbol:
        raise ValueError(f"{symbol} requires USD prices and matching ticker")
    times = result["timestamp"]
    prices = result["indicators"]["adjclose"][0]["adjclose"]
    if len(times) != len(prices):
        raise ValueError(f"{symbol} length mismatch")
    today = datetime.now(timezone.utc).date()
    series = {}
    for stamp, value in zip(times, prices):
        day = datetime.fromtimestamp(stamp, timezone.utc).date()
        if day < today and value is not None and math.isfinite(value) and value > 0:
            series[day.isoformat()] = value
    return series


def download(symbol):
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=15y"
        try:
            request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=20) as response:
                return parse_prices(symbol, json.load(response)["chart"]["result"][0])
        except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
            if host == "query2":
                raise RuntimeError(f"Unable to load {symbol}") from error


def align(series):
    days = sorted(set.intersection(*(set(values) for values in series.values())))
    if len(days) < 3300 or len(days) < .98 * max(map(len, series.values())):
        raise ValueError("Insufficient common USD history")
    return {"dates": days, "prices": {s: [values[d] for d in days] for s, values in series.items()}}


def main():
    with ThreadPoolExecutor(max_workers=3) as pool:
        data = align(dict(zip(SYMBOLS, pool.map(download, SYMBOLS))))
    HISTORY.parent.mkdir(exist_ok=True, parents=True)
    data["funds"] = load_funds(SYMBOLS)
    temp = HISTORY.with_suffix(".tmp")
    temp.write_text(json.dumps(data, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(HISTORY)
    print(f"Yahoo Finance | {len(data['dates'])} common closes | {data['dates'][0]} to {data['dates'][-1]}")


if __name__ == "__main__":
    main()
