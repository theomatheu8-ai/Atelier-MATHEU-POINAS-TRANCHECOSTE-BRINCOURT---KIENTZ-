"""
api.py — Adaptateur JSON du module Personne 2 pour l'API web (issue d'intégration)
==================================================================================

Chaque fonction publique prend une requête JSON (dict) et renvoie une réponse JSON (dict),
sérialisable avec json.dumps(..., allow_nan=False). Aucun calcul n'est fait ici : on
valide, on charge les prix, on appelle les modules du paquet et on met en forme.

Fonctions (routes POST du backend, cf. backend/server.py) :
    diagnostic(req)    -> /api/p2/diagnostic    expositions aux bulles, blocs, stress, risque actif
    optimiser(req)     -> /api/p2/optimisation  poids cibles d'une méthode (A à E ou référence)
    backtester(req)    -> /api/p2/backtest      backtest glissant de plusieurs stratégies
    selectionner(req)  -> /api/p2/selection     classement anti-bulle d'un univers
    transparence(req)  -> /api/p2/transparence  exposition directe / indirecte (ETF)
    catalogue()        -> GET /api/p2/methodes  méthodes, facteurs et paramètres disponibles

Conventions de réponse (AGENTS.md : unités et provenance dans les résultats) :
    - poids, rendements, volatilités, pertes : FRACTIONS (0,05 = 5 %) ; pertes positives ;
    - rendements et volatilités annualisés ; VaR / ES quotidiennes ;
    - "meta" : source des prix, période, nombre d'observations, unités, avertissements.
Erreurs : ErreurRequete (requête invalide → HTTP 400) ; ErreurCalcul (problème infaisable ou
données insuffisantes → HTTP 422). Les messages sont en français et disent quoi corriger.

Données : `source_prix` = "yfinance" (défaut, cache local data/local/prix/, ignoré par Git)
ou "demo" (prix simulés déterministes, pour développer l'interface hors ligne). Sera remplacé
par le module de données d'Eleonore (contrats communs) dès qu'il est publié.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import warnings
from datetime import date

import numpy as np
import pandas as pd

from . import backtest as bt
from . import black_litterman as bl
from . import diagnostic as dg
from . import portfolio_opt as po
from .config import FREQ_ESTIMATION, RF_ANNUEL
from .lookthrough import RESIDUAL_PREFIX, LookThrough, charger_composition
from .risque_factoriel import CATALOGUE, ParamsRisque
from .selection_antibulle import ParamsSelection, composer_rendements
from .selection_antibulle import selectionner as _selectionner
from .stress import EPISODES, ParamsStress, construire_chocs

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_PRIX = os.path.join(RACINE, "data", "local", "prix")
CACHE_BACKTEST = os.path.join(RACINE, "data", "local", "backtest_p2")
UNITES = {"poids": "fraction (0.05 = 5 %)", "rendements": "fraction annualisée",
          "volatilites": "fraction annualisée", "pertes": "fraction, positive = perte",
          "VaR_ES": "fraction quotidienne, positive = perte", "devise": "USD (prix tels que cotés)"}


class ErreurRequete(ValueError):
    """Requête invalide (HTTP 400)."""


class ErreurCalcul(RuntimeError):
    """Calcul impossible : contraintes infaisables, historique insuffisant… (HTTP 422)."""


# --------------------------------------------------------------------------- #
# Sérialisation
# --------------------------------------------------------------------------- #
def _propre(x):
    """Convertit récursivement en types JSON (NaN/inf -> None, dates -> ISO)."""
    if isinstance(x, dict):
        return {str(k): _propre(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [_propre(v) for v in x]
    if isinstance(x, pd.DataFrame):
        return _table(x)
    if isinstance(x, pd.Series):
        return {str(k): _propre(v) for k, v in x.items()}
    if isinstance(x, (pd.Timestamp, date)):
        return x.isoformat()[:10]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if not math.isfinite(float(x)) else float(x)
    if isinstance(x, np.bool_):
        return bool(x)
    return x


def _table(df: pd.DataFrame, index: str = "id") -> list[dict]:
    """DataFrame -> liste d'objets ; l'index devient la clé `index`."""
    d = df.copy()
    d.index = [x.isoformat()[:10] if isinstance(x, pd.Timestamp) else str(x) for x in d.index]
    return [{index: i, **{str(c): _propre(v) for c, v in row.items()}} for i, row in d.iterrows()]


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def _poids(req: dict, cle: str, obligatoire: bool = True) -> dict | None:
    w = req.get(cle)
    if w is None:
        if obligatoire:
            raise ErreurRequete(f"Champ « {cle} » manquant : objet {{ticker: poids}} attendu.")
        return None
    if not isinstance(w, dict) or not w:
        raise ErreurRequete(f"« {cle} » doit être un objet non vide {{ticker: poids}}.")
    try:
        w = {str(k).strip().upper(): float(v) for k, v in w.items()}
    except (TypeError, ValueError):
        raise ErreurRequete(f"« {cle} » : poids non numériques.") from None
    if any(v < 0 for v in w.values()):
        raise ErreurRequete(f"« {cle} » : pas de position courte (poids ≥ 0).")
    s = sum(w.values())
    if abs(s - 1) > 1e-4:
        raise ErreurRequete(f"« {cle} » : la somme des poids vaut {s:.4f}, elle doit valoir 1.")
    return {k: v / s for k, v in w.items() if v > 0}


def _liste(req: dict, cle: str, defaut=()) -> list[str]:
    v = req.get(cle, list(defaut))
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ErreurRequete(f"« {cle} » doit être une liste de chaînes.")
    return [x.strip() for x in v]


def _nombre(req: dict, cle: str, defaut=None, mini=None, maxi=None):
    v = req.get(cle, defaut)
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ErreurRequete(f"« {cle} » doit être un nombre.") from None
    if (mini is not None and v < mini) or (maxi is not None and v > maxi):
        raise ErreurRequete(f"« {cle} » = {v} hors de l'intervalle [{mini}, {maxi}].")
    return v


def _facteurs(req: dict, cle: str, defaut=()) -> list[str]:
    f = _liste(req, cle, defaut)
    inconnus = sorted(set(f) - set(CATALOGUE))
    if inconnus:
        raise ErreurRequete(f"Facteurs inconnus dans « {cle} » : {inconnus} ; disponibles : {sorted(CATALOGUE)}.")
    return f


def _plafonds(req: dict, cle: str) -> dict | None:
    v = req.get(cle)
    if v is None:
        return None
    if not isinstance(v, dict):
        raise ErreurRequete(f"« {cle} » doit être un objet {{facteur: valeur}}.")
    inconnus = sorted(set(v) - set(CATALOGUE))
    if inconnus:
        raise ErreurRequete(f"Facteurs inconnus dans « {cle} » : {inconnus}.")
    return {k: float(x) for k, x in v.items()}


def _contraintes(req: dict) -> po.Constraints:
    c = req.get("contraintes", {}) or {}
    if not isinstance(c, dict):
        raise ErreurRequete("« contraintes » doit être un objet.")
    fixes = {}
    if c.get("positions_imposees"):
        if not isinstance(c["positions_imposees"], dict):
            raise ErreurRequete("« positions_imposees » doit être un objet {ticker: poids}.")
        fixes = {str(k).upper(): float(v) for k, v in c["positions_imposees"].items()}
    secteurs = c.get("secteurs")
    return po.Constraints(
        w_max=_nombre(c, "w_max", 1.0, 0, 1),
        excluded=[x.upper() for x in _liste(c, "exclus")],
        sectors=pd.Series(secteurs, dtype=object) if secteurs else None,
        sector_caps={k: float(v) for k, v in (c.get("plafonds_sectoriels") or {}).items()},
        fixed=fixes, mu_min=_nombre(c, "mu_min"))


def _stress(req: dict) -> ParamsStress | None:
    s = req.get("stress")
    if not s:
        return None
    if not isinstance(s, dict):
        raise ErreurRequete("« stress » doit être un objet.")
    chocs = s.get("chocs_facteurs") or {}
    for nom, ch in chocs.items():
        inconnus = sorted(set(ch) - set(CATALOGUE) - {dg.MARCHE})
        if inconnus:
            raise ErreurRequete(f"Scénario « {nom} » : facteurs inconnus {inconnus}.")
    return ParamsStress(episodes=dict(EPISODES) if s.get("episodes_historiques", True) else None,
                        chocs_facteurs=chocs, perte_max=_nombre(s, "perte_max"),
                        cvar_max=_nombre(s, "cvar_max"))


def _vues(req: dict) -> list:
    out = []
    for k, v in enumerate(req.get("vues") or []):
        if not isinstance(v, dict) or "rendement" not in v or "confiance" not in v:
            raise ErreurRequete(f"Vue {k} : objet {{facteur | poids, rendement, confiance}} attendu.")
        conf = _nombre(v, "confiance", mini=0, maxi=1)
        if "facteur" in v:
            if v["facteur"] not in CATALOGUE:
                raise ErreurRequete(f"Vue {k} : facteur inconnu {v['facteur']!r}.")
            out.append(bl.vue_facteur(v["facteur"], float(v["rendement"]), conf))
        else:
            out.append(bl.Vue({str(t).upper(): float(x) for t, x in v["poids"].items()},
                              float(v["rendement"]), conf, v.get("libelle", f"vue_{k}")))
    return out


# --------------------------------------------------------------------------- #
# Prix
# --------------------------------------------------------------------------- #
def _prix_demo(tickers, debut, fin) -> pd.DataFrame:
    """Prix simulés déterministes (un facteur marché + un facteur tech), pour l'interface."""
    idx = pd.bdate_range(debut, fin)
    tickers = sorted(set(tickers))
    out = {}
    for t in tickers:
        graine = int(hashlib.sha256(t.encode()).hexdigest()[:8], 16)
        r_t = np.random.default_rng(graine)
        b_m, b_t = 0.5 + r_t.random(), r_t.random() * 1.5 - 0.3
        out[t] = (b_m, b_t, r_t.normal(0, 0.008, len(idx)))
    base = np.random.default_rng(2026)
    mkt, tech = base.normal(0.0004, 0.010, len(idx)), base.normal(0.0002, 0.008, len(idx))
    df = pd.DataFrame({t: 0.0002 + b_m * mkt + b_t * tech + e for t, (b_m, b_t, e) in out.items()}, index=idx)
    return 100 * (1 + df).cumprod()


