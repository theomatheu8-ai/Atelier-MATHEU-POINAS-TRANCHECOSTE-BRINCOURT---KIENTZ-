"""
lookthrough.py — Exposition réelle d'un portefeuille par transparence (look-through)
====================================================================================
Personne 2 (Portfolio Management) — v1

Objectif
--------
Pour un portefeuille mêlant titres en direct, ETF et indices, calculer l'exposition
réelle par titre et par secteur, en séparant :
  - direct   : poids détenu en direct ;
  - indirect : somme sur les fonds f de  w_f × poids du titre dans f ;
  - total    : direct + indirect.
Exemple : AAPL détenu à 5 % en direct + 30 % d'ACWI (AAPL ≈ 4,5 % de l'ACWI)
          → indirect 1,35 %, total 6,35 %.

Sources de composition (par ordre de priorité)
----------------------------------------------
1. CSV iShares (composition complète, ~2 300 lignes pour ACWI) :
   https://www.ishares.com/us/products/239600/ishares-msci-acwi-etf/1467271812596.ajax?fileType=csv&fileName=ACWI_holdings&dataType=fund
   -> `load_ishares_csv(chemin_ou_url)`. Fichier à télécharger depuis le site si l'URL
      est bloquée (souvent le cas hors navigateur).
2. yfinance `Ticker(etf).funds_data` : top 10 positions + répartition sectorielle.
   -> `load_yfinance_fund(ticker)`. Le reste (≈ 75-85 % pour ACWI) est une ligne
      résiduelle "_AUTRES_<ETF>" ventilée par secteur selon la répartition du fonds.
3. Composition manuelle (DataFrame / CSV : ticker, name, sector, weight).

Hypothèses (v1)
---------------
H1  Composition figée à la date du fichier (pas d'historique) ; à rafraîchir à chaque
    rééquilibrage. Pour le backtest 10 ans, c'est une approximation (biais de look-ahead
    sur la composition).
H2  Seule la poche actions est transparisée ; cash, futures, change sont regroupés dans
    "Cash/Autres" (ils sortent de l'exposition titres).
H3  Poids du fonds = poids en valeur de marché publiés par l'émetteur, renormalisés à 1
    sur les lignes retenues.
H4  Secteurs en GICS niveau 1 (11 secteurs). Les libellés yfinance sont mappés en GICS.
H5  Rapprochement des tickers : symboles US identiques ; pour les autres places, suffixe
    Yahoo ajouté selon la colonne Exchange de iShares (table EXCHANGE_SUFFIX, partielle).
    Les titres non rapprochés restent dans la sortie sous leur ticker émetteur.
    Classes d'actions US : table SHARE_CLASS_YAHOO (BRKB -> BRK-B, BFB -> BF-B) ;
    Hong Kong : code complété à 4 chiffres (700 -> 0700.HK). Voir ishares_to_yahoo.
    Source par défaut : charger_composition() lit data/ACWI_holdings.csv s'il existe,
    sinon yfinance avec avertissement.
H6  Un indice (ex. "^990100-USD-STRD" / MSCI ACWI) est traité comme son ETF réplicant
    (ACWI) : INDEX_PROXY.
H7  Fonds de fonds : transparence récursive jusqu'à MAX_DEPTH niveaux.
H8  Pas de levier, pas de position courte ; frais et écart de suivi des ETF ignorés.
"""
from __future__ import annotations

import io
import os
import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

MAX_DEPTH = 3
RESIDUAL_PREFIX = "_AUTRES_"

GICS_SECTORS = [
    "Information Technology", "Financials", "Health Care", "Consumer Discretionary",
    "Communication", "Industrials", "Consumer Staples", "Energy", "Materials",
    "Utilities", "Real Estate",
]

# yfinance (info['sector'] et funds_data.sector_weightings) -> GICS
SECTOR_MAP = {
    "technology": "Information Technology", "information technology": "Information Technology",
    "financial services": "Financials", "financial_services": "Financials", "financials": "Financials",
    "healthcare": "Health Care", "health care": "Health Care",
    "consumer cyclical": "Consumer Discretionary", "consumer_cyclical": "Consumer Discretionary",
    "consumer discretionary": "Consumer Discretionary",
    "communication services": "Communication", "communication_services": "Communication",
    "communication": "Communication",
    "industrials": "Industrials",
    "consumer defensive": "Consumer Staples", "consumer_defensive": "Consumer Staples",
    "consumer staples": "Consumer Staples",
    "energy": "Energy",
    "basic materials": "Materials", "basic_materials": "Materials", "materials": "Materials",
    "utilities": "Utilities",
    "real estate": "Real Estate", "realestate": "Real Estate",
}

