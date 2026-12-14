"""
portfolio_opt.py — Personne 2 (Portfolio Management)

Quatre optimisations long-only sous contraintes, sur un univers déjà filtré :
    - min_variance   : min w'Σw                      (QP, cvxpy)
    - max_sharpe     : max (μ-rf)'w / sqrt(w'Σw)     (QP homogénéisé, Charnes-Cooper)
    - risk_parity    : contributions au risque égales sur les titres libres (SLSQP)
    - min_cvar       : min CVaR_α des pertes          (LP Rockafellar-Uryasev, α = 95 %)
et la méthode de rééquilibrage d'un portefeuille client existant (méthode A, issue #7) :
    - min_tracking_error : min (w−w_ref)'Σ(w−w_ref) sous plafonds d'exposition aux bulles,
                           rotation bornée et/ou pénalisée

Contraintes communes (classe Constraints) :
    1'w = 1 ; 0 ≤ w_i ≤ w_max ; w_i = 0 si exclu ; β_bulle'w ≤ seuil ;
    plafonds sectoriels ; positions imposées (w_i = valeur) ; μ'w ≥ μ_min ; pas de levier.

Sorties : poids, statistiques, contributions au risque (volatilité et CVaR), frontière efficiente.

Conventions (config.py, à garder alignées avec Rémi / Theo / Romain) :
    - returns : DataFrame de rendements simples QUOTIDIENS (index = dates, colonnes = tickers).
      run_all les agrège en HEBDO (W-FRI) pour μ, Σ et β ; la CVaR garde les scénarios quotidiens.
    - mu, Sigma : ANNUALISÉS (52 semaines ou 252 jours selon la fréquence d'estimation)
    - VaR / CVaR : quotidiennes, historiques, en perte positive
    - rf = 2 % annuel par défaut (RF_ANNUEL)
    - Plafonds sectoriels : sur l'exposition TOTALE si `sector_exposure` (transparence ETF,
      lookthrough.LookThrough.sector_matrix) est fourni, sinon sur le secteur direct.
    - β bulle d'un ETF : estimé sur les rendements de l'ETF lui-même ; par linéarité de la
      régression, c'est déjà le β de sa composition (β_ETF = Σ_k poids_k · β_k).
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field, replace

import cvxpy as cp
import numpy as np
import pandas as pd
from scipy.optimize import minimize

from .config import (ALPHA_CVAR, FREQ_ESTIMATION, PERIODES_PAR_AN, Q_QUEUE, RF_ANNUEL,
                     periodes_par_an)
from .selection_antibulle import _ols_beta, composer_rendements, dependance_queue_inf

TRADING_DAYS = PERIODES_PAR_AN["D"]
TOL = 1e-6
PRECISION_CLARABEL = {"tol_gap_abs": 1e-10, "tol_gap_rel": 1e-10, "tol_feas": 1e-10}


# --------------------------------------------------------------------------- #
# 1. Données et estimation
# --------------------------------------------------------------------------- #
def load_prices(tickers, start, end=None) -> pd.DataFrame:
    """Prix ajustés (dividendes et splits) via yfinance. Placeholder du module d'Eleonore."""
    import yfinance as yf

    px = yf.download(list(tickers), start=start, end=end, auto_adjust=True, progress=False)["Close"]
    if isinstance(px, pd.Series):
        px = px.to_frame(tickers[0])
    return px[list(tickers)]


def to_returns(prices: pd.DataFrame, max_nan_frac: float = 0.05) -> pd.DataFrame:
    """Rendements simples quotidiens. Retire les titres trop incomplets, puis les dates avec NaN."""
    keep = prices.columns[prices.isna().mean() <= max_nan_frac]
    dropped = sorted(set(prices.columns) - set(keep))
    if dropped:
        warnings.warn(f"[to_returns] titres retirés (historique incomplet) : {dropped}")
    return prices[keep].ffill(limit=3).pct_change(fill_method=None).dropna(how="any")


def ledoit_wolf(X: np.ndarray) -> tuple[np.ndarray, float]:
    """Covariance Ledoit-Wolf (2004), cible = identité × variance moyenne. Retourne (Σ, intensité)."""
    T, N = X.shape
    Xc = X - X.mean(axis=0)
    S = Xc.T @ Xc / T
    m = np.trace(S) / N
    F = m * np.eye(N)
    d2 = np.sum((S - F) ** 2)
    b2_bar = (np.sum(np.sum(Xc**2, axis=1) ** 2) - T * np.sum(S**2)) / T**2
    b2 = min(b2_bar, d2)
    delta = b2 / d2 if d2 > 0 else 1.0
    return delta * F + (1 - delta) * S, delta


