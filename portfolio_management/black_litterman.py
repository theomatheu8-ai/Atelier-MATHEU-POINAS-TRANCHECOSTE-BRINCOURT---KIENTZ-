"""
black_litterman.py — Méthode C : Black-Litterman centré sur le portefeuille client (étape 3)
===========================================================================================

Idée : au lieu de partir de l'équilibre de marché, on part du PORTEFEUILLE DU CLIENT, supposé
optimal pour lui (optimisation inverse), puis on y ajoute des vues sur les bulles.

    π      = δ Σ w_client                                 rendements implicites (a priori)
    μ_BL   = π + τΣPᵀ (PτΣPᵀ + Ω)⁻¹ (Q − Pπ)              a posteriori (Black-Litterman 1992)
    Σ_BL   = Σ + τΣ − τΣPᵀ (PτΣPᵀ + Ω)⁻¹ PτΣ             covariance a posteriori (He-Litterman 1999)

Vue k : « le portefeuille p_k (ligne de P) rapportera Q_k par an », avec une confiance c_k ∈ [0, 1] :
    Ω_kk = (1/c_k − 1) · p_k τΣ p_kᵀ        (c = 0 → vue ignorée ; c = 1 → vue imposée : p_kᵀμ_BL = Q_k)
Vue sur une bulle : p = facteur long-short (ex. SMH − ACWI), Q < 0 si on anticipe un dégonflement.
Les vues viennent de Rémi (facteurs, stress) et de Theo (actualité) ; ici des paramètres.

Allocation : max μ_BLᵀw − δ/2 · wᵀΣw sous les contraintes de Constraints (long-only, budget…).
On garde Σ a priori dans l'allocation : sans vue (ou confiance nulle), la solution est exactement
le portefeuille du client (s'il respecte les contraintes). Plus la confiance monte, plus on s'en
écarte, dans le sens des vues. μ_BL peut aussi alimenter les optimiseurs de portfolio_opt.

Hypothèses : C1 δ = 2,5 (aversion au risque usuelle), τ = 0,05 ; C2 Σ annualisée (Ledoit-Wolf
hebdo), Q en rendement annuel ; C3 vues indépendantes (Ω diagonale).
"""
from __future__ import annotations

from dataclasses import dataclass

import cvxpy as cp
import numpy as np
import pandas as pd

from . import portfolio_opt as po
from .selection_antibulle import FACTEURS_PREDEFINIS

DELTA = 2.5
TAU = 0.05


@dataclass
class Vue:
    poids: dict              # portefeuille de la vue, ex. {"SMH": 1.0, "ACWI": -1.0}
    rendement: float         # Q : rendement annuel attendu de ce portefeuille
    confiance: float         # c ∈ [0, 1]
    libelle: str = ""


def vue_facteur(nom: str, rendement: float, confiance: float) -> Vue:
    """Vue sur un facteur de bulle prédéfini (ex. 'ia_tech' = SMH − ACWI). Les ETF du facteur
    doivent figurer dans Σ (on peut les exclure de l'investissement via Constraints.excluded)."""
    longs, shorts = FACTEURS_PREDEFINIS[nom]
    p: dict = {}
    for t in longs:
        p[t] = p.get(t, 0.0) + 1.0 / len(longs)
    for t in shorts:
        p[t] = p.get(t, 0.0) - 1.0 / len(shorts)
    return Vue(p, rendement, confiance, f"{nom} : {rendement:+.1%}/an (confiance {confiance:.0%})")


def rendements_implicites(Sigma: pd.DataFrame, w_ref, delta: float = DELTA) -> pd.Series:
    w = pd.Series(po._aligner_poids(w_ref, Sigma.index, "w_ref"), index=Sigma.index)
    return delta * (Sigma @ w)


