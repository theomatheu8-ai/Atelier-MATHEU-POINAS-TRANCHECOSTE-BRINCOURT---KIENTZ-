"""
stress.py — Scénarios de stress d'éclatement de bulle (étape 4 : diagnostic et méthode D)
=========================================================================================

Deux familles de chocs (matrice scénarios × actifs de rendements cumulés) :
  - HISTORIQUES : rendement cumulé de chaque actif sur un épisode passé (EPISODES) ;
  - HYPOTHÉTIQUES : chocs sur les facteurs (ex. {"ia_tech": -0.40, "MARCHE": -0.15}) traduits
    en chocs par actif via le modèle factoriel : r_i = Σ_k B_ik f_k (part spécifique nulle).
    C'est le format naturel des stress tests de Rémi.
Un actif sans historique sur un épisode peut être complété par ses β × chocs des facteurs de
l'épisode (`completer_chocs`).

Utilisation : `pertes_stress(w, chocs)` pour le diagnostic ; `chocs` + `perte_max` dans
portfolio_opt.min_tracking_error pour la méthode D.

Hypothèses : S1 bornes d'épisodes = pic et creux approximatifs de l'indice le plus touché,
à ajuster en groupe ; S2 un épisode n'est utilisé dans le backtest qu'une fois terminé (prix
passés uniquement) ; S3 choix des épisodes fait aujourd'hui (biais de sélection assumé,
documenté) ; S4 pertes positives = pertes.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

EPISODES = {
    "bulle_internet_2000": ("2000-03-24", "2002-10-09"),
    "crise_financiere_2008": ("2007-10-09", "2009-03-09"),
    "petrole_2014": ("2014-06-20", "2016-02-11"),
    "covid_2020": ("2020-02-19", "2020-03-23"),
    "semis_taux_2022": ("2021-12-27", "2022-10-14"),
}


@dataclass
class ParamsStress:
    episodes: dict | None = field(default_factory=lambda: dict(EPISODES))
    chocs_facteurs: dict = field(default_factory=dict)   # nom -> {facteur: choc}
    perte_max: float | None = None                       # perte maximale tolérée par scénario
    cvar_max: float | None = None                        # CVaR quotidienne maximale (perte)


def chocs_historiques(prix: pd.DataFrame, episodes: dict | None = None,
                      tolerance_jours: int = 5) -> pd.DataFrame:
    """Rendement cumulé de chaque actif sur chaque épisode TERMINÉ dans `prix`.
    NaN si l'actif n'a pas de prix à moins de `tolerance_jours` du début ou de la fin."""
    episodes = EPISODES if episodes is None else episodes
    px = prix.sort_index()
    lignes = {}
    for nom, (debut, fin) in episodes.items():
        debut, fin = pd.Timestamp(debut), pd.Timestamp(fin)
        tol = pd.Timedelta(days=tolerance_jours)
        p0, p1 = px.loc[debut - tol:debut], px.loc[fin - tol:fin]
        if len(px) == 0 or fin > px.index[-1] or p0.empty or p1.empty:
            continue                                     # épisode non terminé ou hors historique
        lignes[nom] = p1.ffill().iloc[-1] / p0.ffill().iloc[-1] - 1
    return pd.DataFrame(lignes).T.reindex(columns=prix.columns)


def choc_factoriel(chocs_facteurs: dict, modele) -> pd.Series:
    """Chocs par actif = B · f pour des chocs de facteurs (facteurs absents : choc nul)."""
    inconnus = set(chocs_facteurs) - set(modele.B.columns)
    if inconnus:
        raise KeyError(f"Facteurs inconnus du modèle : {sorted(inconnus)} ; connus : {list(modele.B.columns)}")
    f = pd.Series(chocs_facteurs, dtype=float).reindex(modele.B.columns, fill_value=0.0)
    return modele.B @ f


def chocs_hypothetiques(scenarios: dict, modele) -> pd.DataFrame:
    """{nom: {facteur: choc}} -> DataFrame scénarios × actifs."""
    return pd.DataFrame({n: choc_factoriel(c, modele) for n, c in scenarios.items()}).T


def completer_chocs(chocs: pd.DataFrame, modele, chocs_facteurs: pd.DataFrame) -> pd.DataFrame:
    """Remplace les NaN d'un épisode par B · (chocs des facteurs sur l'épisode)."""
    out = chocs.copy()
    for ep in out.index:
        manq = out.columns[out.loc[ep].isna()]
        if len(manq) == 0 or ep not in chocs_facteurs.index:
            continue
        f = chocs_facteurs.loc[ep].reindex(modele.B.columns)
        if f.isna().any():
            continue
        dispo = [t for t in manq if t in modele.B.index]
        out.loc[ep, dispo] = (modele.B.loc[dispo] @ f).values
    return out


def chocs_facteurs_historiques(prix: pd.DataFrame, episodes: dict | None = None,
                               bulles=("ia_tech", "tech", "petrole"), marche: str = "ACWI") -> pd.DataFrame:
    """Chocs cumulés des facteurs sur chaque épisode (MARCHE + long-short des bulles)."""
    from .diagnostic import MARCHE
    from .selection_antibulle import FACTEURS_PREDEFINIS
    c = chocs_historiques(prix, episodes)
    out = pd.DataFrame(index=c.index)
    out[MARCHE] = c.get(marche)
    for b in bulles:
        longs, shorts = FACTEURS_PREDEFINIS[b]
        out[b] = c.reindex(columns=longs).mean(axis=1, skipna=False) - \
            c.reindex(columns=shorts).mean(axis=1, skipna=False)
    return out


def construire_chocs(prix_passe: pd.DataFrame, tickers, params: ParamsStress, modele=None) -> pd.DataFrame:
    """Matrice de chocs pour la méthode D à une date : épisodes terminés (complétés par le modèle
    si possible) + scénarios hypothétiques. Les épisodes encore incomplets sont écartés avec un
    avertissement."""
    tickers = list(tickers)
    blocs = []
    if params.episodes:
        h = chocs_historiques(prix_passe, params.episodes)
        if modele is not None and len(h):
            bulles = [c for c in modele.B.columns if c != "MARCHE"]
            fh = chocs_facteurs_historiques(prix_passe, params.episodes, bulles)
            h = completer_chocs(h, modele, fh)
        h = h.reindex(columns=tickers)
        incomplets = list(h.index[h.isna().any(axis=1)])
        if incomplets:
            warnings.warn(f"Épisodes de stress écartés (actifs sans prix ni β) : {incomplets}")
        blocs.append(h.dropna())
    if params.chocs_facteurs:
        if modele is None:
            raise ValueError("Chocs hypothétiques sur facteurs : modèle factoriel requis.")
        blocs.append(chocs_hypothetiques(params.chocs_facteurs, modele).reindex(columns=tickers))
    return pd.concat(blocs) if blocs else pd.DataFrame(columns=tickers)


def pertes_stress(w, chocs: pd.DataFrame) -> pd.Series:
    """Perte du portefeuille dans chaque scénario (positive = perte). NaN si un actif détenu
    n'a pas de choc dans le scénario."""
    wv = pd.Series(w, dtype=float)
    wv = wv[wv != 0]
    absents = sorted(set(wv.index) - set(chocs.columns))
    if absents:
        raise KeyError(f"Actifs détenus absents de la matrice de chocs : {absents}")
    C = chocs[wv.index]
    pertes = -(C.fillna(0.0) @ wv)
    pertes[C.isna().any(axis=1)] = np.nan
    return pertes.rename("perte")
