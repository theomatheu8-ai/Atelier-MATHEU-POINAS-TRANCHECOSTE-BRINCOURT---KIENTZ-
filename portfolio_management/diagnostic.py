"""
diagnostic.py — Détection d'une sur-exposition à une bulle (Personne 2, étape 1)
==============================================================================

Question : quelle part du risque du portefeuille client vient d'un facteur de bulle,
et est-ce plus que le seuil toléré (ou que le marché) ?

Modèle de risque factoriel
--------------------------
    r_i = a_i + Σ_k B_ik f_k + e_i        (MCO, rendements hebdomadaires, config.py)
    Σ_modèle = B F Bᵀ + D                 F = Cov(f) annualisée, D = diag(Var(e_i)) annualisée

Facteurs par défaut : MARCHE (ACWI) + les facteurs de bulle long-short de
selection_antibulle.FACTEURS_PREDEFINIS (ia_tech = SMH − ACWI, tech = QQQ − ACWI,
petrole = XLE − ACWI). Rémi peut fournir les siens (DataFrame de rendements hebdo).

Décomposition du risque (Euler)
-------------------------------
Exposition du portefeuille : b = Bᵀw. Variance : σ² = bᵀFb + Σ w_i² D_i.
Contribution du facteur k : c_k = b_k (F b)_k ; contribution spécifique : Σ w_i² D_i.
Σ_k c_k + spécifique = σ² ; part_risque_k = c_k / σ². Une part peut être négative
(facteur qui diversifie) ; les facteurs corrélés (ia_tech et tech) se partagent le risque.

Hypothèses
----------
D1  Régressions sur les dates communes à tous les actifs et facteurs (cas complets).
D2  Un ETF est traité comme un titre : par linéarité, son β est celui de sa composition.
D3  Résidus non corrélés entre titres (D diagonale) : la part spécifique est sous-estimée
    pour des titres très proches (ex. GOOG / GOOGL) ; la transparence ETF le complète.
D4  Seuils d'alerte = paramètres de politique de risque, pas des valeurs statistiques.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import FREQ_ESTIMATION, periodes_par_an
from .risque_factoriel import (CATALOGUE, ParamsRisque, covariance_ewma, lambda_vra,
                               poids_exponentiels, retrecir_specifique)
from .selection_antibulle import composer_rendements

MARCHE = "MARCHE"


def construire_facteurs(rets_quotidiens: pd.DataFrame, bulles=("ia_tech", "tech", "petrole"),
                        marche: str = "ACWI", frequence: str = FREQ_ESTIMATION) -> pd.DataFrame:
    """Facteurs à `frequence` : MARCHE + un facteur long-short par nom de `bulles`, pris dans
    risque_factoriel.CATALOGUE (bulles, styles, régions ; ex. ("ia_tech", "momentum", "europe")).
    Les rendements des ETF sont d'abord composés à la fréquence cible, puis différenciés."""
    inconnus = sorted(set(bulles) - set(CATALOGUE))
    if inconnus:
        raise KeyError(f"Facteurs inconnus : {inconnus} ; catalogue : {sorted(CATALOGUE)}")
    besoins = {marche} | {t for b in bulles for g in CATALOGUE[b] for t in g}
    manquants = sorted(besoins - set(rets_quotidiens.columns))
    if manquants:
        raise KeyError(f"Prix manquants pour construire les facteurs : {manquants}")
    R = composer_rendements(rets_quotidiens[sorted(besoins)], frequence)
    out = {MARCHE: R[marche]}
    for b in bulles:
        longs, shorts = CATALOGUE[b]
        out[b] = R[longs].mean(axis=1) - R[shorts].mean(axis=1)
    return pd.DataFrame(out).dropna()


