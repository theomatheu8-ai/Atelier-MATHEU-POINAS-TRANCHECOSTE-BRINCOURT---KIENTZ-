"""Extract monitored equity positions only. The fund files never enter the static build."""
import csv
import io
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.request import Request, urlopen
from zipfile import ZipFile

ISHARES = {
    "ACWI": "239600/ishares-msci-acwi-etf",
    "EWJ": "239665/ishares-msci-japan-etf",
    "EWC": "239615/ishares-msci-canada-etf",
    "EZU": "239644/ishares-msci-eurozone-etf",
    "EWA": "239607/ishares-msci-australia-etf",
    "EEM": "239637/ishares-msci-emerging-markets-etf",
    "IEF": "239456/ishares-710-year-treasury-bond-etf",
}
# Country matters: local codes can refer to unrelated issuers on other exchanges.
ISSUERS = {
    ("AAPL", "United States"): "AAPL", ("NVDA", "United States"): "NVDA",
    ("MSFT", "United States"): "MSFT", ("OR", "France"): "OR.PA",
    ("MC", "France"): "MC.PA", ("ITX", "Spain"): "ITX.MC",
    ("SIKA", "Switzerland"): "SIKA.SW", ("NESN", "Switzerland"): "NESN.SW",
    ("7203", "Japan"): "7203.T", ("6758", "Japan"): "SONY",
}


def ishares_rows(raw):
    rows = csv.reader(io.StringIO(raw.decode("utf-8-sig")))
    next(rows)
    day = datetime.strptime(next(rows)[1], "%b %d, %Y").date()
    header = next(row for row in rows if "Weight (%)" in row)
    positions = []
    for row in rows:
        if len(row) != len(header):
            continue
        fields = dict(zip(header, row))
        key = fields.get("Ticker"), fields["Location"]
        ticker = ISSUERS.get(key) if fields["Asset Class"] == "Equity" else None
        positions.append((ticker, float(fields["Weight (%)"])))
    return day, positions


def sector_rows(raw, symbol):
    # State Street's daily XLSX lists the ticker in B and percentage weight in E.
    with ZipFile(io.BytesIO(raw)) as book:
        strings = ["".join(si.itertext()) for si in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        xml = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    rows = {}
    for row in xml.findall(".//{*}row"):
        cells = {}
        for cell in row.findall("{*}c"):
            v = cell.findtext("{*}v")
            if v:
                cells[cell.get("r")[0]] = strings[int(v)] if cell.get("t") == "s" else v
        rows[int(row.get("r"))] = cells
    if rows[2]["B"] != symbol or rows[5]["E"] != "Weight":
        raise ValueError("Unexpected holdings sheet")
    day = datetime.strptime(rows[3]["B"], "As of %d-%b-%Y").date()
    return day, [(ISSUERS.get((row.get("B"), "United States")), float(row["E"]))
                 for i, row in rows.items() if i > 5 and "E" in row]


def download_fund(symbol):
    if symbol in ISHARES:
        url = f"https://www.ishares.com/us/products/{ISHARES[symbol]}/latest-holdings.csv"
    else:
        url = ("https://www.ssga.com/us/en/intermediary/library-content/products/"
               f"fund-data/etfs/us/holdings-daily-us-en-{symbol.lower()}.xlsx")
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=12) as response:
        raw = response.read()
    day, rows = ishares_rows(raw) if symbol in ISHARES else sector_rows(raw, symbol)
    if not 95 < sum(weight for _, weight in rows) < 105:
        raise ValueError("Incomplete fund")
    weights = {}
    for ticker, pct in rows:
        if ticker:
            weights[ticker] = weights.get(ticker, 0) + pct / 100
    if symbol == "ACWI" and "AAPL" not in weights:
        raise ValueError("Missing ACWI Apple weight")
    return {"date": day.isoformat(), "weights": weights, "url": url}


def load_funds(symbols):
    funds = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = {s: pool.submit(download_fund, s) for s in symbols if s not in ("GLD", "AAPL")}
        for symbol, job in jobs.items():
            try:
                funds[symbol] = job.result()
            except Exception as exc:
                print(f"{symbol} holdings unavailable: {exc}")
    return funds