def estimate_inputs(returns: pd.DataFrame, cov: str = "ledoit_wolf", mu_shrink: float = 0.0,
                    periodes: int = TRADING_DAYS):
    """μ et Σ annualisés à partir de rendements de fréquence quelconque.
    periodes : nombre de périodes par an de `returns` (252 en quotidien, 52 en hebdo).
    mu_shrink ∈ [0, 1] : rétrécit μ historique vers la moyenne transversale (0 = μ historique brut).
    """
    X = returns.values
    if cov == "ledoit_wolf":
        S, _ = ledoit_wolf(X)
    else:
        S = np.cov(X, rowvar=False)
    Sigma = pd.DataFrame(S * periodes, index=returns.columns, columns=returns.columns)
    mu = returns.mean() * periodes
    mu = (1 - mu_shrink) * mu + mu_shrink * mu.mean()
    return mu, Sigma


def bubble_exposure(returns: pd.DataFrame, factor: pd.Series, market: pd.Series | None = None,
                    q: float = Q_QUEUE, frequence: str = FREQ_ESTIMATION,
                    min_obs: int = 52) -> pd.DataFrame:
    """Exposition de chaque titre au facteur de bulle, MÊME MESURE que selection_antibulle :
    - returns, factor, market : rendements QUOTIDIENS, agrégés à `frequence` (hebdo par défaut)
      par composition. Pour un facteur long-short, composer l'écart quotidien diffère de l'écart
      des rendements hebdo d'un terme du second ordre (négligeable à cette échelle).
    - beta_bulle : MCO bi-factoriel r_i = a + b_m·marché + b_b·bulle + e si `market` est donné,
      sinon MCO simple sur le facteur ;
    - lambda_bulle : dépendance de queue basse empirique (rangs) au seuil q.
    """
    R = composer_rendements(returns, frequence)
    f = composer_rendements(factor.rename("_f"), frequence)
    m = composer_rendements(market.rename("_m"), frequence) if market is not None else None
    lignes = {}
    for tk in R.columns:
        parts = [R[tk], f] + ([m] if m is not None else [])
        d = pd.concat(parts, axis=1).dropna()
        if len(d) < min_obs:
            lignes[tk] = {"n_obs": len(d)}
            continue
        X = d[["_m", "_f"]].to_numpy() if m is not None else d[["_f"]].to_numpy()
        coef, t = _ols_beta(d[tk].to_numpy(), X)
        lignes[tk] = {
            "beta_bulle": coef[-1], "t_beta_bulle": t[-1],
            "beta_marche": coef[0] if m is not None else np.nan,
            "corr_bulle": d[tk].corr(d["_f"]),
            "lambda_bulle": dependance_queue_inf(d[tk], d["_f"], q),
            "n_obs": len(d),
        }
    return pd.DataFrame.from_dict(lignes, orient="index")


