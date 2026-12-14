"""
risque_factoriel.py — Modèle de risque inspiré de Barra (étape 5, issue #7, T14)
================================================================================

Ce n'est PAS une reproduction de Barra (modèles propriétaires, régressions en coupe sur des
fondamentaux historiques de milliers de titres). On reprend ses idées principales sur notre
modèle factoriel en séries temporelles (diagnostic.py) :

1. Catalogue de facteurs construits à partir d'ETF (écart au marché) : bulles, styles, régions.
   Les ETF iShares MSCI Factor (MTUM, QUAL, USMV, VLUE) sont eux-mêmes construits sur les
   facteurs de style MSCI/Barra. Styles US mesurés contre SPY (isole le style de l'effet
   « États-Unis ») ; régions contre ACWI.

2. Covariance des facteurs réactive :
   - pondération exponentielle, demi-vie h : poids_t ∝ 0,5^((T−1−t)/h) ;
   - demi-vies distinctes : volatilités (courte, réactive) et corrélations (longue, stable),
     F = diag(σ) · R · diag(σ) ;
   - Newey-West (L retards, poids de Bartlett 1 − l/(L+1)) contre l'autocorrélation ;
   - ajustement au régime de volatilité (VRA) : z_k,t = f_k,t / σ̂_k,t−1 (prévision faite
     la veille) ; B_t² = moyenne_k z_k,t² ; λ² = moyenne pondérée (demi-vie h_vra) des B_t² ;
     F ← λ² F. λ > 1 : la volatilité réalisée dépasse la prévision (entrée en crise).

3. Risque spécifique : variance des résidus pondérée exponentiellement puis rétrécie vers la
   moyenne de son groupe (estimateur bayésien à la Barra) :
       σ̂_i = v_i σ̄_g + (1 − v_i) σ_i,   v_i = q|σ_i − σ̄_g| / (Δ_g + q|σ_i − σ̄_g|)
   σ̄_g moyenne (équipondérée) du groupe, Δ_g écart-type des σ du groupe, q = 0,1.

4. Décomposition du risque relatif (actif) : a = w − w_ref, TE² = aᵀΣa avec Σ = B F Bᵀ + D.
   Facteur k : exposition active x_k = (Bᵀa)_k, contribution c_k = x_k (F x)_k,
   identité « x-sigma-rho » : c_k / TE = x_k · σ_k · ρ_k, ρ_k = corrélation du facteur au
   rendement actif. Titre i : contribution marginale MCTR_i = (Σa)_i / TE, contribution a_i·MCTR_i.

Hypothèses : R1 rendements hebdomadaires (config.py), demi-vies en semaines ; R2 bêtas par MCO
équipondérés (la pondération ne porte que sur les risques) ; R3 VRA appliqué aux facteurs
seulement ; R4 moyennes de groupe équipondérées (Barra : pondérées par la capitalisation).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .selection_antibulle import FACTEURS_PREDEFINIS

# nom : (longs, shorts) — même format que FACTEURS_PREDEFINIS (bulles)
FACTEURS_STYLE = {
    "momentum": (["MTUM"], ["SPY"]),
    "qualite": (["QUAL"], ["SPY"]),
    "faible_vol": (["USMV"], ["SPY"]),
    "valeur": (["VLUE"], ["SPY"]),
    "taille": (["IWM"], ["SPY"]),
}
FACTEURS_REGION = {
    "europe": (["EZU"], ["ACWI"]),
    "japon": (["EWJ"], ["ACWI"]),
    "emergents": (["EEM"], ["ACWI"]),
}
CATALOGUE = {**FACTEURS_PREDEFINIS, **FACTEURS_STYLE, **FACTEURS_REGION}
FAMILLES = {**{k: "bulle" for k in FACTEURS_PREDEFINIS}, **{k: "style" for k in FACTEURS_STYLE},
            **{k: "region" for k in FACTEURS_REGION}, "MARCHE": "marche"}


@dataclass
class ParamsRisque:
    demi_vie_vol: float = 13.0          # semaines (≈ 3 mois)
    demi_vie_corr: float = 52.0         # semaines (≈ 1 an)
    newey_west: int = 2                 # retards (hebdo) ; 0 = désactivé
    vra: bool = True
    demi_vie_vra: float = 8.0           # semaines
    demi_vie_specifique: float = 26.0   # semaines
    q_retrecissement: float = 0.1       # 0 = pas de rétrécissement du risque spécifique


def poids_exponentiels(n: int, demi_vie: float) -> np.ndarray:
    w = 0.5 ** (np.arange(n)[::-1] / demi_vie)
    return w / w.sum()


def _cov_ponderee(X: np.ndarray, p: np.ndarray, newey_west: int = 0) -> np.ndarray:
    Xc = X - p @ X
    S = (Xc * p[:, None]).T @ Xc
    for lag in range(1, newey_west + 1):
        pl = p[lag:] / p[lag:].sum()
        G = (Xc[lag:] * pl[:, None]).T @ Xc[:-lag]
        S = S + (1 - lag / (newey_west + 1)) * (G + G.T)
    return (S + S.T) / 2


def covariance_ewma(X: np.ndarray, demi_vie_vol: float, demi_vie_corr: float,
                    newey_west: int = 0) -> np.ndarray:
    """Covariance (par période, non annualisée) : volatilités à demi-vie courte, corrélations à
    demi-vie longue, Newey-West optionnel."""
    n = len(X)
    Sv = _cov_ponderee(X, poids_exponentiels(n, demi_vie_vol), newey_west)
    Sc = _cov_ponderee(X, poids_exponentiels(n, demi_vie_corr), newey_west)
    sv = np.sqrt(np.clip(np.diag(Sv), 1e-18, None))
    sc = np.sqrt(np.clip(np.diag(Sc), 1e-18, None))
    R = Sc / np.outer(sc, sc)
    np.fill_diagonal(R, 1.0)
    return R * np.outer(sv, sv)


def lambda_vra(X: np.ndarray, demi_vie_vol: float, demi_vie_vra: float, n_init: int = 13) -> float:
    """Multiplicateur λ (en volatilité) de l'ajustement au régime (cf. en-tête). Prévisions de
    variance EWMA récursives, faites uniquement avec les données antérieures à chaque date."""
    n, _ = X.shape
    if n <= n_init + 2:
        return 1.0
    a = 0.5 ** (1 / demi_vie_vol)
    var = X[:n_init].var(axis=0, ddof=1)
    b2 = []
    for t in range(n_init, n):
        b2.append(np.mean(X[t] ** 2 / np.clip(var, 1e-18, None)))
        var = a * var + (1 - a) * X[t] ** 2
    b2 = np.array(b2)
    return float(np.sqrt(poids_exponentiels(len(b2), demi_vie_vra) @ b2))


def retrecir_specifique(sigma: pd.Series, groupes: pd.Series | None = None,
                        q: float = 0.1) -> pd.Series:
    """Rétrécissement bayésien des volatilités spécifiques vers la moyenne de leur groupe."""
    if q <= 0:
        return sigma
    g = (groupes.reindex(sigma.index).fillna("_") if groupes is not None
         else pd.Series("_", index=sigma.index))
    out = sigma.copy()
    for _, idx in sigma.groupby(g).groups.items():
        s = sigma[idx]
        moy = s.mean()
        delta = np.sqrt(((s - moy) ** 2).mean())
        ecart = q * (s - moy).abs()
        v = ecart / (delta + ecart) if delta > 0 else ecart * 0
        out[idx] = v * moy + (1 - v) * s
    return out


def decomposition_risque_actif(w, w_ref, modele, familles: dict | None = None) -> dict:
    """Décomposition de la tracking error de w par rapport à w_ref (cf. en-tête, point 4).
    Retour : 'facteurs' (expo_active, vol_facteur, correlation, contrib_variance, part_TE),
    'titres' (poids_actif, mctr, contrib_TE, part_TE), 'familles' (part_TE par famille),
    attrs 'TE'."""
    from .diagnostic import _aligner
    t = modele.B.index
    a = _aligner(w, t, "w") - _aligner(w_ref, t, "w_ref")
    B, F, D = modele.B, modele.F, modele.D
    x = B.T @ a
    Fx = F @ x
    c_fac = x * Fx
    c_spec = float((a**2 * D).sum())
    var = float(c_fac.sum() + c_spec)
    te = np.sqrt(max(var, 0.0))
    sig_f = np.sqrt(np.diag(F.values))
    rho = Fx / (sig_f * te) if te > 0 else Fx * 0
    fac = pd.DataFrame({"expo_active": x, "vol_facteur": sig_f, "correlation": rho,
                        "contrib_variance": c_fac})
    fac.loc["specifique"] = [np.nan, np.nan, np.nan, c_spec]
    fac["part_TE"] = fac["contrib_variance"] / var if var > 0 else 0.0
    Sa = B @ Fx + D * a                                   # Σ a avec Σ = B F Bᵀ + D
    mctr = Sa / te if te > 0 else Sa * 0
    tit = pd.DataFrame({"poids_actif": a, "mctr": mctr, "contrib_TE": a * mctr})
    tit["part_TE"] = tit["contrib_TE"] / te if te > 0 else 0.0
    tit = tit[(tit["poids_actif"].abs() > 1e-12)].sort_values("contrib_TE", ascending=False)
    fam = familles or FAMILLES
    grp = fac["part_TE"].groupby(lambda k: "specifique" if k == "specifique" else fam.get(k, "autre")).sum()
    out = {"facteurs": fac.sort_values("contrib_variance", ascending=False), "titres": tit,
           "familles": grp.sort_values(ascending=False)}
    for v in out.values():
        v.attrs["TE"] = te
    return out