def _prix_yfinance(tickers, debut, fin) -> pd.DataFrame:
    """yfinance avec cache CSV par ticker (data/local/prix/, ignoré par Git)."""
    os.makedirs(CACHE_PRIX, exist_ok=True)
    debut, fin = pd.Timestamp(debut), pd.Timestamp(fin)
    series, a_telecharger = {}, []
    for t in sorted(set(tickers)):
        f = os.path.join(CACHE_PRIX, f"{t.replace('^', '_')}.csv")
        if os.path.exists(f):
            s = pd.read_csv(f, index_col=0, parse_dates=True).iloc[:, 0]
            if s.index.min() <= debut + pd.Timedelta(days=7) and s.index.max() >= fin - pd.Timedelta(days=7):
                series[t] = s
                continue
        a_telecharger.append(t)
    if a_telecharger:
        import yfinance as yf
        px = yf.download(a_telecharger, start=debut, end=fin + pd.Timedelta(days=1),
                         auto_adjust=True, progress=False)["Close"]
        if isinstance(px, pd.Series):
            px = px.to_frame(a_telecharger[0])
        for t in a_telecharger:
            if t in px and px[t].notna().any():
                s = px[t].dropna()
                s.to_frame(t).to_csv(os.path.join(CACHE_PRIX, f"{t.replace('^', '_')}.csv"))
                series[t] = s
    manquants = sorted(set(tickers) - set(series))
    if manquants:
        raise ErreurCalcul(f"Pas de prix Yahoo Finance pour {manquants} (ticker Yahoo correct ?).")
    return pd.DataFrame(series).loc[debut:fin]