# Colonne Exchange iShares -> suffixe Yahoo (H5, à compléter)
EXCHANGE_SUFFIX = {
    "Tokyo Stock Exchange": ".T", "London Stock Exchange": ".L", "Xetra": ".DE",
    "Nyse Euronext - Euronext Paris": ".PA", "Euronext Amsterdam": ".AS",
    "SIX Swiss Exchange": ".SW", "Toronto Stock Exchange": ".TO", "Hong Kong Exchanges And Clearing Ltd": ".HK",
    "Asx - All Markets": ".AX", "Korea Exchange (Stock Market)": ".KS", "Taiwan Stock Exchange": ".TW",
    "Borsa Italiana": ".MI", "Bolsa De Madrid": ".MC", "Nasdaq Omx Nordic": ".ST",
}

INDEX_PROXY = {"^990100-USD-STRD": "ACWI", "MSCI ACWI": "ACWI", "^GSPC": "SPY", "^NDX": "QQQ"}

# Actions américaines à classes multiples : iShares colle la classe au symbole (BRKB),
# Yahoo la sépare par un tiret (BRK-B). Table explicite : une règle générique casserait
# des symboles légitimes (GOOGL, FOXA, NWSA…). À compléter si un titre reste non rapproché.
SHARE_CLASS_YAHOO = {
    "BRKB": "BRK-B", "BRKA": "BRK-A", "BFB": "BF-B", "BFA": "BF-A", "LENB": "LEN-B",
    "HEIA": "HEI-A", "MOGA": "MOG-A", "UHALB": "UHAL-B", "CWENA": "CWEN-A", "BIOB": "BIO-B",
}

# Places dont Yahoo attend un code numérique sur 4 chiffres (ex. iShares "700" -> "0700.HK")
PAD_4_DIGITS = {".HK"}

DEFAULT_HOLDINGS_CSV = "data/ACWI_holdings.csv"


def ishares_to_yahoo(ticker, exchange=None) -> str:
    """Symbole iShares -> symbole Yahoo (H5).
    - place connue (EXCHANGE_SUFFIX) : suffixe Yahoo, code numérique complété à 4 chiffres à
      Hong Kong ;
    - sinon (US) : classes d'actions via SHARE_CLASS_YAHOO, et '.' ou '/' -> '-' (BRK.B -> BRK-B).
    """
    t = str(ticker).strip().upper()
    ex = "" if exchange is None or (isinstance(exchange, float) and np.isnan(exchange)) else str(exchange).strip()
    suf = EXCHANGE_SUFFIX.get(ex, "")
    if suf:
        if suf in PAD_4_DIGITS and t.isdigit():
            t = t.zfill(4)
        return t + suf
    t = SHARE_CLASS_YAHOO.get(t, t)
    return t.replace(".", "-").replace("/", "-")


def normalize_sector(s) -> str:
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return "Inconnu"
    return SECTOR_MAP.get(str(s).strip().lower(), str(s).strip())


# ---------------------------------------------------------------------------
# Chargement des compositions
# ---------------------------------------------------------------------------
def _clean_holdings(df: pd.DataFrame, fund: str) -> pd.DataFrame:
    """Format standard : ticker, name, sector, weight (somme = 1)."""
    out = df[["ticker", "name", "sector", "weight"]].copy()
    out["ticker"] = out["ticker"].astype(str).str.strip()
    out["sector"] = out["sector"].map(normalize_sector)
    out["weight"] = pd.to_numeric(out["weight"], errors="coerce").fillna(0.0)
    out = out[out["weight"] > 0].groupby("ticker", as_index=False).agg(
        name=("name", "first"), sector=("sector", "first"), weight=("weight", "sum"))
    out["weight"] /= out["weight"].sum()          # H3
    out["fund"] = fund
    return out.sort_values("weight", ascending=False).reset_index(drop=True)