# --------------------------------------------------------------------------- #
# 2. Contraintes
# --------------------------------------------------------------------------- #
@dataclass
class Constraints:
    w_max: float = 0.10                                   # borne haute par titre
    excluded: list = field(default_factory=list)          # sortie de Theo (titres à risque)
    beta_bubble: pd.Series | None = None                  # sortie de Rémi (β au facteur bulle)
    beta_max: float | None = None                         # seuil sur β_bulle'w
    sectors: pd.Series | None = None                      # ticker -> secteur (exposition directe)
    sector_caps: dict = field(default_factory=dict)       # secteur -> plafond
    fixed: dict = field(default_factory=dict)             # ticker -> poids imposé par le client
    mu_min: float | None = None                           # rendement annuel minimal
    # Transparence : ticker -> part de chaque secteur (lignes de somme 1). Un titre vaut 1 dans
    # son secteur, un ETF sa répartition sectorielle. Prioritaire sur `sectors` quand fourni.
    sector_exposure: pd.DataFrame | None = None
    # Plafonds d'exposition à plusieurs facteurs : nom -> (β par ticker, plafond sur βᵀw).
    # Ex. {"ia_tech": (modele.B["ia_tech"], 0.10), "petrole": (modele.B["petrole"], 0.05)}
    expositions_max: dict = field(default_factory=dict)

    def verifier(self, tickers) -> None:
        """Contradictions détectables sans solveur : message indiquant quoi relâcher."""
        tickers = list(tickers)
        absents = sorted(set(self.fixed) - set(tickers))
        if absents:
            raise ValueError(f"Positions imposées absentes de l'univers (pas de prix ?) : {absents}.")
        conflits = sorted(set(self.fixed) & set(self.excluded))
        if conflits:
            raise ValueError(f"{conflits} à la fois exclu(s) et imposé(s) : conflit à arbitrer avec le client.")
        lb, ub = self.bounds(tickers)
        if lb.sum() > 1 + TOL:
            raise ValueError(f"Positions imposées = {lb.sum():.1%} > 100 % : réduire les positions imposées.")
        if ub.sum() < 1 - TOL:
            raise ValueError(f"Somme des bornes hautes = {ub.sum():.1%} < 100 % : relâcher w_max "
                             f"({self.w_max:.0%}) ou élargir l'univers ({len(tickers)} titres).")

    def bounds(self, tickers) -> tuple[np.ndarray, np.ndarray]:
        lb = np.zeros(len(tickers))
        ub = np.full(len(tickers), self.w_max)
        for i, t in enumerate(tickers):
            if t in self.fixed:                            # une position imposée peut dépasser w_max
                lb[i] = ub[i] = self.fixed[t]
            if t in self.excluded:
                if t in self.fixed:
                    raise ValueError(f"{t} est à la fois exclu et imposé : conflit à arbitrer avec le client.")
                lb[i] = ub[i] = 0.0
        return lb, ub

    def sector_matrix(self, tickers) -> pd.DataFrame:
        """Matrice ticker × secteur de l'exposition utilisée par les plafonds sectoriels."""
        tickers = list(tickers)
        M = pd.DataFrame(0.0, index=tickers, columns=list(self.sector_caps))
        if self.sectors is not None:
            sec = self.sectors.reindex(tickers)
            for s in M.columns:
                M[s] = (sec == s).astype(float).values
        if self.sector_exposure is not None:
            E = self.sector_exposure.reindex(columns=M.columns, fill_value=0.0)
            couverts = [t for t in tickers if t in E.index]
            M.loc[couverts] = E.loc[couverts].fillna(0.0).values
        return M

    def linear_ineq(self, tickers) -> tuple[np.ndarray, np.ndarray, list]:
        """Contraintes A w ≤ b (hors bornes, budget et μ_min). Retourne (A, b, libellés)."""
        tickers = list(tickers)
        rows, rhs, labels = [], [], []
        if self.beta_max is not None and self.beta_bubble is not None:
            beta = self.beta_bubble.reindex(tickers)
            _, ub = self.bounds(tickers)
            manquants = [t for t, b_, u in zip(tickers, beta, ub) if pd.isna(b_) and u > 0]
            if manquants:
                warnings.warn(f"β bulle manquant pour {manquants} : compté à 0 dans la contrainte "
                              f"β_bulle'w ≤ {self.beta_max}.")
            rows.append(beta.fillna(0).values)
            rhs.append(self.beta_max)
            labels.append("beta_bulle")
        for nom, (betas, cap) in self.expositions_max.items():
            b_ = betas.reindex(tickers)
            if b_.isna().any():
                warnings.warn(f"Exposition '{nom}' manquante pour {list(b_.index[b_.isna()])} : comptée à 0.")
            rows.append(b_.fillna(0).values)
            rhs.append(cap)
            labels.append(f"facteur:{nom}")
        if self.sector_caps:
            if self.sectors is None and self.sector_exposure is None:
                raise ValueError("sector_caps fourni sans `sectors` ni `sector_exposure`.")
            M = self.sector_matrix(tickers)
            for s, cap in self.sector_caps.items():
                rows.append(M[s].values)
                rhs.append(cap)
                labels.append(f"secteur:{s}")
        A = np.array(rows) if rows else np.zeros((0, len(tickers)))
        return A, np.array(rhs), labels

    def violations(self, w, tickers, mu: pd.Series | None = None, tol: float = 1e-5) -> list[str]:
        """Liste lisible des contraintes violées par w (vide si admissible)."""
        w = np.asarray(w, dtype=float)
        lb, ub = self.bounds(tickers)
        A, b, labels = self.linear_ineq(tickers)
        out = []
        if abs(w.sum() - 1) > tol:
            out.append(f"budget (somme = {w.sum():.4f})")
        for t, x, lo, hi in zip(tickers, w, lb, ub):
            if x < lo - tol or x > hi + tol:
                out.append(f"borne {t} ({x:.4f} hors [{lo:.4f}, {hi:.4f}])")
        for lab, lhs, cap in zip(labels, A @ w if len(A) else [], b):
            if lhs > cap + tol:
                out.append(f"{lab} ({lhs:.4f} > {cap:.4f})")
        if self.mu_min is not None and mu is not None and mu.values @ w < self.mu_min - tol:
            out.append(f"mu_min ({mu.values @ w:.4f} < {self.mu_min:.4f})")
        return out