def _charger(req: dict, tickers) -> tuple[pd.DataFrame, dict]:
    source = req.get("source_prix", "yfinance")
    fin = pd.Timestamp(req.get("date_fin") or pd.Timestamp.today().normalize())
    debut = pd.Timestamp(req.get("date_debut") or fin - pd.DateOffset(years=int(req.get("historique_ans", 10))))
    if debut >= fin:
        raise ErreurRequete("date_debut doit précéder date_fin.")
    if source == "demo":
        px, libelle = _prix_demo(tickers, debut, fin), "Données simulées (démonstration, pas l'historique de marché)"
    elif source == "yfinance":
        px, libelle = _prix_yfinance(tickers, debut, fin), "Yahoo Finance, clôtures ajustées (dividendes et splits)"
    else:
        raise ErreurRequete("source_prix : « yfinance » ou « demo ».")
    px = px.loc[:fin]
    meta = {"source_prix": libelle, "date_debut": px.index[0], "date_fin": px.index[-1],
            "n_observations": len(px), "frequence_estimation": FREQ_ESTIMATION, "unites": UNITES}
    return px, meta


def _tickers_facteurs(noms, marche="ACWI") -> set:
    return {marche} | {t for n in noms for jambe in CATALOGUE[n] for t in jambe}


def _avec_avertissements(fn, *args, **kw):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            res = fn(*args, **kw)
        except (RuntimeError, KeyError) as e:
            raise ErreurCalcul(str(e).strip("'\"")) from e
        except ValueError as e:
            raise ErreurCalcul(str(e)) from e
    return res, sorted({str(x.message) for x in w})