def load_ishares_csv(path_or_buffer, fund: str = "ACWI", map_to_yahoo: bool = True) -> pd.DataFrame:
    """Parse le CSV de composition iShares (en-tête de ~9 lignes avant le tableau)."""
    if isinstance(path_or_buffer, str) and path_or_buffer.startswith("http"):
        import requests
        txt = requests.get(path_or_buffer, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).text
    elif isinstance(path_or_buffer, str):
        with open(path_or_buffer, encoding="utf-8-sig") as f:
            txt = f.read()
    else:
        txt = path_or_buffer.read()
    lines = txt.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("Ticker,"))
    raw = pd.read_csv(io.StringIO("\n".join(lines[start:])), thousands=",")
    raw = raw[raw["Asset Class"].eq("Equity")]            # H2
    tick = raw["Ticker"].astype(str).str.strip()
    if map_to_yahoo:
        exch = raw["Exchange"] if "Exchange" in raw else pd.Series(None, index=raw.index)
        tick = pd.Series([ishares_to_yahoo(t, e) for t, e in zip(tick, exch)], index=raw.index)
    df = pd.DataFrame({"ticker": tick, "name": raw["Name"], "sector": raw["Sector"],
                       "weight": raw["Weight (%)"] / 100})
    return _clean_holdings(df, fund)


def load_yfinance_fund(ticker: str) -> pd.DataFrame:
    """Top positions + ligne résiduelle ventilée par secteur (source 2)."""
    import yfinance as yf
    fd = yf.Ticker(ticker).funds_data
    top = fd.top_holdings.reset_index()                   # Symbol, Name, Holding Percent
    top.columns = ["ticker", "name", "weight"]
    top["sector"] = [normalize_sector(yf.Ticker(t).info.get("sector")) for t in top["ticker"]]
    fund_sect = pd.Series({normalize_sector(k): v for k, v in fd.sector_weightings.items()})
    return _with_residual(top, fund_sect, ticker)


def charger_composition(fund: str = "ACWI", chemin: str | None = None) -> pd.DataFrame:
    """Composition d'un fonds selon l'ordre de priorité des sources :
    1. CSV iShares local (`chemin`, par défaut data/<FUND>_holdings.csv) s'il existe ;
    2. sinon yfinance (top 10 + résiduel sectoriel), avec un avertissement explicite.
    ishares.com bloque les requêtes hors navigateur : télécharger le CSV à la main depuis
    la page du fonds et le déposer dans data/."""
    chemin = chemin or DEFAULT_HOLDINGS_CSV.replace("ACWI", fund)
    if os.path.exists(chemin):
        return load_ishares_csv(chemin, fund=fund)
    warnings.warn(f"[lookthrough] {chemin} introuvable : composition de {fund} via yfinance "
                  f"(top 10 positions seulement, le reste est ventilé par secteur dans "
                  f"'{RESIDUAL_PREFIX}{fund}|<secteur>'). L'exposition indirecte titre par titre "
                  f"est donc sous-estimée hors top 10.")
    return load_yfinance_fund(fund)


def _with_residual(top: pd.DataFrame, fund_sectors: pd.Series, fund: str) -> pd.DataFrame:
    """Ajoute une ligne _AUTRES_<fund> par secteur = poids sectoriel du fonds − top holdings."""
    fund_sectors = fund_sectors / fund_sectors.sum()
    covered = top.groupby("sector")["weight"].sum().reindex(fund_sectors.index, fill_value=0)
    resid = (fund_sectors - covered).clip(lower=0)
    resid = resid / resid.sum() * max(0.0, 1 - top["weight"].sum()) if resid.sum() > 0 else resid
    rows = pd.DataFrame({"ticker": [f"{RESIDUAL_PREFIX}{fund}|{s}" for s in resid.index],
                         "name": f"Autres positions {fund} (non transparisées)",
                         "sector": resid.index, "weight": resid.values})
    return _clean_holdings(pd.concat([top, rows], ignore_index=True), fund)