def _cvx_constraints(w, k, c: Constraints, tickers, mu):
    """Contraintes cvxpy. k = 1 en formulation normale, k = variable d'échelle pour Max Sharpe."""
    c.verifier(tickers)
    lb, ub = c.bounds(tickers)
    A, b, _ = c.linear_ineq(tickers)
    cons = [cp.sum(w) == k, w >= lb * k, w <= ub * k]
    if A.shape[0]:
        cons.append(A @ w <= b * k)
    if c.mu_min is not None:
        cons.append(mu.values @ w >= c.mu_min * k)
    return cons


def _check(prob, name):
    if prob.status not in ("optimal", "optimal_inaccurate"):
        raise RuntimeError(f"{name} : problème {prob.status}. Contraintes probablement incompatibles "
                           f"(μ_min trop haut, β_max trop bas, plafonds sectoriels trop serrés, "
                           f"positions imposées trop lourdes…).")


def _clean(w, tickers, c: Constraints | None = None) -> pd.Series:
    """Arrondit le bruit numérique du solveur SANS déplacer les positions imposées :
    les poids libres sont renormalisés sur 1 − Σ imposés, les imposés remis à leur valeur exacte."""
    s = pd.Series(np.where(np.abs(w) < TOL, 0.0, np.clip(w, 0.0, None)), index=list(tickers))
    fixed = {t: v for t, v in (c.fixed if c is not None else {}).items() if t in s.index}
    if not fixed:
        return s / s.sum()
    libres = ~s.index.isin(list(fixed))
    reste = 1.0 - sum(fixed.values())
    tot = s[libres].sum()
    s[libres] = s[libres] / tot * reste if tot > 0 else 0.0
    for t, v in fixed.items():
        s[t] = v
    return s


# --------------------------------------------------------------------------- #
# 3. Optimisations
# --------------------------------------------------------------------------- #
def min_variance(mu, Sigma, c: Constraints, target_return: float | None = None) -> pd.Series:
    t = list(Sigma.index)
    w = cp.Variable(len(t))
    cons = _cvx_constraints(w, 1, c, t, mu)
    if target_return is not None:
        cons.append(mu.values @ w >= target_return)
    prob = cp.Problem(cp.Minimize(cp.quad_form(w, cp.psd_wrap(Sigma.values))), cons)
    prob.solve(solver=cp.CLARABEL)
    _check(prob, "min_variance")
    return _clean(w.value, t, c)


def max_sharpe(mu, Sigma, c: Constraints, rf: float = RF_ANNUEL) -> pd.Series:
    """Transformation de Charnes-Cooper : y = k·w, (μ-rf)'y = 1, min y'Σy. Exacte pour des contraintes linéaires."""
    t = list(Sigma.index)
    y, k = cp.Variable(len(t)), cp.Variable(nonneg=True)
    cons = _cvx_constraints(y, k, c, t, mu) + [(mu.values - rf) @ y == 1]
    prob = cp.Problem(cp.Minimize(cp.quad_form(y, cp.psd_wrap(Sigma.values))), cons)
    prob.solve(solver=cp.CLARABEL)
    _check(prob, f"max_sharpe (aucun portefeuille admissible avec μ > rf = {rf:.1%} ?)")
    return _clean(y.value / k.value, t, c)