# --------------------------------------------------------------------------- #
# Fonctions publiques
# --------------------------------------------------------------------------- #
def catalogue() -> dict:
    """Ce que l'interface peut proposer (listes déroulantes, valeurs par défaut)."""
    return _propre({
        "methodes_reference": list(bt.METHODES_REFERENCE),
        "methodes_suivi": {
            "min_tracking_error": "A — plus proche du client sous plafonds d'exposition aux bulles (et D avec « stress »)",
            "budget_risque_bulle": "B — part du risque due à chaque bulle ≤ budget",
            "black_litterman": "C — Black-Litterman centré sur le client, vues sur les bulles",
            "hrp_remplacement": "E — on allège la bulle et on réinvestit en HRP hors bulle"},
        "facteurs": {n: {"longs": l, "shorts": s} for n, (l, s) in CATALOGUE.items()},
        "episodes_stress": EPISODES,
        "defauts": {"fenetre_ans": 3, "frequence_reequilibrage": "Q", "cout_pb": 10, "rf": RF_ANNUEL,
                    "seuil_part_risque": 0.15, "bandes": {"bande_poids": 0.05, "bande_relative": 0.25,
                                                          "bande_min": 0.005, "bande_expo": 0.02}},
        "unites": UNITES,
    })


def diagnostic(req: dict) -> dict:
    """Requête : portefeuille {ticker: poids}, reference (défaut {"ACWI": 1}), bulles
    (défaut ia_tech, tech, petrole), facteurs_style (optionnel), fenetre_ans (3), barra (true),
    seuil_part (0.15), seuil_ecart_expo (0.10), stress {chocs_facteurs, episodes_historiques}.
    Réponse : facteurs (alertes), decomposition, blocs, stress, risque_actif, meta."""
    w = _poids(req, "portefeuille")
    ref = _poids(req, "reference", False) or {"ACWI": 1.0}
    bulles = _facteurs(req, "bulles", ("ia_tech", "tech", "petrole"))
    styles = _facteurs(req, "facteurs_style")
    fen = _nombre(req, "fenetre_ans", 3, 1, 10)
    tickers = set(w) | set(ref)
    px_complet, meta = _charger(req, tickers | _tickers_facteurs(bulles + styles))
    px = px_complet.loc[px_complet.index > px_complet.index[-1] - pd.Timedelta(days=365.25 * fen + 30)]

    def calcul():
        rets = px.ffill(limit=5).pct_change(fill_method=None).iloc[1:]
        fac = dg.construire_facteurs(rets, tuple(bulles + styles))
        fac = fac.loc[fac.index > fac.index[-1] - pd.Timedelta(days=365.25 * fen)]
        r_est = composer_rendements(rets[sorted(tickers)]).dropna(how="any")
        mod = dg.modele_factoriel(r_est.loc[fac.index.min():], fac,
                                  risque=ParamsRisque() if req.get("barra", True) else None)
        _, Sigma = po.estimate_inputs(r_est.loc[fac.index.min():], periodes=52)
        st = _stress(req) or ParamsStress()
        chocs = construire_chocs(px_complet, sorted(tickers), st, mod)   # épisodes sur tout l'historique
        rapport = dg.rapport_complet(w, mod, Sigma, chocs if not chocs.empty else None, ref,
                                     _nombre(req, "seuil_part", 0.15, 0, 1),
                                     _nombre(req, "seuil_ecart_expo", 0.10))
        alertes = rapport["facteurs"].loc[bulles] if set(bulles) <= set(rapport["facteurs"].index) else rapport["facteurs"]
        return rapport, alertes, mod

    (rapport, alertes, mod), avert = _avec_avertissements(calcul)
    ra = rapport.get("risque_actif", {})
    return _propre({
        "alertes": _table(alertes, "facteur"),
        "decomposition_risque": _table(rapport["decomposition"], "facteur"),
        "volatilite": rapport["facteurs"].attrs.get("volatilite"),
        "blocs_de_risque": _table(rapport["blocs"], "bloc") if rapport.get("blocs") is not None else [],
        "stress": _table(rapport["stress"], "scenario") if "stress" in rapport else [],
        "risque_actif": {"tracking_error": ra["facteurs"].attrs["TE"] if ra else None,
                         "facteurs": _table(ra["facteurs"], "facteur") if ra else [],
                         "titres": _table(ra["titres"], "ticker") if ra else [],
                         "familles": ra["familles"] if ra else {}},
        "expositions": _table(mod.B, "ticker"), "r2": mod.r2,
        "meta": {**meta, "reference": ref, "lambda_vra": (mod.infos or {}).get("lambda_vra"),
                 "avertissements": avert},
    })