# ---------------------------------------------------------------------------
# Moteur de transparence
# ---------------------------------------------------------------------------
@dataclass
class LookThrough:
    """holdings : {ticker_fonds: DataFrame(ticker, name, sector, weight)}
    sectors   : {ticker_titre: secteur} pour les titres détenus en direct (sinon déduit
                des compositions, sinon yfinance si fetch_missing=True)."""
    holdings: dict[str, pd.DataFrame] = field(default_factory=dict)
    sectors: dict[str, str] = field(default_factory=dict)
    fetch_missing: bool = False

    def is_fund(self, t: str) -> bool:
        return INDEX_PROXY.get(t, t) in self.holdings

    def _sector_of(self, t: str) -> str:
        if t in self.sectors:
            return normalize_sector(self.sectors[t])
        for h in self.holdings.values():
            m = h.loc[h["ticker"] == t, "sector"]
            if len(m):
                return m.iloc[0]
        if self.fetch_missing:
            import yfinance as yf
            return normalize_sector(yf.Ticker(t).info.get("sector"))
        return "Inconnu"

    def _expand(self, fund: str, w: float, depth: int, path: str, rows: list):
        h = self.holdings[INDEX_PROXY.get(fund, fund)]
        for r in h.itertuples(index=False):
            ww = w * r.weight
            if self.is_fund(r.ticker) and depth < MAX_DEPTH:      # H7
                self._expand(r.ticker, ww, depth + 1, f"{path}>{r.ticker}", rows)
            else:
                rows.append((r.ticker, r.name, r.sector, "indirect", path, ww))

    def decompose(self, portfolio: pd.Series) -> pd.DataFrame:
        """portfolio : Series ticker -> poids (ou montant ; renormalisé à 1).
        Retourne la table longue : ticker, name, sector, kind, via, weight."""
        w = portfolio.astype(float)
        if (w < 0).any():
            raise ValueError("Positions courtes non gérées (H8).")
        w = w / w.sum()
        rows = []
        for t, wt in w.items():
            if self.is_fund(t):
                self._expand(t, wt, 1, INDEX_PROXY.get(t, t), rows)
            else:
                rows.append((t, t, self._sector_of(t), "direct", "direct", wt))
        return pd.DataFrame(rows, columns=["ticker", "name", "sector", "kind", "via", "weight"])

    # ---- Sorties -----------------------------------------------------------
    def by_security(self, portfolio: pd.Series) -> pd.DataFrame:
        d = self.decompose(portfolio)
        piv = d.pivot_table(index="ticker", columns="kind", values="weight",
                            aggfunc="sum", fill_value=0.0)
        for c in ("direct", "indirect"):
            if c not in piv:
                piv[c] = 0.0
        piv["total"] = piv["direct"] + piv["indirect"]
        via = d[d.kind == "indirect"].pivot_table(index="ticker", columns="via",
                                                  values="weight", aggfunc="sum", fill_value=0.0)
        via.columns = [f"via_{c}" for c in via.columns]
        meta = d.groupby("ticker")[["name", "sector"]].first()
        names = d[d.kind == "indirect"].groupby("ticker")["name"].first()
        meta.loc[names.index, "name"] = names
        out = meta.join(piv[["direct", "indirect", "total"]]).join(via).fillna(0.0)
        return out.sort_values("total", ascending=False)

    def by_sector(self, portfolio: pd.Series) -> pd.DataFrame:
        d = self.decompose(portfolio)
        out = d.pivot_table(index="sector", columns="kind", values="weight",
                            aggfunc="sum", fill_value=0.0)
        for c in ("direct", "indirect"):
            if c not in out:
                out[c] = 0.0
        out["total"] = out["direct"] + out["indirect"]
        return out[["direct", "indirect", "total"]].sort_values("total", ascending=False)

    def active_vs(self, portfolio: pd.Series, benchmark: pd.Series, level: str = "sector") -> pd.DataFrame:
        """Exposition totale portefeuille vs benchmark (ex. pd.Series({'ACWI': 1}))."""
        f = self.by_sector if level == "sector" else self.by_security
        p, b = f(portfolio)["total"], f(benchmark)["total"]
        df = pd.concat({"portefeuille": p, "benchmark": b}, axis=1).fillna(0.0)
        df["actif"] = df["portefeuille"] - df["benchmark"]
        return df.sort_values("actif", ascending=False)

    def sector_matrix(self, tickers) -> pd.DataFrame:
        """Matrice ticker × secteur (lignes de somme 1) : 1 dans son secteur pour un titre,
        répartition sectorielle transparisée pour un fonds. À passer dans
        Constraints.sector_exposure pour que les plafonds sectoriels portent sur
        l'exposition TOTALE (ex. 30 % d'ACWI imposé : sa part tech compte dans le plafond tech)."""
        lignes = {t: self.by_sector(pd.Series({t: 1.0}))["total"] for t in tickers}
        return pd.DataFrame(lignes).T.fillna(0.0)

    def theme_exposure(self, portfolio: pd.Series, theme_map: dict[str, str]) -> pd.Series:
        """Exposition à des thèmes de bulle (ex. {'NVDA': 'IA', 'XOM': 'Pétrole'}),
        à brancher sur les expositions aux facteurs de Rémi."""
        s = self.by_security(portfolio)["total"]
        return s.groupby(s.index.map(lambda t: theme_map.get(t, "Hors thème"))).sum()

    def overlap(self, portfolio: pd.Series) -> pd.DataFrame:
        """Titres détenus à la fois en direct et via au moins un fonds (doublons)."""
        s = self.by_security(portfolio)
        return s[(s["direct"] > 0) & (s["indirect"] > 0)]