def risk_parity(mu, Sigma, c: Constraints) -> pd.Series:
    """Risk parity contrainte : minimise la dispersion des contributions au risque des titres LIBRES
    (ni exclus, ni imposés), sous toutes les contraintes. Si les contraintes ne mordent pas,
    on retrouve l'ERC exacte ; sinon c'est l'allocation admissible la plus proche de l'ERC.
    Échec : RuntimeError si le point final viole une contrainte ; avertissement (warnings) si
    SLSQP s'arrête sans converger sur un point admissible."""
    t = list(Sigma.index)
    S = Sigma.values
    lb, ub = c.bounds(t)
    A, b, _ = c.linear_ineq(t)
    free = np.array([(x not in c.excluded) and (x not in c.fixed) for x in t])

    def obj(w):
        var = w @ S @ w
        rc = w * (S @ w) / var                     # parts de variance, somme = 1
        return 1e4 * np.sum((rc[free] - rc[free].mean()) ** 2)

    cons = [{"type": "eq", "fun": lambda w: w.sum() - 1}]
    if A.shape[0]:
        cons.append({"type": "ineq", "fun": lambda w: b - A @ w})
    if c.mu_min is not None:
        cons.append({"type": "ineq", "fun": lambda w: mu.values @ w - c.mu_min})

    # point de départ : min variance admissible mélangée à l'inverse-volatilité
    w0 = min_variance(mu, Sigma, c).values
    iv = np.where(free, 1 / np.sqrt(np.diag(S)), 0)
    w0 = np.clip(0.5 * w0 + 0.5 * (lb + iv / iv.sum() * (1 - lb.sum())), lb, ub)
    res = minimize(obj, w0, method="SLSQP", bounds=list(zip(lb, ub)), constraints=cons,
                   options={"maxiter": 1000, "ftol": 1e-12})
    w = _clean(np.clip(res.x, lb, ub), t, c)
    viol = c.violations(w.values, t, mu)
    if viol:
        raise RuntimeError(f"risk_parity : pas de solution admissible ({res.message}). "
                           f"Contraintes violées : {'; '.join(viol)}.")
    if not res.success:
        warnings.warn(f"risk_parity : SLSQP n'a pas convergé ({res.message}) ; solution admissible "
                      f"renvoyée mais l'égalité des contributions n'est pas garantie "
                      f"(dispersion = {obj(w.values):.3g}).")
    return w


def min_cvar(mu, Sigma, c: Constraints, scenarios: pd.DataFrame, alpha: float = ALPHA_CVAR) -> pd.Series:
    """Rockafellar-Uryasev (2000) : min ζ + 1/((1-α)T) Σ_t max(0, -r_t'w - ζ).
    scenarios = rendements quotidiens historiques (T × N), mêmes colonnes que Sigma."""
    t = list(Sigma.index)
    R = scenarios[t].values
    T = R.shape[0]
    w, zeta, u = cp.Variable(len(t)), cp.Variable(), cp.Variable(T, nonneg=True)
    cons = _cvx_constraints(w, 1, c, t, mu) + [u >= -R @ w - zeta]
    prob = cp.Problem(cp.Minimize(zeta + cp.sum(u) / ((1 - alpha) * T)), cons)
    prob.solve(solver=cp.HIGHS)
    _check(prob, "min_cvar")
    return _clean(w.value, t, c)


def _aligner_poids(w, tickers, nom: str) -> np.ndarray:
    s = pd.Series(w, dtype=float)
    absents = sorted(set(s.index[s.abs() > TOL]) - set(tickers))
    if absents:
        raise ValueError(f"{nom} : actifs hors univers d'optimisation (pas de prix sur la fenêtre ?) : "
                         f"{absents}. Les ajouter à l'univers ou les retirer de {nom}.")
    return s.reindex(list(tickers), fill_value=0.0).to_numpy()


