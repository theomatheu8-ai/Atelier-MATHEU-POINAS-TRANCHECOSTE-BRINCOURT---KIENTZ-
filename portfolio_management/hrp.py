"""
hrp.py — Classification hiérarchique : blocs de risque cachés et méthode E (étape 4)
===================================================================================

1. Diagnostic : `blocs_de_risque` regroupe les titres par corrélation (distance
   d_ij = √((1 − ρ_ij)/2), lien moyen) et donne, par bloc, le poids du portefeuille et sa part
   du risque (Euler). Révèle qu'un portefeuille « diversifié » sur le papier (NVDA, AVGO, SMH,
   QQQ…) n'a en fait qu'un seul bloc de risque.

2. `hrp` : Hierarchical Risk Parity (López de Prado, 2016) : classification (lien simple),
   quasi-diagonalisation (ordre des feuilles), bissection récursive où chaque moitié reçoit un
   budget inversement proportionnel à sa variance (pondérée en inverse-variance à l'intérieur).
   Pas d'inversion de Σ ni de μ : robuste hors échantillon.

3. Méthode E, `remplacement_hrp` : on garde le portefeuille du client, on réduit
   proportionnellement les lignes « bulle » d'un facteur s ∈ [0, 1], et l'argent dégagé va dans
   une poche HRP construite sur les actifs hors bulle :
        w(s) = w_hors_bulle + s · w_bulle + (1 − s) · m · w_HRP          (m = poids bulle du client)
   L'exposition e(s) = βᵀw(s) est linéaire en s : on prend le plus grand s tel que e(s) ≤ plafond
   (on vend le minimum). Les actifs exclus (Theo) détenus sont vendus entièrement.

Hypothèses : E1 actifs « bulle » = β au facteur > seuil_beta (ou liste fournie) ; E2 HRP sur Σ
annualisée (Ledoit-Wolf hebdo) ; E3 plafond w_max de la poche par écrêtage-redistribution.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import fcluster, leaves_list, linkage
from scipy.spatial.distance import squareform

from . import portfolio_opt as po


def distance_correlation(Sigma: pd.DataFrame) -> pd.DataFrame:
    sd = np.sqrt(np.diag(Sigma.values))
    rho = Sigma.values / np.outer(sd, sd)
    d = np.sqrt(np.clip((1 - rho) / 2, 0.0, None))
    np.fill_diagonal(d, 0.0)
    return pd.DataFrame(d, index=Sigma.index, columns=Sigma.index)


def _liens(Sigma: pd.DataFrame, methode: str):
    return linkage(squareform(distance_correlation(Sigma).values, checks=False), method=methode)


def _var_bloc(Sigma: pd.DataFrame, tickers) -> float:
    S = Sigma.loc[tickers, tickers].values
    ivp = 1.0 / np.diag(S)
    ivp /= ivp.sum()
    return float(ivp @ S @ ivp)


def _ecreter(w: pd.Series, w_max: float) -> pd.Series:
    if w_max * len(w) < 1 - 1e-12:
        raise ValueError(f"w_max = {w_max:.0%} × {len(w)} actifs < 100 % : relâcher w_max.")
    w = w.copy()
    for _ in range(len(w)):
        trop = w > w_max + 1e-12
        if not trop.any():
            break
        surplus = float((w[trop] - w_max).sum())
        w[trop] = w_max
        libres = w < w_max - 1e-12
        w[libres] += surplus * w[libres] / w[libres].sum()
    return w


def hrp(Sigma: pd.DataFrame, methode: str = "single", w_max: float | None = None) -> pd.Series:
    """Poids HRP (somme 1, long-only) dans l'ordre de Sigma.index."""
    t = list(Sigma.index)
    if len(t) == 1:
        return pd.Series(1.0, index=t)
    ordre = [t[i] for i in leaves_list(_liens(Sigma, methode))]
    w = pd.Series(1.0, index=ordre)
    blocs = [ordre]
    while blocs:
        suivants = []
        for b in blocs:
            if len(b) < 2:
                continue
            g, d = b[: len(b) // 2], b[len(b) // 2:]
            vg, vd = _var_bloc(Sigma, g), _var_bloc(Sigma, d)
            a = 1 - vg / (vg + vd)
            w[g] *= a
            w[d] *= 1 - a
            suivants += [g, d]
        blocs = suivants
    w = w.reindex(t)
    return _ecreter(w, w_max) if w_max is not None else w


def blocs_de_risque(Sigma: pd.DataFrame, w=None, correlation_min: float = 0.5,
                    methode: str = "average") -> tuple[pd.Series, pd.DataFrame | None]:
    """Blocs = groupes dont la corrélation (au sens du lien `methode`) dépasse correlation_min.
    Retour : (bloc de chaque ticker, résumé par bloc si w est fourni : titres, poids, part_risque)."""
    seuil = np.sqrt((1 - correlation_min) / 2)
    bloc = pd.Series(fcluster(_liens(Sigma, methode), t=seuil, criterion="distance"),
                     index=Sigma.index, name="bloc")
    if w is None:
        return bloc, None
    wv = pd.Series(po._aligner_poids(w, Sigma.index, "w"), index=Sigma.index)
    contrib = wv * (Sigma @ wv)
    var = float(contrib.sum())
    df = pd.DataFrame({"bloc": bloc, "poids": wv, "contrib": contrib})
    df = df[df["poids"] > 0]
    resume = df.groupby("bloc").agg(titres=("poids", lambda s: ", ".join(s.index)),
                                    poids=("poids", "sum"), contrib=("contrib", "sum"))
    resume["part_risque"] = resume.pop("contrib") / var
    return bloc, resume.sort_values("part_risque", ascending=False)


def remplacement_hrp(Sigma: pd.DataFrame, w_ref, betas: pd.Series, plafond: float,
                     actifs_bulle: list | None = None, seuil_beta: float = 0.5,
                     exclus=(), candidats: list | None = None, methode: str = "single",
                     w_max_poche: float | None = None) -> pd.Series:
    """Méthode E (cf. en-tête). `betas` : exposition de chaque actif au facteur de bulle."""
    t = list(Sigma.index)
    w0 = pd.Series(po._aligner_poids(w_ref, t, "w_ref"), index=t)
    b = betas.reindex(t)
    if b.isna().any():
        raise ValueError(f"β manquant pour {list(b.index[b.isna()])}.")
    bulle = set(actifs_bulle if actifs_bulle is not None else b.index[b > seuil_beta])
    vendus = set(exclus) & set(t)
    cand = [x for x in (candidats or t) if x not in bulle and x not in vendus]
    if not cand:
        raise ValueError("Aucun actif hors bulle pour construire la poche de remplacement.")
    w_hrp = hrp(Sigma.loc[cand, cand], methode, w_max_poche).reindex(t, fill_value=0.0)
    w_b = w0.where(w0.index.isin(list(bulle)), 0.0)
    w_x = w0.where(w0.index.isin(list(vendus - bulle)), 0.0)
    w_r = w0 - w_b - w_x
    m_b, m_x = float(w_b.sum()), float(w_x.sum())
    base = w_r + m_x * w_hrp                              # exclus vendus d'office

    def w_de(s):
        return base + s * w_b + (1 - s) * m_b * w_hrp

    e = lambda s: float(b @ w_de(s))                      # noqa: E731
    if e(1.0) <= plafond:
        s = 1.0
    elif e(0.0) > plafond:
        raise RuntimeError(f"remplacement_hrp : même en vendant toute la bulle ({m_b:.1%}), l'exposition "
                           f"vaut {e(0.0):+.3f} > plafond {plafond:+.3f}. Relâcher le plafond, élargir "
                           f"la liste des actifs bulle (seuil_beta) ou les candidats de la poche.")
    else:
        s = (plafond - e(0.0)) / (e(1.0) - e(0.0))
    out = w_de(s)
    out.attrs.update({"part_bulle_conservee": s, "actifs_bulle": sorted(bulle), "poche_hrp": w_hrp})
    return out