# ---------------------------------------------------------------------------
# Démo hors ligne (composition ACWI simplifiée : chiffres ILLUSTRATIFS)
# ---------------------------------------------------------------------------
def demo_holdings() -> dict[str, pd.DataFrame]:
    """Top positions ACWI/QQQ approximatives + résiduel sectoriel. Remplacer par
    load_ishares_csv(...) / load_yfinance_fund(...) en production."""
    acwi_top = pd.DataFrame({
        "ticker": ["NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "TSM", "JPM"],
        "name": ["NVIDIA", "Apple", "Microsoft", "Amazon", "Alphabet A", "Meta", "Broadcom",
                 "Tesla", "TSMC", "JPMorgan"],
        "sector": ["Information Technology"] * 3 + ["Consumer Discretionary", "Communication",
                   "Communication", "Information Technology", "Consumer Discretionary",
                   "Information Technology", "Financials"],
        "weight": [0.048, 0.042, 0.038, 0.024, 0.022, 0.016, 0.014, 0.012, 0.010, 0.009]})
    acwi_sect = pd.Series({"Information Technology": .27, "Financials": .17, "Health Care": .09,
                           "Consumer Discretionary": .10, "Communication": .085, "Industrials": .11,
                           "Consumer Staples": .055, "Energy": .035, "Materials": .035,
                           "Utilities": .026, "Real Estate": .019})
    qqq_top = pd.DataFrame({
        "ticker": ["NVDA", "AAPL", "MSFT", "AMZN", "AVGO", "META", "GOOGL", "TSLA"],
        "name": ["NVIDIA", "Apple", "Microsoft", "Amazon", "Broadcom", "Meta", "Alphabet A", "Tesla"],
        "sector": ["Information Technology"] * 3 + ["Consumer Discretionary", "Information Technology",
                   "Communication", "Communication", "Consumer Discretionary"],
        "weight": [0.095, 0.085, 0.080, 0.055, 0.050, 0.035, 0.030, 0.030]})
    qqq_sect = pd.Series({"Information Technology": .52, "Communication": .16,
                          "Consumer Discretionary": .14, "Health Care": .05, "Consumer Staples": .05,
                          "Industrials": .04, "Utilities": .015, "Materials": .01, "Energy": .005,
                          "Financials": .005, "Real Estate": .005})
    return {"ACWI": _with_residual(acwi_top, acwi_sect, "ACWI"),
            "QQQ": _with_residual(qqq_top, qqq_sect, "QQQ")}


if __name__ == "__main__":
    pd.set_option("display.width", 160, "display.float_format", "{:.2%}".format)
    lt = LookThrough(holdings=demo_holdings(),
                     sectors={"NVDA": "Technology", "TTE.PA": "Energy", "SAN.PA": "Healthcare",
                              "MC.PA": "Consumer Cyclical", "AAPL": "Technology"})
    # Portefeuille client (montants en €)
    ptf = pd.Series({"ACWI": 300_000, "QQQ": 150_000, "NVDA": 100_000, "AAPL": 50_000,
                     "TTE.PA": 120_000, "SAN.PA": 80_000, "MC.PA": 100_000})

    sec = lt.by_security(ptf)
    print("\n=== Exposition par titre (hors résiduels) ===")
    print(sec[~sec.index.str.startswith(RESIDUAL_PREFIX)].head(15))
    print("\n=== Doublons direct + indirect ===")
    print(lt.overlap(ptf)[["direct", "indirect", "total"]])
    print("\n=== Exposition sectorielle ===")
    print(lt.by_sector(ptf))
    print("\n=== Actif vs ACWI (secteurs) ===")
    print(lt.active_vs(ptf, pd.Series({"ACWI": 1.0})))
    print("\n=== Thème 'IA' (exemple) ===")
    print(lt.theme_exposure(ptf, {t: "IA" for t in ["NVDA", "MSFT", "AVGO", "TSM", "GOOGL", "META"]}))
    assert abs(sec["total"].sum() - 1) < 1e-9