def min_tracking_error(mu, Sigma, c: Constraints, w_ref, w_actuel=None,
                       turnover_max: float | None = None, cout_rotation: float = 0.0,
                       chocs: pd.DataFrame | None = None, perte_max: float | None = None,
                       scenarios_cvar: pd.DataFrame | None = None, cvar_max: float | None = None,
                       alpha: float = ALPHA_CVAR) -> pd.Series:
    """Méthode A — portefeuille admissible le plus proche du portefeuille de référence du client :

        min  (w − w_ref)ᵀ Σ (w − w_ref)  +  cout_rotation · ‖w − w_actuel‖₁
        s.c. contraintes de `c` (β bulle ≤ seuil, expositions_max, secteurs, exclus, bornes…)
             ‖w − w_actuel‖₁ ≤ turnover_max                         (optionnel)

    Méthode D (mêmes objectif et contraintes, plus des limites de pertes extrêmes) :
             −chocs_s · w ≤ perte_max  pour chaque scénario de stress s   (stress.py)
             CVaR_α(w) ≤ cvar_max  (Rockafellar-Uryasev sur scenarios_cvar, rendements quotidiens)

    Le premier terme est la variance de tracking error annualisée par rapport au client : on ne
    s'écarte de lui que ce qu'exigent les contraintes de risque. Si aucune contrainte ne mord,
    w = w_ref. Pas de μ (estimation la plus bruitée) ; `mu` ne sert qu'à c.mu_min.
    w_ref    : poids cibles du client (dict / Series, somme 1) ;
    w_actuel : poids détenus aujourd'hui (dérivés), base de la rotation ; défaut w_ref.
    Infaisable : le message nomme la contrainte optionnelle dont le retrait rend le problème
    faisable (turnover_max, perte_max, cvar_max).
    Attention : Constraints.w_max (10 % par défaut) s'applique aussi ; le relever si le client
    détient des lignes plus grosses qu'on ne veut pas forcer à vendre."""
    t = list(Sigma.index)
    w0 = _aligner_poids(w_ref, t, "w_ref")
    if abs(w0.sum() - 1) > 1e-6:
        raise ValueError(f"w_ref doit sommer à 1 (somme = {w0.sum():.4f}).")
    wa = w0 if w_actuel is None else _aligner_poids(w_actuel, t, "w_actuel")
    w = cp.Variable(len(t))
    base = _cvx_constraints(w, 1, c, t, mu)
    # Mise à l'échelle : la TE² est de l'ordre de 1e-4 à 1e-8 près de l'optimum ; sans elle le
    # solveur s'arrête tôt et laisse des micro-transactions parasites (rotation fictive).
    echelle = 1.0 / float(np.mean(np.diag(Sigma.values)))
    obj = echelle * cp.quad_form(w - w0, cp.psd_wrap(Sigma.values))
    if cout_rotation:
        obj = obj + echelle * cout_rotation * cp.norm1(w - wa)
    groupes: dict[str, list] = {}
    if turnover_max is not None:
        groupes["turnover_max"] = [cp.norm1(w - wa) <= turnover_max]
    if perte_max is not None:
        if chocs is None or chocs.empty:
            raise ValueError("perte_max demande une matrice `chocs` non vide (stress.py).")
        C = chocs.reindex(columns=t)
        if C.isna().any().any():
            manq = sorted(C.columns[C.isna().any()])
            raise ValueError(f"Chocs manquants pour {manq} : compléter (stress.completer_chocs) ou retirer.")
        groupes["perte_max"] = [-C.values @ w <= perte_max]
    if cvar_max is not None:
        if scenarios_cvar is None:
            raise ValueError("cvar_max demande scenarios_cvar (rendements quotidiens).")
        R = scenarios_cvar[t].values
        zeta, u = cp.Variable(), cp.Variable(R.shape[0], nonneg=True)
        groupes["cvar_max"] = [u >= -R @ w - zeta,
                               zeta + cp.sum(u) / ((1 - alpha) * R.shape[0]) <= cvar_max]

    def resoudre(actifs):
        pb = cp.Problem(cp.Minimize(obj), base + [x for g in actifs for x in groupes[g]])
        pb.solve(solver=cp.CLARABEL, **PRECISION_CLARABEL)
        return pb

    prob = resoudre(list(groupes))
    if prob.status not in ("optimal", "optimal_inaccurate") and groupes:
        for g in groupes:
            pb = resoudre([x for x in groupes if x != g])
            if pb.status in ("optimal", "optimal_inaccurate"):
                detail = ""
                if g == "turnover_max":
                    detail = (f" ; respecter les autres contraintes demande ≈ "
                              f"{float(np.abs(w.value - wa).sum()):.2f} de rotation (étaler le rééquilibrage ?)")
                raise RuntimeError(f"min_tracking_error : infaisable ; le problème le devient en "
                                   f"relâchant {g}{detail}.")
    _check(prob, "min_tracking_error")
    return _clean(w.value, t, c)


def parts_risque_facteurs(w: np.ndarray, B: np.ndarray, F: np.ndarray, D: np.ndarray) -> np.ndarray:
    """Part de la variance due à chaque facteur (Euler, modèle B F Bᵀ + D), cf. diagnostic.py."""
    b = B.T @ w
    Fb = F @ b
    return b * Fb / (b @ Fb + np.sum(w**2 * D))