@dataclass
class ModeleFactoriel:
    B: pd.DataFrame          # actifs × facteurs (expositions)
    F: pd.DataFrame          # facteurs × facteurs (covariance annualisée)
    D: pd.Series             # variance spécifique annualisée par actif
    r2: pd.Series            # R² de chaque régression
    n_obs: int
    infos: dict | None = None  # paramètres de risque, λ du VRA…

    def sigma(self) -> pd.DataFrame:
        """Covariance implicite du modèle B F Bᵀ + D (annualisée)."""
        S = self.B @ self.F @ self.B.T + np.diag(self.D.values)
        return pd.DataFrame(S.values, index=self.B.index, columns=self.B.index)


def modele_factoriel(rets: pd.DataFrame, facteurs: pd.DataFrame,
                     frequence: str = FREQ_ESTIMATION, min_obs: int = 52,
                     risque: ParamsRisque | None = None,
                     groupes_specifiques: pd.Series | None = None) -> ModeleFactoriel:
    """Estime B par MCO, puis F et D. `rets` et `facteurs` à la MÊME fréquence (`frequence`).
    risque = None : covariances d'échantillon (poids égaux). risque = ParamsRisque() : version
    inspirée de Barra (risque_factoriel.py) : F pondérée exponentiellement + Newey-West + VRA,
    D pondérée exponentiellement puis rétrécie vers la moyenne de `groupes_specifiques`
    (ticker -> groupe, ex. secteur ou bloc de risque ; défaut : un seul groupe)."""
    d = pd.concat([rets, facteurs.add_prefix("__f_")], axis=1).dropna()
    if len(d) < min_obs:
        raise ValueError(f"{len(d)} observations communes < min_obs = {min_obs} : historique trop "
                         f"court ou actif récent (retirer l'actif ou raccourcir la fenêtre).")
    Y = d[rets.columns].to_numpy()
    Fx = d[[f"__f_{c}" for c in facteurs.columns]].to_numpy()
    X = np.column_stack([np.ones(len(d)), Fx])
    coef, *_ = np.linalg.lstsq(X, Y, rcond=None)
    resid = Y - X @ coef
    k = Fx.shape[1]
    per = periodes_par_an(frequence)
    var_res = resid.var(axis=0, ddof=k + 1)
    infos = {"risque": risque}
    if risque is None:
        F = np.cov(Fx, rowvar=False, ddof=1).reshape(k, k)
        D = var_res
    else:
        F = covariance_ewma(Fx, risque.demi_vie_vol, risque.demi_vie_corr, risque.newey_west)
        lam = lambda_vra(Fx, risque.demi_vie_vol, risque.demi_vie_vra) if risque.vra else 1.0
        F = F * lam**2
        infos["lambda_vra"] = lam
        p = poids_exponentiels(len(resid), risque.demi_vie_specifique)
        D = p @ (resid - p @ resid) ** 2
    D = pd.Series(D * per, index=rets.columns)
    if risque is not None and risque.q_retrecissement > 0:
        D = retrecir_specifique(np.sqrt(D), groupes_specifiques, risque.q_retrecissement) ** 2
    return ModeleFactoriel(
        B=pd.DataFrame(coef[1:].T, index=rets.columns, columns=facteurs.columns),
        F=pd.DataFrame(F * per, index=facteurs.columns, columns=facteurs.columns),
        D=D,
        r2=pd.Series(1 - var_res / Y.var(axis=0, ddof=1), index=rets.columns),
        n_obs=len(d), infos=infos,
    )


def _aligner(w, index, nom="poids") -> pd.Series:
    w = pd.Series(w, dtype=float)
    absents = sorted(set(w.index[w != 0]) - set(index))
    if absents:
        raise KeyError(f"{nom} : actifs absents du modèle factoriel (pas de prix ?) : {absents}")
    return w.reindex(index, fill_value=0.0)


def decomposition_risque(w, modele: ModeleFactoriel) -> pd.DataFrame:
    """Lignes = facteurs + 'specifique' ; colonnes exposition, contrib_variance, part_risque.
    attrs['volatilite'] = volatilité annualisée du modèle."""
    wv = _aligner(w, modele.B.index)
    b = modele.B.T @ wv
    Fb = modele.F @ b
    contrib = b * Fb
    spec = float((wv**2 * modele.D).sum())
    var = float(contrib.sum() + spec)
    out = pd.DataFrame({"exposition": b, "contrib_variance": contrib})
    out.loc["specifique"] = [np.nan, spec]
    out["part_risque"] = out["contrib_variance"] / var
    out.attrs["volatilite"] = np.sqrt(var)
    return out


