"""
backtest.py — Backtest glissant hors échantillon (Personne 2)
=============================================================

Principe (aucun look-ahead)
---------------------------
À chaque date de rééquilibrage t (clôture) :
  1. la stratégie ne reçoit que les prix jusqu'à t inclus (prix.loc[:t]) ;
  2. μ, Σ (hebdo, Ledoit-Wolf) et β bulle sont estimés sur la fenêtre ]t − fenêtre, t] ;
  3. l'optimisation donne les poids cibles, achetés à la clôture de t ;
  4. le coût de transaction (cout_pb × turnover) est prélevé sur la valeur liquidative ;
  5. le portefeuille est tenu jusqu'à la date suivante, les poids dérivent avec les prix.

Hypothèses
----------
B1  Exécution à la clôture du jour de décision, au prix de clôture ajusté (pas de glissement).
B2  Turnover = Σ|w_cible − w_dérivé| (achats + ventes) ; coût = cout_pb / 10 000 × turnover.
    Avec `poids_depart` (portefeuille du client), le premier rééquilibrage paie les ventes initiales.
B3  Un titre non coté à une date a un rendement nul ce jour-là ; l'optimiseur écarte les
    titres dont plus de `max_nan_frac` des prix manquent sur la fenêtre.
B4  Couverture : hook `overlay_couverture(date, poids) -> rendement additionnel du jour`,
    nul par défaut (alimenté plus tard par Theo).
B5  Biais connus : univers actuel projeté dans le passé (biais du survivant) ; composition
    des ETF figée (H1 de lookthrough) si on s'en sert dans les contraintes.

Une stratégie est une fonction f(date, prix_passe, i, w_courant) -> pd.Series de poids cibles,
ou None pour ne pas traiter (i = numéro du rééquilibrage, 0 au premier ; w_courant = poids
détenus juste avant, après dérive, ou None avant le premier achat).

Bandes de tolérance (étape 2, issue #7)
---------------------------------------
Pratique de banque privée : on CONTRÔLE le portefeuille à chaque date du calendrier, mais on
ne TRAITE que s'il sort de ses bandes. Les dates du calendrier deviennent des dates de contrôle
(mettre frequence_reequilibrage="M" ou "W" pour contrôler souvent sans trader souvent).
Déclencheurs (ParamsBandes), évalués avec les poids détenus après dérive :
  - poids : |w_courant_i − cible_i| > max(bande_min, min(bande_poids, bande_relative × cible_i))
    (règle « 5/25 » : 5 points ou 25 % de la cible, le plus serré) ; la cible est recalculée à la
    date, donc la bande absorbe aussi le bruit d'estimation d'une date à l'autre ;
  - exposition : β_bulleᵀ w_courant > plafond + bande_expo, pour chaque plafond de bulle.
Si un déclencheur saute, on rééquilibre jusqu'à la cible complète. Entre deux déclenchements,
l'exposition peut dépasser son plafond de moins de bande_expo (tolérance assumée).
Le motif de chaque décision est journalisé (résultat `declenchements` de simuler).
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, replace
from typing import Callable

import numpy as np
import pandas as pd

from . import portfolio_opt as po
from .config import ALPHA_CVAR, FREQ_ESTIMATION, RF_ANNUEL, periodes_par_an
from .black_litterman import DELTA, TAU, allocation_black_litterman
from .diagnostic import MARCHE, construire_facteurs, modele_factoriel
from .hrp import remplacement_hrp
from .metrics import resume
from .risque_factoriel import ParamsRisque
from .selection_antibulle import FACTEURS_PREDEFINIS, composer_rendements
from .stress import ParamsStress, construire_chocs

METHODES_REFERENCE = ("min_variance", "max_sharpe", "risk_parity", "min_cvar")
METHODES_SUIVI = ("min_tracking_error", "budget_risque_bulle", "black_litterman", "hrp_remplacement")
METHODES = METHODES_REFERENCE + METHODES_SUIVI


@dataclass
class ParamsBacktest:
    fenetre_ans: float = 3.0               # fenêtre d'estimation glissante
    frequence_reequilibrage: str = "Q"     # "Q" trimestriel, "M" mensuel
    decalage_jours: int = 0                # 0 = 1er jour de bourse de la période (robustesse : 10)
    cout_pb: float = 10.0                  # points de base par unité de turnover
    frequence_estimation: str = FREQ_ESTIMATION
    alpha: float = ALPHA_CVAR
    rf: float = RF_ANNUEL
    max_nan_frac: float = 0.05
    si_echec: str = "erreur"               # "erreur" ou "garder" (garde les poids, avertit)
    # Modèle de risque (étape 5) : Σ des optimisations = "ledoit_wolf" (échantillon rétréci) ou
    # "factorielle" (B F Bᵀ + D du modèle factoriel) ; `risque` active la version inspirée de
    # Barra (EWMA, Newey-West, VRA, rétrécissement du spécifique) ; `facteurs_risque` ajoute des
    # facteurs du catalogue au modèle (ex. ("momentum", "europe", "emergents")).
    covariance: str = "ledoit_wolf"
    risque: ParamsRisque | None = None
    facteurs_risque: tuple = ()


@dataclass
class ParamsBandes:
    bande_poids: float | None = 0.05       # écart absolu toléré par ligne (5 points)
    bande_relative: float | None = 0.25    # écart relatif à la cible (25 %) ; None = absolu seul
    bande_min: float = 0.005               # plancher : ignore les écarts < 0,5 point
    bande_expo: float | None = 0.02        # dépassement toléré du plafond d'exposition bulle


def _ecarts_poids(w_courant: pd.Series, cible: pd.Series, b: ParamsBandes) -> list[str]:
    if b.bande_poids is None and b.bande_relative is None:
        return []
    idx = cible.index.union(w_courant.index)
    wc, wt = w_courant.reindex(idx, fill_value=0.0), cible.reindex(idx, fill_value=0.0)
    seuil = pd.Series(np.inf if b.bande_poids is None else b.bande_poids, index=idx)
    if b.bande_relative is not None:
        seuil = np.minimum(seuil, b.bande_relative * wt)
    seuil = np.maximum(seuil, b.bande_min)
    ecart = (wc - wt).abs()
    hors = ecart[ecart > seuil + 1e-12].sort_values(ascending=False)
    motifs = [f"poids {t} {wc[t]:.1%} vs cible {wt[t]:.1%}" for t in hors.index[:3]]
    return motifs + ([f"+{len(hors) - 3} autres lignes"] if len(hors) > 3 else [])


def _ecarts_expo(w_courant: pd.Series, plafonds: dict, b: ParamsBandes) -> list[str]:
    if b.bande_expo is None:
        return []
    motifs = []
    for nom, (betas, cap) in plafonds.items():
        e = float(betas.reindex(w_courant.index).fillna(0.0) @ w_courant)
        if e > cap + b.bande_expo:
            motifs.append(f"exposition {nom} {e:+.3f} > plafond {cap:+.3f} + bande {b.bande_expo:.3f}")
    return motifs


def _decider(f, date, i, w_courant, cible, bandes, plafonds) -> pd.Series | None:
    """Applique les bandes : renvoie la cible si un déclencheur saute, sinon None (pas d'ordre)."""
    if bandes is None or cible is None:
        return cible
    if i == 0 or w_courant is None:
        f.journal[date] = "premier investissement"
        return cible
    motifs = _ecarts_expo(w_courant, plafonds, bandes) + _ecarts_poids(w_courant, cible, bandes)
    f.journal[date] = " ; ".join(motifs)
    return cible if motifs else None


def avec_bandes(strat: Callable, bandes: ParamsBandes | None = None) -> Callable:
    """Ajoute des bandes de poids à n'importe quelle stratégie (ex. client rééquilibré à ses
    poids). Pour les bandes d'exposition, passer `bandes` à strategie_optimisee."""
    bandes = bandes or ParamsBandes()

    def f(date, prix_passe, i, w_courant=None):
        return _decider(f, date, i, w_courant, strat(date, prix_passe, i, w_courant), bandes, {})

    f.journal = {}
    return f


# --------------------------------------------------------------------------- #
# Calendrier
# --------------------------------------------------------------------------- #
def dates_reequilibrage(index: pd.DatetimeIndex, frequence: str = "Q", decalage_jours: int = 0,
                        debut=None, fin=None) -> pd.DatetimeIndex:
    """(decalage_jours + 1)-ième jour de bourse de chaque mois ("M") ou trimestre ("Q")."""
    s = pd.Series(index, index=index)
    if debut is not None:
        s = s[s.index >= pd.Timestamp(debut)]
    if fin is not None:
        s = s[s.index <= pd.Timestamp(fin)]
    choisis = s.groupby(s.index.to_period(frequence)).nth(decalage_jours)
    return pd.DatetimeIndex(choisis.values)


# --------------------------------------------------------------------------- #
# Stratégies
# --------------------------------------------------------------------------- #
def strategie_fixe(poids: dict) -> Callable:
    """Rééquilibrée vers des poids constants à chaque date."""
    w = pd.Series(poids, dtype=float)
    return lambda date, prix_passe, i, w_courant=None: w


def strategie_buy_hold(poids: dict) -> Callable:
    """Achetée au premier rééquilibrage puis jamais retouchée (les poids dérivent)."""
    w = pd.Series(poids, dtype=float)
    return lambda date, prix_passe, i, w_courant=None: w if i == 0 else None


def _facteur_quotidien(prix_fen: pd.DataFrame, facteur) -> pd.Series:
    if callable(facteur):
        return facteur(prix_fen)
    longs, shorts = FACTEURS_PREDEFINIS[facteur]
    r = prix_fen[longs + shorts].pct_change(fill_method=None)
    return (r[longs].mean(axis=1) - r[shorts].mean(axis=1)).dropna()


def strategie_optimisee(methode: str, univers: list, contraintes: po.Constraints,
                        params: ParamsBacktest | None = None, facteur="ia_tech",
                        marche: str = "ACWI", w_ref: dict | None = None,
                        plafonds_bulles: dict | None = None, turnover_max: float | None = None,
                        cout_rotation: float = 0.0, bandes: ParamsBandes | None = None,
                        budgets_bulles: dict | None = None, stress: ParamsStress | None = None,
                        vues=None, delta: float = DELTA, tau: float = TAU,
                        seuil_beta_hrp: float = 0.5) -> Callable:
    """Optimisation `methode` recalculée à chaque date sur la seule fenêtre passée.

    Références : "min_variance", "max_sharpe", "risk_parity", "min_cvar".
    Suivi du client (w_ref = portefeuille du client, obligatoire) :
      - "min_tracking_error"  (A, et D si `stress` fixe perte_max / cvar_max) ;
      - "budget_risque_bulle" (B) : `budgets_bulles` = {facteur: part max du risque} ;
      - "black_litterman"     (C) : `vues` = liste de Vue, ou fonction (date, prix_passe) -> vues
                                    (branchement Rémi / Theo) ; delta, tau ;
      - "hrp_remplacement"    (E) : plafond = plafonds_bulles[facteur] ; actifs bulle = β > seuil_beta_hrp.

    `facteur` : nom prédéfini ou fonction prix -> rendements quotidiens, pour contraintes.beta_max
    (et facteur de la méthode E). `plafonds_bulles` : {facteur: plafond d'exposition} ; le modèle
    factoriel (diagnostic.py) est ré-estimé à chaque date et alimente Constraints.expositions_max.
    `stress` : épisodes terminés à la date (prix passés seulement) + chocs hypothétiques sur
    facteurs. La rotation est mesurée par rapport aux poids détenus (dérivés) à la date.
    `bandes` : ne traite que si les poids détenus sortent des bandes de poids ou dépassent un
    plafond d'exposition (β ré-estimés à la date) de plus de bande_expo."""
    if methode not in METHODES:
        raise ValueError(f"Méthode inconnue {methode!r} ; possibles : {METHODES}")
    if methode in METHODES_SUIVI and not w_ref:
        raise ValueError(f"{methode} demande w_ref (portefeuille client à suivre).")
    if methode == "budget_risque_bulle" and not budgets_bulles:
        raise ValueError("budget_risque_bulle demande budgets_bulles, ex. {'ia_tech': 0.10}.")
    if methode == "hrp_remplacement" and (not isinstance(facteur, str) or facteur not in (plafonds_bulles or {})):
        raise ValueError("hrp_remplacement demande plafonds_bulles[facteur], ex. facteur='ia_tech', "
                         "plafonds_bulles={'ia_tech': 0.10}.")
    params = params or ParamsBacktest()
    if params.covariance not in ("ledoit_wolf", "factorielle"):
        raise ValueError(f"covariance inconnue : {params.covariance!r} (ledoit_wolf | factorielle)")
    bulles = list(dict.fromkeys(list(plafonds_bulles or {}) + list(budgets_bulles or {}) + [
        k for chocs in (stress.chocs_facteurs.values() if stress else []) for k in chocs if k != MARCHE]
        + list(params.facteurs_risque)))
    besoin_modele = bool(bulles) or stress is not None or params.covariance == "factorielle"

    def f(date, prix_passe: pd.DataFrame, i: int, w_courant: pd.Series | None = None) -> pd.Series:
        fen = prix_passe.loc[prix_passe.index > date - pd.Timedelta(days=365.25 * params.fenetre_ans)]
        px = fen[[t for t in univers if t not in contraintes.excluded]]
        garde = px.columns[px.isna().mean() <= params.max_nan_frac]
        rets = px[garde].ffill(limit=5).pct_change(fill_method=None).iloc[1:].dropna(how="any")
        r_est = composer_rendements(rets, params.frequence_estimation).dropna(how="any")
        mu, Sigma = po.estimate_inputs(r_est, periodes=periodes_par_an(params.frequence_estimation))
        c = contraintes
        if c.beta_max is not None and facteur is not None:
            fq = _facteur_quotidien(fen, facteur)
            mk = fen[marche].pct_change(fill_method=None).dropna() if marche else None
            beta = po.bubble_exposure(rets, fq, mk, frequence=params.frequence_estimation)["beta_bulle"]
            c = replace(c, beta_bubble=beta)
        mod = None
        if besoin_modele:
            r_all = fen.ffill(limit=5).pct_change(fill_method=None).iloc[1:]
            fac = construire_facteurs(r_all, tuple(bulles), marche, params.frequence_estimation)
            mod = modele_factoriel(r_est, fac, params.frequence_estimation, risque=params.risque)
            if params.covariance == "factorielle":
                Sigma = mod.sigma().loc[Sigma.index, Sigma.index]
        if plafonds_bulles and methode != "hrp_remplacement":
            c = replace(c, expositions_max={**c.expositions_max,
                                            **{b: (mod.B[b], cap) for b, cap in plafonds_bulles.items()}})
        wa = None
        if w_courant is not None:
            wa = w_courant.reindex(Sigma.index, fill_value=0.0)
            wa = wa / wa.sum() if wa.sum() > 0 else None       # part hors univers : vendue d'office
        if methode == "min_variance":
            w = po.min_variance(mu, Sigma, c)
        elif methode == "max_sharpe":
            w = po.max_sharpe(mu, Sigma, c, params.rf)
        elif methode == "risk_parity":
            w = po.risk_parity(mu, Sigma, c)
        elif methode == "min_cvar":
            w = po.min_cvar(mu, Sigma, c, rets, params.alpha)
        elif methode == "min_tracking_error":
            kw = {}
            if stress is not None:
                chocs = construire_chocs(prix_passe, Sigma.index, stress, mod)
                if stress.perte_max is not None:
                    if chocs.empty:
                        warnings.warn(f"{date:%Y-%m-%d} : aucun scénario de stress disponible, perte_max ignorée.")
                    else:
                        kw.update(chocs=chocs, perte_max=stress.perte_max)
                if stress.cvar_max is not None:
                    kw.update(scenarios_cvar=rets, cvar_max=stress.cvar_max, alpha=params.alpha)
            w = po.min_tracking_error(mu, Sigma, c, w_ref, wa, turnover_max, cout_rotation, **kw)
        elif methode == "budget_risque_bulle":
            w = po.min_tracking_error_budget(mu, Sigma, c, w_ref, mod, budgets_bulles)
        elif methode == "black_litterman":
            v = vues(date, prix_passe) if callable(vues) else vues
            w, _ = allocation_black_litterman(Sigma, c, w_ref, v, delta, tau)
        else:                                                   # hrp_remplacement
            w = remplacement_hrp(Sigma, w_ref, mod.B[facteur], plafonds_bulles[facteur],
                                 seuil_beta=seuil_beta_hrp, exclus=c.excluded)
        plafonds = dict(c.expositions_max)
        if methode == "hrp_remplacement":
            plafonds[facteur] = (mod.B[facteur], plafonds_bulles[facteur])
        if c.beta_max is not None and c.beta_bubble is not None:
            plafonds["beta_bulle"] = (c.beta_bubble, c.beta_max)
        return _decider(f, date, i, w_courant, w, bandes, plafonds)

    f.methode = methode
    f.journal = {}
    return f


def strategies_reference(poids_initial: dict, poids_imposes: dict | None = None,
                         marche: str = "ACWI") -> dict:
    """Portefeuille du client conservé tel quel (buy & hold) et rééquilibré à ses poids, marché,
    et si des positions sont imposées, benchmark personnalisé (imposées + marché pour le reste)."""
    out = {
        "initial_buy_hold": strategie_buy_hold(poids_initial),
        "initial_reequilibre": strategie_fixe(poids_initial),
        marche: strategie_fixe({marche: 1.0}),
    }
    if poids_imposes:
        bench = dict(poids_imposes)
        bench[marche] = bench.get(marche, 0.0) + 1.0 - sum(poids_imposes.values())
        out["benchmark_personnalise"] = strategie_fixe(bench)
    return out


# --------------------------------------------------------------------------- #
# Simulation
# --------------------------------------------------------------------------- #
def simuler(prix: pd.DataFrame, strategies: dict, params: ParamsBacktest | None = None,
            poids_depart: dict | None = None, overlay_couverture: Callable | None = None,
            debut=None, fin=None) -> dict:
    """Backtest de chaque stratégie sur prix (dates × tickers, clôtures ajustées QUOTIDIENNES).
    Retour : nav (dates × stratégies, base 1), poids (stratégie -> DataFrame dates de
    rééquilibrage × tickers), turnover, couts, metrics (tableau comparatif hors échantillon)."""
    params = params or ParamsBacktest()
    px = prix.sort_index().ffill(limit=5)
    if fin is not None:
        px = px.loc[:pd.Timestamp(fin)]
    cols = list(px.columns)
    R = px.pct_change(fill_method=None).fillna(0.0).to_numpy()
    debut_min = px.index[0] + pd.Timedelta(days=365.25 * params.fenetre_ans)
    debut = max(pd.Timestamp(debut), debut_min) if debut is not None else debut_min
    dates_r = dates_reequilibrage(px.index, params.frequence_reequilibrage,
                                  params.decalage_jours, debut=debut)
    if len(dates_r) == 0:
        raise ValueError("Aucune date de rééquilibrage : historique plus court que la fenêtre.")
    i0 = px.index.get_loc(dates_r[0])
    a_reeq = set(dates_r)
    w_dep = (pd.Series(poids_depart, dtype=float).reindex(cols, fill_value=0.0).to_numpy()
             if poids_depart else None)

    navs, poids, turnovers, couts, declenchements = {}, {}, {}, {}, {}
    for nom, strat in strategies.items():
        if hasattr(strat, "journal"):
            strat.journal.clear()
        w, nav, i_reeq = (None if w_dep is None else w_dep.copy()), 1.0, 0
        serie, journal, to, cu = [], {}, {}, {}
        for k in range(i0, len(px)):
            d = px.index[k]
            if k > i0 and w is not None:
                rp = float(w @ R[k])
                extra = overlay_couverture(d, pd.Series(w, index=cols)) if overlay_couverture else 0.0
                nav *= 1.0 + rp + extra
                w = w * (1.0 + R[k]) / (1.0 + rp) if 1.0 + rp != 0 else w
            if d in a_reeq:
                try:
                    cible = strat(d, px.loc[:d], i_reeq,
                                  None if w is None else pd.Series(w, index=cols))
                except Exception as e:                        # noqa: BLE001
                    if params.si_echec != "garder" or w is None:
                        raise RuntimeError(f"{nom} au {d:%Y-%m-%d} : {e}") from e
                    warnings.warn(f"{nom} au {d:%Y-%m-%d} : {e} ; poids précédents conservés.")
                    cible = None
                if cible is not None:
                    inconnus = set(cible.index[cible > 0]) - set(cols)
                    if inconnus:
                        raise KeyError(f"{nom} : pas de prix pour {sorted(inconnus)}")
                    c = cible.reindex(cols, fill_value=0.0).to_numpy()
                    t = float(np.abs(c - w).sum()) if w is not None else 0.0
                    cout = t * params.cout_pb / 1e4
                    nav *= 1.0 - cout
                    w = c
                    journal[d] = cible.reindex(cols, fill_value=0.0)
                    to[d], cu[d] = t, cout
                i_reeq += 1
            serie.append(nav)
        navs[nom] = pd.Series(serie, index=px.index[i0:])
        poids[nom] = pd.DataFrame(journal).T
        turnovers[nom], couts[nom] = pd.Series(to, dtype=float), pd.Series(cu, dtype=float)
        if hasattr(strat, "journal"):
            declenchements[nom] = pd.Series(dict(strat.journal), dtype=object)

    nav = pd.DataFrame(navs)
    annees = (nav.index[-1] - nav.index[0]).days / 365.25
    metrics = pd.DataFrame({n: resume(nav[n], params.rf, params.alpha) for n in nav}).T
    metrics["turnover_annuel"] = [turnovers[n].sum() / annees for n in nav]
    metrics["couts_cumules"] = [couts[n].sum() for n in nav]
    metrics["nb_transactions"] = [int((turnovers[n] > 1e-9).sum()) for n in nav]
    return {"nav": nav, "poids": poids, "turnover": pd.DataFrame(turnovers),
            "couts": pd.DataFrame(couts), "metrics": metrics, "declenchements": declenchements, "dates_reequilibrage": dates_r}
