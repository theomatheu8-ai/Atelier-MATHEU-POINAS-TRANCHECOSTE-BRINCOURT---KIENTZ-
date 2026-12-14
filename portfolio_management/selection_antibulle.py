"""
selection_antibulle.py — Personne 2 (Portfolio Management), v0.1

Classe les titres de l'univers filtré selon leur capacité à protéger contre un
facteur de bulle sectorielle ET à compléter le portefeuille initial du client.

HYPOTHÈSES (v0.1, à valider en groupe)
  H1  Données : prix de clôture ajustés (dividendes + splits) Yahoo Finance, en USD
      tels que cotés (pas de conversion de change).
  H2  Fréquence : rendements simples HEBDOMADAIRES (vendredi) par défaut, pour
      limiter les décalages de fuseaux horaires entre places de cotation.
      Convention commune à tout le module : voir config.py (FREQ_ESTIMATION) ;
      l'optimiseur (bubble_exposure, μ, Σ) utilise la même.
  H3  Facteur de bulle = rendement long-short « secteur bulle − marché »
      (ex. IA/tech : SMH − ACWI ; pétrole : XLE − ACWI). Si Rémi fournit son
      propre facteur (pd.Series de rendements), il remplace ce proxy.
  H4  Bêta bulle estimé par MCO bi-factoriel : r_i = a + b_m·ACWI + b_b·BULLE + e.
      On garde le signe : un bêta négatif est une couverture, donc préféré.
  H5  Dépendance de queue inférieure empirique (copule empirique, rangs) au seuil
      q = 10 % : λ_L = P(U_i ≤ q | U_F ≤ q). λ_L ≈ q si indépendance.
  H6  Score composite = moyenne pondérée de rangs centiles (0 = meilleur), donc
      robuste aux échelles et aux valeurs extrêmes. Poids modifiables.
  H7  Fiscalité, frais et change ignorés à ce stade.

INTERFACES
  Entrées
    prix         : pd.DataFrame (dates × tickers) de prix ajustés  [Eleonore]
    univers      : pd.DataFrame index=ticker, colonnes ['exclu' (bool),
                   'secteur' (str, optionnel)]                     [Theo]
    facteur_bulle: pd.Series de rendements, même fréquence          [Rémi] (optionnel)
    ptf_initial  : dict {ticker: poids}, somme = 1                  [client]
  Sortie
    pd.DataFrame index=ticker, trié par score, colonnes :
      beta_bulle, t_beta_bulle, beta_marche, corr_bulle, lambda_bulle,
      stress_ret, corr_ptf, lambda_ptf, n_obs, score, rang, retenu, deja_detenu
    → beta_bulle sert directement à la contrainte β_bulleᵀ w ≤ seuil de l'optimiseur.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import FREQ_ESTIMATION, Q_QUEUE

# --------------------------------------------------------------------------- #
# Paramètres
# --------------------------------------------------------------------------- #
FACTEURS_PREDEFINIS = {
    # nom : (tickers long, tickers short)
    "ia_tech": (["SMH"], ["ACWI"]),   # semi-conducteurs vs monde
    "tech": (["QQQ"], ["ACWI"]),
    "petrole": (["XLE"], ["ACWI"]),
}


@dataclass
class ParamsSelection:
    frequence: str = FREQ_ESTIMATION  # convention commune (config.py) ; "D" pour quotidien
    q_queue: float = Q_QUEUE          # seuil de queue (H5)
    min_obs: int = 156                # 3 ans hebdo minimum
    n_retenus: int = 15               # taille de la short-list
    beta_bulle_max: float | None = None   # filtre dur optionnel
    poids_score: dict = field(default_factory=lambda: {
        "beta_bulle": 0.30,    # plus bas = mieux (signé)
        "lambda_bulle": 0.25,  # plus bas = mieux
        "stress_ret": 0.15,    # plus haut = mieux
        "corr_ptf": 0.15,      # plus bas = mieux (complémentarité)
        "lambda_ptf": 0.15,    # plus bas = mieux
    })


# --------------------------------------------------------------------------- #
# Données
# --------------------------------------------------------------------------- #
def charger_prix(tickers, debut="2015-01-01", fin=None) -> pd.DataFrame:
    """Prix de clôture ajustés via yfinance (remplaçable par le flux d'Eleonore)."""
    import yfinance as yf
    px = yf.download(sorted(set(tickers)), start=debut, end=fin,
                     auto_adjust=True, progress=False)["Close"]
    if isinstance(px, pd.Series):
        px = px.to_frame(tickers[0])
    return px.dropna(how="all")


def rendements(prix: pd.DataFrame, frequence: str = FREQ_ESTIMATION) -> pd.DataFrame:
    """Rendements simples ; trous courts comblés (≤ 5 jours) avant rééchantillonnage."""
    px = prix.sort_index().ffill(limit=5)
    if frequence != "D":
        px = px.resample(frequence).last()
    return px.pct_change(fill_method=None).iloc[1:]


def composer_rendements(rets: pd.DataFrame | pd.Series, frequence: str = FREQ_ESTIMATION):
    """Conversion explicite de rendements simples quotidiens vers `frequence` :
    r_semaine = Π(1 + r_jour) − 1 (somme des log-rendements). Une période sans aucune
    observation reste NaN."""
    if frequence == "D":
        return rets
    return np.expm1(np.log1p(rets).resample(frequence).sum(min_count=1))


def construire_facteur(rets: pd.DataFrame, longs, shorts) -> pd.Series:
    """Facteur long-short équipondéré : moyenne(longs) − moyenne(shorts)."""
    f = rets[longs].mean(axis=1) - rets[shorts].mean(axis=1)
    return f.rename("BULLE")


# --------------------------------------------------------------------------- #
# Mesures
# --------------------------------------------------------------------------- #
def _ols_beta(y: np.ndarray, X: np.ndarray):
    """MCO avec constante ; renvoie coefficients (hors constante) et t-stats."""
    Xc = np.column_stack([np.ones(len(X)), X])
    coef, *_ = np.linalg.lstsq(Xc, y, rcond=None)
    resid = y - Xc @ coef
    dof = max(len(y) - Xc.shape[1], 1)
    s2 = resid @ resid / dof
    cov = s2 * np.linalg.pinv(Xc.T @ Xc)
    t = coef / np.sqrt(np.diag(cov))
    return coef[1:], t[1:]


def dependance_queue_inf(x: pd.Series, y: pd.Series, q: float = 0.10) -> float:
    """λ_L empirique = P(F_x(x) ≤ q | F_y(y) ≤ q) via pseudo-observations."""
    d = pd.concat([x, y], axis=1).dropna()
    if len(d) < 20:
        return np.nan
    u = d.iloc[:, 0].rank(pct=True).to_numpy()
    v = d.iloc[:, 1].rank(pct=True).to_numpy()
    cond = v <= q
    return float(np.mean(u[cond] <= q)) if cond.any() else np.nan


def rendement_en_stress(x: pd.Series, f: pd.Series, q: float = 0.10) -> float:
    """Rendement moyen du titre quand le facteur est dans ses q % pires périodes."""
    d = pd.concat([x, f], axis=1).dropna()
    seuil = d.iloc[:, 1].quantile(q)
    return float(d.loc[d.iloc[:, 1] <= seuil].iloc[:, 0].mean())


def rendements_portefeuille(rets: pd.DataFrame, poids: dict) -> pd.Series:
    """Rendement du portefeuille initial (rééquilibré à chaque période, H : poids constants)."""
    w = pd.Series(poids, dtype=float)
    manquants = set(w.index) - set(rets.columns)
    if manquants:
        raise KeyError(f"Prix manquants pour le portefeuille initial : {sorted(manquants)}")
    r = rets[w.index]
    # renormalise les poids sur les titres disponibles à chaque date
    dispo = r.notna()
    w_t = dispo.mul(w, axis=1)
    w_t = w_t.div(w_t.sum(axis=1), axis=0)
    return (r.fillna(0) * w_t).sum(axis=1).rename("PTF")


def mesurer_titres(rets: pd.DataFrame, facteur: pd.Series, marche: pd.Series,
                   ptf: pd.Series | None, params: ParamsSelection) -> pd.DataFrame:
    q = params.q_queue
    lignes = {}
    for tk in rets.columns:
        d = pd.concat([rets[tk], marche.rename("MKT"), facteur.rename("BULLE")],
                      axis=1).dropna()
        n = len(d)
        if n < params.min_obs:
            lignes[tk] = {"n_obs": n}
            continue
        (b_m, b_b), (_, t_b) = _ols_beta(d[tk].to_numpy(), d[["MKT", "BULLE"]].to_numpy())
        ligne = {
            "beta_bulle": b_b, "t_beta_bulle": t_b, "beta_marche": b_m,
            "corr_bulle": d[tk].corr(d["BULLE"]),
            "lambda_bulle": dependance_queue_inf(d[tk], d["BULLE"], q),
            "stress_ret": rendement_en_stress(d[tk], d["BULLE"], q),
            "n_obs": n,
        }
        if ptf is not None:
            ligne["corr_ptf"] = rets[tk].corr(ptf)
            ligne["lambda_ptf"] = dependance_queue_inf(rets[tk], ptf, q)
        lignes[tk] = ligne
    return pd.DataFrame.from_dict(lignes, orient="index")


def scorer(mesures: pd.DataFrame, params: ParamsSelection) -> pd.Series:
    """Score = Σ poids × rang centile (0 = meilleur). Critères absents ignorés."""
    sens = {"beta_bulle": True, "lambda_bulle": True, "stress_ret": False,
            "corr_ptf": True, "lambda_ptf": True}   # True = plus bas est mieux
    total, poids_tot = 0.0, 0.0
    for crit, w in params.poids_score.items():
        if crit not in mesures or mesures[crit].isna().all():
            continue
        r = mesures[crit].rank(pct=True, ascending=sens[crit])
        total = total + w * r
        poids_tot += w
    return (total / poids_tot).rename("score")


# --------------------------------------------------------------------------- #
# Point d'entrée
# --------------------------------------------------------------------------- #
def selectionner(prix: pd.DataFrame, univers: pd.DataFrame, ptf_initial: dict,
                 facteur_bulle: pd.Series | str = "ia_tech", marche: str = "ACWI",
                 params: ParamsSelection | None = None) -> pd.DataFrame:
    """
    Classe les titres non exclus de `univers` ; renvoie le tableau trié (meilleur en haut).
    `facteur_bulle` : nom d'un facteur prédéfini ou pd.Series de rendements (Rémi).
    """
    params = params or ParamsSelection()
    rets = rendements(prix, params.frequence)

    if isinstance(facteur_bulle, str):
        longs, shorts = FACTEURS_PREDEFINIS[facteur_bulle]
        f = construire_facteur(rets, longs, shorts)
    else:
        f = facteur_bulle.rename("BULLE")
    mkt = rets[marche]

    ptf = rendements_portefeuille(rets, ptf_initial) if ptf_initial else None

    candidats = [t for t in univers.index[~univers["exclu"].astype(bool)]
                 if t in rets.columns]
    hors_prix = set(univers.index[~univers["exclu"].astype(bool)]) - set(candidats)

    m = mesurer_titres(rets[candidats], f, mkt, ptf, params)
    valides = m["beta_bulle"].notna() if "beta_bulle" in m else pd.Series(False, m.index)
    if params.beta_bulle_max is not None:
        valides &= m["beta_bulle"] <= params.beta_bulle_max

    m["score"] = np.nan
    m.loc[valides, "score"] = scorer(m.loc[valides], params)
    m = m.sort_values("score", na_position="last")
    m["rang"] = m["score"].rank(method="first")
    m["retenu"] = m["rang"] <= params.n_retenus
    m["deja_detenu"] = m.index.isin(list(ptf_initial or {}))
    if "secteur" in univers:
        m.insert(0, "secteur", univers["secteur"].reindex(m.index))
    m.attrs.update({
        "hors_prix": sorted(hors_prix),
        "historique_insuffisant": sorted(m.index[m["beta_bulle"].isna()]) if "beta_bulle" in m else [],
        "beta_bulle_ptf_initial": (_ols_beta(*_aligner(ptf, mkt, f))[0][1]
                                   if ptf is not None else np.nan),
        "params": params,
    })
    return m


def _aligner(ptf, mkt, f):
    d = pd.concat([ptf, mkt, f], axis=1).dropna()
    return d.iloc[:, 0].to_numpy(), d.iloc[:, 1:].to_numpy()


if __name__ == "__main__":
    # Exemple : portefeuille client chargé en tech/IA, recherche de compléments.
    univ_tickers = ["NVDA", "MSFT", "AAPL", "AMD", "XOM", "CVX", "JNJ", "PG", "KO",
                    "PEP", "WMT", "UNH", "NEE", "DUK", "BRK-B", "JPM", "MCD",
                    "GLD", "TLT", "IEF", "XLU", "XLP", "XLV", "VNQ", "NEM"]
    ptf = {"NVDA": 0.25, "MSFT": 0.20, "AAPL": 0.15, "ACWI": 0.40}
    prix = charger_prix(univ_tickers + ["ACWI", "SMH"] + list(ptf), debut="2015-01-01")
    univers = pd.DataFrame({"exclu": False}, index=univ_tickers)
    univers.loc[["NVDA", "AMD"], "exclu"] = True   # ex. sortie de l'algo de Theo
    res = selectionner(prix, univers, ptf, facteur_bulle="ia_tech")
    pd.set_option("display.width", 200)
    print(res.round(3))
    print("β bulle du portefeuille initial :", round(res.attrs["beta_bulle_ptf_initial"], 3))