def diagnostic(w, modele: ModeleFactoriel, bulles=None, seuil_part: float = 0.15,
               w_reference=None, seuil_ecart_expo: float | None = 0.10) -> pd.DataFrame:
    """Une ligne par facteur de bulle. Alerte si :
      - part du risque du portefeuille due au facteur > seuil_part, ou
      - exposition − exposition de la référence (ex. {'ACWI': 1}) > seuil_ecart_expo.
    Colonnes : exposition, part_risque, [exposition_ref, part_risque_ref, ecart_expo],
    alerte, motif."""
    bulles = list(bulles) if bulles is not None else [c for c in modele.B.columns if c != MARCHE]
    dp = decomposition_risque(w, modele)
    out = dp.loc[bulles, ["exposition", "part_risque"]].copy()
    if w_reference is not None:
        dr = decomposition_risque(w_reference, modele)
        out["exposition_ref"] = dr.loc[bulles, "exposition"]
        out["part_risque_ref"] = dr.loc[bulles, "part_risque"]
        out["ecart_expo"] = out["exposition"] - out["exposition_ref"]
    motifs = []
    for f, r in out.iterrows():
        m = []
        if r["part_risque"] > seuil_part:
            m.append(f"{r['part_risque']:.0%} du risque > seuil {seuil_part:.0%}")
        if w_reference is not None and seuil_ecart_expo is not None and r["ecart_expo"] > seuil_ecart_expo:
            m.append(f"exposition {r['exposition']:+.2f} vs référence {r['exposition_ref']:+.2f}")
        motifs.append(" ; ".join(m))
    out["motif"] = motifs
    out["alerte"] = out["motif"].ne("")
    out.attrs["volatilite"] = dp.attrs["volatilite"]
    out.attrs["part_specifique"] = float(dp.loc["specifique", "part_risque"])
    return out.sort_values("part_risque", ascending=False)


def rapport_complet(w, modele: ModeleFactoriel, Sigma: pd.DataFrame | None = None,
                    chocs: pd.DataFrame | None = None, w_reference=None, seuil_part: float = 0.15,
                    seuil_ecart_expo: float | None = 0.10, correlation_min: float = 0.5) -> dict:
    """Diagnostic complet pour le conseiller (étape 4) :
      - 'facteurs' : exposition et part du risque par bulle, alertes (diagnostic) ;
      - 'decomposition' : décomposition du risque par facteur + spécifique ;
      - 'blocs' : blocs de risque cachés par classification hiérarchique (hrp.blocs_de_risque),
        si Sigma est fourni ;
      - 'risque_actif' : tracking error par rapport à w_reference ventilée par facteur, titre
        et famille (risque_factoriel.decomposition_risque_actif), si w_reference est fourni ;
      - 'stress' : perte du portefeuille (et de la référence) par scénario (stress.pertes_stress),
        si chocs est fourni."""
    from .hrp import blocs_de_risque
    from .stress import pertes_stress
    out = {"facteurs": diagnostic(w, modele, None, seuil_part, w_reference, seuil_ecart_expo),
           "decomposition": decomposition_risque(w, modele)}
    if Sigma is not None:
        out["blocs"] = blocs_de_risque(Sigma, w, correlation_min)[1]
    if w_reference is not None:
        from .risque_factoriel import decomposition_risque_actif
        out["risque_actif"] = decomposition_risque_actif(w, w_reference, modele)
    if chocs is not None:
        st = pertes_stress(w, chocs).to_frame("perte")
        if w_reference is not None:
            st["perte_reference"] = pertes_stress(w_reference, chocs)
        out["stress"] = st
    return out