def _strategie(req: dict, univers: list, params: bt.ParamsBacktest, w_ref: dict | None):
    methode = req.get("methode", "min_tracking_error")
    if methode not in bt.METHODES:
        raise ErreurRequete(f"Méthode inconnue {methode!r} ; disponibles : {list(bt.METHODES)}.")
    bandes = req.get("bandes")
    try:
        return bt.strategie_optimisee(
            methode, univers, _contraintes(req), params, facteur=req.get("facteur", "ia_tech"),
            marche=req.get("marche", "ACWI"), w_ref=w_ref,
            plafonds_bulles=_plafonds(req, "plafonds_bulles"),
            turnover_max=_nombre(req, "turnover_max", None, 0, 2),
            cout_rotation=_nombre(req, "cout_rotation", 0.0, 0),
            bandes=bt.ParamsBandes(**bandes) if isinstance(bandes, dict) else None,
            budgets_bulles=_plafonds(req, "budgets_bulles"), stress=_stress(req), vues=_vues(req),
            seuil_beta_hrp=_nombre(req, "seuil_beta_hrp", 0.5))
    except (ValueError, TypeError) as e:
        raise ErreurRequete(str(e)) from e


def _params_backtest(req: dict) -> bt.ParamsBacktest:
    try:
        return bt.ParamsBacktest(
            fenetre_ans=_nombre(req, "fenetre_ans", 3, 1, 10),
            frequence_reequilibrage=req.get("frequence_reequilibrage", "Q"),
            decalage_jours=int(_nombre(req, "decalage_jours", 0, 0, 40)),
            cout_pb=_nombre(req, "cout_pb", 10, 0, 500), rf=_nombre(req, "rf", RF_ANNUEL),
            covariance=req.get("covariance", "ledoit_wolf"),
            risque=ParamsRisque() if req.get("barra") else None,
            facteurs_risque=tuple(_facteurs(req, "facteurs_style")))
    except TypeError as e:
        raise ErreurRequete(str(e)) from e


def _besoin_tickers(req: dict, univers) -> set:
    noms = list(_plafonds(req, "plafonds_bulles") or {}) + list(_plafonds(req, "budgets_bulles") or {}) \
        + _facteurs(req, "facteurs_style")
    if req.get("facteur", "ia_tech") in CATALOGUE:
        noms.append(req.get("facteur", "ia_tech"))
    for v in req.get("vues") or []:
        if isinstance(v, dict) and v.get("facteur") in CATALOGUE:
            noms.append(v["facteur"])
    return set(univers) | _tickers_facteurs(noms, req.get("marche", "ACWI"))


