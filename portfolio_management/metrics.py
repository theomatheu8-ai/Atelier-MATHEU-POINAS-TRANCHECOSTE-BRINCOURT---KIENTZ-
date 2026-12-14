"""
metrics.py — Indicateurs de performance d'un backtest (Personne 2)

Calculés sur des valeurs liquidatives QUOTIDIENNES hors échantillon (sortie de backtest.py).
Hypothèses : rendements simples, 252 jours par an, rf constant (config.RF_ANNUEL),
VaR / ES historiques quotidiennes à 95 %, exprimées en perte positive.
Version minimale ; la liste complète (Sortino, Calmar, tracking error…) relève de T7.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import ALPHA_CVAR, PERIODES_PAR_AN, RF_ANNUEL

J = PERIODES_PAR_AN["D"]


def drawdown(nav: pd.Series) -> pd.Series:
    return nav / nav.cummax() - 1


def resume(nav: pd.Series, rf: float = RF_ANNUEL, alpha: float = ALPHA_CVAR) -> pd.Series:
    """Rendement et volatilité annualisés, Sharpe, max drawdown, VaR / ES quotidiennes."""
    r = nav.pct_change().dropna()
    annees = len(r) / J
    rend = (nav.iloc[-1] / nav.iloc[0]) ** (1 / annees) - 1 if annees > 0 else np.nan
    vol = r.std() * np.sqrt(J)
    perte = -r
    var = perte.quantile(alpha)
    return pd.Series({
        "rendement_annualise": rend,
        "volatilite_annualisee": vol,
        "sharpe": (rend - rf) / vol if vol > 0 else np.nan,
        "max_drawdown": drawdown(nav).min(),
        f"VaR{alpha:.0%}_jour": var,
        f"ES{alpha:.0%}_jour": perte[perte >= var].mean(),
    })