def min_tracking_error_budget(mu, Sigma, c: Constraints, w_ref, modele, budgets: dict,
                              maxiter: int = 500) -> pd.Series:
    """Méthode B — même objectif que la méthode A, mais la contrainte porte sur la PART DU RISQUE
    due à chaque bulle (modèle factoriel `modele` de diagnostic.py) :
        part_k(w) = b_k (F b)_k / σ²(w) ≤ budgets[k],   b = Bᵀw.
    Contrainte non convexe : SLSQP, démarré d'un point admissible (méthode A avec exposition nulle
    aux bulles budgétées, part = 0). Rotation non gérée ici (norme 1 non dérivable).
    Si SLSQP échoue, renvoie le point de départ (admissible mais plus éloigné du client) avec un
    avertissement."""
    t = list(Sigma.index)
    manq = sorted(set(budgets) - set(modele.B.columns))
    if manq:
        raise KeyError(f"Facteurs absents du modèle : {manq}")
    absents = sorted(set(t) - set(modele.B.index))
    if absents:
        raise KeyError(f"Actifs absents du modèle factoriel : {absents}")
    B = modele.B.loc[t].values
    F, D = modele.F.values, modele.D.loc[t].values
    k_idx = [list(modele.B.columns).index(k) for k in budgets]
    cap = np.array(list(budgets.values()))
    w0 = _aligner_poids(w_ref, t, "w_ref")

    def ok(w):
        return not c.violations(w, t, mu) and np.all(parts_risque_facteurs(w, B, F, D)[k_idx] <= cap + 1e-4)

    if ok(w0):
        return pd.Series(w0, index=t)
    nuls = {k: (modele.B.loc[t, k], 0.0) for k in budgets}
    try:
        depart = min_tracking_error(mu, Sigma, replace(c, expositions_max={**c.expositions_max, **nuls}), w_ref).values
    except RuntimeError as e:
        raise RuntimeError(f"min_tracking_error_budget : impossible d'annuler l'exposition aux bulles "
                           f"{list(budgets)} sous les contraintes ({e}). Relâcher les contraintes ou "
                           f"élargir l'univers (actifs défensifs).") from e
    S = Sigma.values
    ech = 1.0 / float(np.mean(np.diag(S)))
    lb, ub = c.bounds(t)
    A, bb, _ = c.linear_ineq(t)
    cons = [{"type": "eq", "fun": lambda w: w.sum() - 1},
            {"type": "ineq", "fun": lambda w: cap - parts_risque_facteurs(w, B, F, D)[k_idx]}]
    if A.shape[0]:
        cons.append({"type": "ineq", "fun": lambda w: bb - A @ w})
    if c.mu_min is not None:
        cons.append({"type": "ineq", "fun": lambda w: mu.values @ w - c.mu_min})
    res = minimize(lambda w: ech * (w - w0) @ S @ (w - w0), depart, method="SLSQP",
                   jac=lambda w: 2 * ech * S @ (w - w0), bounds=list(zip(lb, ub)),
                   constraints=cons, options={"maxiter": maxiter, "ftol": 1e-12})
    w = _clean(np.clip(res.x, lb, ub), t, c)
    if ok(w.values):
        return w
    warnings.warn(f"min_tracking_error_budget : SLSQP sans solution admissible ({res.message}) ; "
                  f"repli sur l'exposition nulle aux bulles {list(budgets)} (plus éloignée du client).")
    return _clean(depart, t, c)


def tracking_error(w, w_ref, Sigma) -> float:
    """Tracking error ex ante annualisée √((w − w_ref)ᵀ Σ (w − w_ref))."""
    t = list(Sigma.index)
    d = _aligner_poids(w, t, "w") - _aligner_poids(w_ref, t, "w_ref")
    return float(np.sqrt(d @ Sigma.values @ d))


# --------------------------------------------------------------------------- #
# 4. Analyse : contributions au risque, statistiques, frontière
# --------------------------------------------------------------------------- #
def risk_contributions(w: pd.Series, Sigma: pd.DataFrame, scenarios: pd.DataFrame | None = None,
                       alpha: float = ALPHA_CVAR) -> pd.DataFrame:
    """Contributions à la volatilité (Euler) et, si scénarios fournis, à la CVaR historique."""
    S = Sigma.loc[w.index, w.index].values
    vol = np.sqrt(w @ S @ w)
    rc_vol = w.values * (S @ w.values) / vol
    out = pd.DataFrame({"poids": w, "contrib_vol": rc_vol, "contrib_vol_%": rc_vol / vol})
    if scenarios is not None:
        R = scenarios[w.index].values
        loss = -R @ w.values
        tail = loss >= np.quantile(loss, alpha)
        rc_cvar = (-R[tail] * w.values).mean(axis=0)     # somme = CVaR historique
        out["contrib_cvar"] = rc_cvar
        out["contrib_cvar_%"] = rc_cvar / rc_cvar.sum()
    return out