def optimiser(req: dict) -> dict:
    """Requête : portefeuille (client), univers (tickers candidats, défaut = portefeuille),
    methode, contraintes {w_max, exclus, positions_imposees, mu_min, secteurs,
    plafonds_sectoriels}, plafonds_bulles, budgets_bulles, vues, stress, turnover_max,
    cout_rotation, fenetre_ans, barra, covariance. Réponse : poids actuel/cible/écart,
    indicateurs avant/après (volatilité, tracking error, expositions, pertes en stress), meta."""
    w0 = _poids(req, "portefeuille")
    univers = sorted(set(x.upper() for x in _liste(req, "univers", list(w0))) | set(w0))
    params = _params_backtest(req)
    strat = _strategie(req, univers, params, w0)
    px, meta = _charger(req, _besoin_tickers(req, univers))
    d = px.index[-1]

    def calcul():
        w = strat(d, px, 0, pd.Series(w0).reindex(px.columns, fill_value=0.0)).reindex(univers, fill_value=0.0)
        rets = px.ffill(limit=5).pct_change(fill_method=None).iloc[1:]
        fen = rets.loc[rets.index > d - pd.Timedelta(days=365.25 * params.fenetre_ans)]
        r_est = composer_rendements(fen[univers]).dropna(how="any")
        bulles = list(_plafonds(req, "plafonds_bulles") or {req.get("facteur", "ia_tech"): 0})
        fac = dg.construire_facteurs(fen, tuple(dict.fromkeys(bulles)), req.get("marche", "ACWI"))
        mod = dg.modele_factoriel(r_est, fac)
        _, Sigma = po.estimate_inputs(r_est, periodes=52)
        avant, apres = dg.decomposition_risque(w0, mod), dg.decomposition_risque(w, mod)
        st = _stress(req) or ParamsStress()
        chocs = construire_chocs(px, univers, st, mod)
        stress_tab = None
        if not chocs.empty:
            from .stress import pertes_stress
            stress_tab = pd.DataFrame({"perte_actuelle": pertes_stress(w0, chocs), "perte_cible": pertes_stress(w, chocs)})
        return w, avant, apres, Sigma, stress_tab

    (w, avant, apres, Sigma, stress_tab), avert = _avec_avertissements(calcul)
    w0s = pd.Series(w0).reindex(univers, fill_value=0.0)
    poids = pd.DataFrame({"actuel": w0s, "cible": w, "ecart": w - w0s})
    poids = poids[(poids["actuel"] > 1e-9) | (poids["cible"] > 1e-9)].sort_values("cible", ascending=False)
    return _propre({
        "methode": req.get("methode", "min_tracking_error"), "date_decision": d,
        "poids": _table(poids, "ticker"),
        "rotation": float(poids["ecart"].abs().sum() / 2),
        "tracking_error_vs_client": po.tracking_error(w, w0, Sigma),
        "expositions": {"actuel": avant["exposition"].dropna(), "cible": apres["exposition"].dropna()},
        "parts_risque": {"actuel": avant["part_risque"], "cible": apres["part_risque"]},
        "volatilite": {"actuel": avant.attrs["volatilite"], "cible": apres.attrs["volatilite"]},
        "stress": _table(stress_tab, "scenario") if stress_tab is not None else [],
        "meta": {**meta, "avertissements": avert,
                 "note": "Estimation ex ante sur la fenêtre passée ; ce n'est pas une performance."},
    })