def black_litterman(Sigma: pd.DataFrame, w_ref, vues: list[Vue] | None = None,
                    delta: float = DELTA, tau: float = TAU) -> dict:
    """Retour : pi, mu (a posteriori), Sigma (a posteriori), P, Q, Omega."""
    t = list(Sigma.index)
    S = Sigma.values
    pi = rendements_implicites(Sigma, w_ref, delta)
    vues = [v for v in (vues or []) if v.confiance > 0]
    if not vues:
        return {"pi": pi, "mu": pi.copy(), "Sigma": Sigma * (1 + tau),
                "P": pd.DataFrame(columns=t), "Q": pd.Series(dtype=float), "Omega": pd.DataFrame()}
    for v in vues:
        if not 0 < v.confiance <= 1:
            raise ValueError(f"Confiance hors [0, 1] pour la vue {v.libelle or v.poids}.")
    P = np.vstack([po._aligner_poids(v.poids, t, f"vue {v.libelle or v.poids}") for v in vues])
    Q = np.array([v.rendement for v in vues])
    tS = tau * S
    var_vues = np.einsum("ij,jk,ik->i", P, tS, P)
    conf = np.array([v.confiance for v in vues])
    Omega = np.diag((1.0 / conf - 1.0) * var_vues)
    M = P @ tS @ P.T + Omega
    K = np.linalg.solve(M, P @ tS).T                     # τΣPᵀ M⁻¹  (M symétrique)
    mu = pi.values + K @ (Q - P @ pi.values)
    S_post = S + tS - K @ P @ tS
    noms = [v.libelle or f"vue_{k}" for k, v in enumerate(vues)]
    return {"pi": pi, "mu": pd.Series(mu, index=t),
            "Sigma": pd.DataFrame((S_post + S_post.T) / 2, index=t, columns=t),
            "P": pd.DataFrame(P, index=noms, columns=t), "Q": pd.Series(Q, index=noms),
            "Omega": pd.DataFrame(Omega, index=noms, columns=noms)}


def optimiser_bl(mu_bl: pd.Series, Sigma: pd.DataFrame, c: po.Constraints,
                 delta: float = DELTA, w_ref=None) -> pd.Series:
    """max μ_BLᵀw − δ/2 wᵀΣw sous les contraintes de `c` (Σ = covariance a priori, cf. en-tête).
    Avec w_ref (π = δΣw_ref), forme centrée équivalente et bien conditionnée :
        min δ/2 (w − w_ref)ᵀΣ(w − w_ref) − (μ_BL − π)ᵀw
    → sans vue, la solution est w_ref exactement (pas de résidu numérique)."""
    t = list(Sigma.index)
    w = cp.Variable(len(t))
    S = cp.psd_wrap(Sigma.values)
    echelle = 1.0 / float(np.mean(np.diag(Sigma.values)))
    if w_ref is not None:
        w0 = po._aligner_poids(w_ref, t, "w_ref")
        ecart = mu_bl.reindex(t).values - delta * Sigma.values @ w0
        obj = echelle * (delta / 2 * cp.quad_form(w - w0, S) - ecart @ w)
    else:
        obj = echelle * (delta / 2 * cp.quad_form(w, S) - mu_bl.reindex(t).values @ w)
    prob = cp.Problem(cp.Minimize(obj), po._cvx_constraints(w, 1, c, t, mu_bl.reindex(t)))
    prob.solve(solver=cp.CLARABEL, **po.PRECISION_CLARABEL)
    po._check(prob, "black_litterman")
    return po._clean(w.value, t, c)


def allocation_black_litterman(Sigma: pd.DataFrame, c: po.Constraints, w_ref, vues: list[Vue] | None,
                               delta: float = DELTA, tau: float = TAU) -> tuple[pd.Series, dict]:
    """Chaîne complète : a posteriori puis allocation. Retourne (poids, sortie de black_litterman)."""
    bl = black_litterman(Sigma, w_ref, vues, delta, tau)
    return optimiser_bl(bl["mu"], Sigma, c, delta, w_ref), bl