def portfolio_stats(w: pd.Series, mu, Sigma, scenarios: pd.DataFrame, rf: float = RF_ANNUEL,
                    alpha: float = ALPHA_CVAR, beta_bubble: pd.Series | None = None) -> pd.Series:
    """Statistiques EX ANTE / IN-SAMPLE (ce n'est pas le backtest)."""
    r = scenarios[w.index] @ w                             # rééquilibrage quotidien implicite
    loss = -r
    var = np.quantile(loss, alpha)
    nav = (1 + r).cumprod()
    s = {
        "rendement_annuel": float(mu[w.index] @ w),
        "volatilite_annuelle": float(np.sqrt(w @ Sigma.loc[w.index, w.index] @ w)),
        "VaR95_jour": var,
        "CVaR95_jour": loss[loss >= var].mean(),
        "max_drawdown_in_sample": (nav / nav.cummax() - 1).min(),
        "n_titres": int((w > 1e-4).sum()),
        "N_effectif": 1 / float((w**2).sum()),
    }
    s["sharpe"] = (s["rendement_annuel"] - rf) / s["volatilite_annuelle"]
    if beta_bubble is not None:
        s["beta_bulle"] = float(beta_bubble.reindex(w.index).fillna(0) @ w)
    return pd.Series(s)


def efficient_frontier(mu, Sigma, c: Constraints, n_points: int = 25) -> pd.DataFrame:
    """Frontière min-variance SOUS LES MÊMES CONTRAINTES (μ_min ignoré : on balaie les cibles)."""
    t = list(Sigma.index)
    c0 = Constraints(**{**c.__dict__, "mu_min": None})
    w_lo = min_variance(mu, Sigma, c0)
    w = cp.Variable(len(t))
    prob = cp.Problem(cp.Maximize(mu.values @ w), _cvx_constraints(w, 1, c0, t, mu))
    prob.solve(solver=cp.HIGHS)
    r_lo, r_hi = float(mu @ w_lo), float(prob.value)
    pts = []
    for target in np.linspace(r_lo, r_hi * 0.999, n_points):
        try:
            wt = min_variance(mu, Sigma, c0, target_return=target)
        except RuntimeError:
            continue
        pts.append({"rendement": float(mu @ wt),
                    "volatilite": float(np.sqrt(wt @ Sigma @ wt)), **wt.to_dict()})
    return pd.DataFrame(pts)


def run_all(returns: pd.DataFrame, c: Constraints, rf: float = RF_ANNUEL, alpha: float = ALPHA_CVAR,
            mu: pd.Series | None = None, Sigma: pd.DataFrame | None = None, mu_shrink: float = 0.0,
            frequence_estimation: str = FREQ_ESTIMATION):
    """Lance les 4 optimisations. μ et Σ peuvent venir de Rémi (annualisés) ; sinon estimés ici
    (Ledoit-Wolf) sur les rendements agrégés à `frequence_estimation`. La CVaR utilise les
    rendements quotidiens `returns` comme scénarios."""
    returns = returns.drop(columns=[x for x in c.excluded if x in returns.columns])  # univers filtré
    if mu is None or Sigma is None:
        r_est = composer_rendements(returns, frequence_estimation).dropna(how="any")
        mu, Sigma = estimate_inputs(r_est, mu_shrink=mu_shrink,
                                    periodes=periodes_par_an(frequence_estimation))
    mu, Sigma = mu[returns.columns], Sigma.loc[returns.columns, returns.columns]

    weights = pd.DataFrame({
        "min_variance": min_variance(mu, Sigma, c),
        "max_sharpe": max_sharpe(mu, Sigma, c, rf),
        "risk_parity": risk_parity(mu, Sigma, c),
        "min_cvar": min_cvar(mu, Sigma, c, returns, alpha),
    })
    stats = pd.DataFrame({k: portfolio_stats(weights[k], mu, Sigma, returns, rf, alpha, c.beta_bubble)
                          for k in weights})
    rc = {k: risk_contributions(weights[k], Sigma, returns, alpha) for k in weights}
    frontier = efficient_frontier(mu, Sigma, c)
    return {"mu": mu, "Sigma": Sigma, "weights": weights, "stats": stats, "rc": rc, "frontier": frontier}