def backtester(req: dict) -> dict:
    """Requête : portefeuille (client), univers, strategies [{nom, methode, ...mêmes champs que
    optimiser}], references (true : client conservé, client rééquilibré, ACWI), paramètres du
    backtest (fenetre_ans, frequence_reequilibrage, decalage_jours, cout_pb, covariance, barra),
    date_debut, date_fin. Résultat mis en cache (data/local/backtest_p2/).
    Réponse : nav (base 1), metrics, rotation, declenchements, poids par stratégie, meta."""
    w0 = _poids(req, "portefeuille")
    univers = sorted(set(x.upper() for x in _liste(req, "univers", list(w0))) | set(w0))
    specs = req.get("strategies") or []
    if not isinstance(specs, list) or not all(isinstance(s, dict) for s in specs):
        raise ErreurRequete("« strategies » doit être une liste d'objets {nom, methode, …}.")
    cle = hashlib.sha256(json.dumps(req, sort_keys=True, default=str).encode()).hexdigest()[:16]
    chemin = os.path.join(CACHE_BACKTEST, f"{cle}.json")
    if req.get("cache", True) and os.path.exists(chemin):
        with open(chemin, encoding="utf-8") as f:
            res = json.load(f)
        res["meta"]["depuis_cache"] = True
        return res
    params = _params_backtest(req)
    strategies = bt.strategies_reference(w0, marche=req.get("marche", "ACWI")) if req.get("references", True) else {}
    besoins = set(univers) | {req.get("marche", "ACWI")}
    for k, s in enumerate(specs):
        nom = str(s.get("nom") or f"strategie_{k}")
        if nom in strategies:
            raise ErreurRequete(f"Nom de stratégie en double : {nom!r}.")
        strategies[nom] = _strategie({**req, **s}, univers, params, w0)
        besoins |= _besoin_tickers({**req, **s}, univers)
    if not strategies:
        raise ErreurRequete("Aucune stratégie à simuler.")
    px, meta = _charger(req, besoins)
    res, avert = _avec_avertissements(bt.simuler, px, strategies, params, poids_depart=w0)
    out = _propre({
        "nav": _table(res["nav"], "date"),
        "metrics": _table(res["metrics"], "strategie"),
        "rotation": _table(res["turnover"].fillna(0.0), "date"),
        "declenchements": {n: s[s != ""] for n, s in res["declenchements"].items()},
        "poids": {n: _table(p.loc[:, (p > 1e-9).any()], "date") for n, p in res["poids"].items()},
        "dates_reequilibrage": list(res["dates_reequilibrage"]),
        "meta": {**meta, "avertissements": avert, "depuis_cache": False,
                 "hypotheses": ["Univers actuel projeté dans le passé (biais du survivant).",
                                "Exécution à la clôture du jour de décision, coûts en pb du turnover.",
                                "Aucune statistique calculée sur toute la période (pas de look-ahead)."]},
    })
    os.makedirs(CACHE_BACKTEST, exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def selectionner(req: dict) -> dict:
    """Requête : univers [tickers], exclus [tickers] (Theo), portefeuille (client), facteur
    (ia_tech), n_retenus (15). Réponse : tableau des scores trié (meilleur en haut), meta."""
    w0 = _poids(req, "portefeuille")
    univers = sorted(set(x.upper() for x in _liste(req, "univers")))
    if not univers:
        raise ErreurRequete("« univers » : liste de tickers candidats attendue.")
    facteur = req.get("facteur", "ia_tech")
    if facteur not in CATALOGUE:
        raise ErreurRequete(f"Facteur inconnu {facteur!r}.")
    exclus = {x.upper() for x in _liste(req, "exclus")}
    px, meta = _charger(req, set(univers) | set(w0) | _tickers_facteurs([facteur]))
    u = pd.DataFrame({"exclu": [t in exclus for t in univers]}, index=univers)
    params = ParamsSelection(n_retenus=int(_nombre(req, "n_retenus", 15, 1, 500)))
    longs, shorts = CATALOGUE[facteur]
    from .selection_antibulle import construire_facteur, rendements
    f = construire_facteur(rendements(px, params.frequence), longs, shorts)
    res, avert = _avec_avertissements(_selectionner, px, u, w0, f, "ACWI", params)
    res = res.drop(columns=[c for c in ("secteur",) if c in res and res[c].isna().all()])
    return _propre({"scores": _table(res, "ticker"),
                    "beta_bulle_portefeuille": res.attrs.get("beta_bulle_ptf_initial"),
                    "historique_insuffisant": res.attrs.get("historique_insuffisant", []),
                    "meta": {**meta, "facteur": facteur, "avertissements": avert}})


def transparence(req: dict) -> dict:
    """Requête : portefeuille (peut contenir des ETF), fonds [tickers à transpariser, défaut
    ["ACWI"] s'il est détenu]. Compositions : data/<FONDS>_holdings.csv sinon yfinance (top 10).
    Réponse : par titre (direct / indirect / total), par secteur, doublons, meta."""
    w0 = _poids(req, "portefeuille")
    fonds = [x.upper() for x in _liste(req, "fonds", [t for t in w0 if t in ("ACWI", "QQQ", "SPY")])]

    def calcul():
        lt = LookThrough(holdings={f: charger_composition(f) for f in fonds})
        s = pd.Series(w0)
        return lt.by_security(s), lt.by_sector(s), lt.overlap(s)

    (titres, secteurs, doublons), avert = _avec_avertissements(calcul)
    titres = titres[~titres.index.str.startswith(RESIDUAL_PREFIX)]
    return _propre({"titres": _table(titres, "ticker"), "secteurs": _table(secteurs, "secteur"),
                    "doublons": _table(doublons[["direct", "indirect", "total"]], "ticker"),
                    "meta": {"fonds_transparises": fonds, "unites": UNITES, "avertissements": avert,
                             "hypothese": "Composition des fonds figée à la date du fichier."}})


ROUTES_POST = {
    "/api/p2/diagnostic": diagnostic,
    "/api/p2/optimisation": optimiser,
    "/api/p2/backtest": backtester,
    "/api/p2/selection": selectionner,
    "/api/p2/transparence": transparence,
}
ROUTES_GET = {"/api/p2/methodes": catalogue}
