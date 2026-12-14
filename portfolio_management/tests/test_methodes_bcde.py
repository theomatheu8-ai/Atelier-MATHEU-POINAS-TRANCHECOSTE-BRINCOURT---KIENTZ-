"""Étapes 3 et 4 de l'issue #7 : Black-Litterman (C), budget de risque (B), stress/CVaR (D),
poche HRP (E), blocs de risque et stress dans le diagnostic."""
import warnings

import numpy as np
import pandas as pd
import pytest

from portfolio_management import backtest as bt
from portfolio_management import black_litterman as bl
from portfolio_management import diagnostic as dg
from portfolio_management import hrp
from portfolio_management import portfolio_opt as po
from portfolio_management import stress as st
from portfolio_management.selection_antibulle import composer_rendements

UNIV = ["AAPL", "MSFT", "SMH", "QQQ", "XOM", "JNJ", "PG", "TLT", "GLD", "ACWI"]
CLIENT = {"AAPL": 0.25, "MSFT": 0.25, "SMH": 0.20, "QQQ": 0.10, "ACWI": 0.20}
LIBRE = po.Constraints(w_max=1.0)


@pytest.fixture(scope="module")
def rets(prix):
    return prix.pct_change().dropna()


@pytest.fixture(scope="module")
def modele(rets):
    fac = dg.construire_facteurs(rets, bulles=("ia_tech", "tech", "petrole"))
    return dg.modele_factoriel(composer_rendements(rets[UNIV]).dropna(), fac)


@pytest.fixture(scope="module")
def ms(rets):
    return po.estimate_inputs(composer_rendements(rets[UNIV]).dropna(), periodes=52)


def _expo(w, modele, k="ia_tech"):
    return float(modele.B[k].reindex(w.index, fill_value=0) @ w)


def _w(d):
    return pd.Series(d, dtype=float).reindex(UNIV, fill_value=0.0)


# --- C. Black-Litterman centré sur le client ---------------------------------------
def test_bl_sans_vue_garde_le_client(ms):
    mu, Sigma = ms
    w, sortie = bl.allocation_black_litterman(Sigma, LIBRE, CLIENT, vues=[])
    pd.testing.assert_series_equal(sortie["mu"], sortie["pi"])
    np.testing.assert_allclose(w.values, _w(CLIENT).values, atol=1e-5)    # précision du solveur ≈ 1e-6
    w0, _ = bl.allocation_black_litterman(Sigma, LIBRE, CLIENT, [bl.vue_facteur("ia_tech", -0.10, 0.0)])
    np.testing.assert_allclose(w0.values, w.values, atol=1e-9)


def test_bl_confiance_totale_impose_la_vue(ms):
    _, Sigma = ms
    v = bl.vue_facteur("ia_tech", -0.10, 1.0)
    sortie = bl.black_litterman(Sigma, CLIENT, [v])
    assert float(sortie["P"].iloc[0] @ sortie["mu"]) == pytest.approx(-0.10, abs=1e-9)


def test_bl_vue_baissiere_allege_la_bulle_avec_la_confiance(ms, modele):
    _, Sigma = ms
    w25, _ = bl.allocation_black_litterman(Sigma, LIBRE, CLIENT, [bl.vue_facteur("ia_tech", -0.10, 0.25)])
    w75, _ = bl.allocation_black_litterman(Sigma, LIBRE, CLIENT, [bl.vue_facteur("ia_tech", -0.10, 0.75)])
    e_client = _expo(_w(CLIENT), modele)
    assert _expo(w75, modele) < _expo(w25, modele) < e_client
    assert w75["SMH"] <= w25["SMH"] < CLIENT["SMH"]


def test_bl_vue_hors_univers(ms):
    _, Sigma = ms
    with pytest.raises(ValueError, match="NVDA"):
        bl.black_litterman(Sigma, CLIENT, [bl.Vue({"NVDA": 1.0}, -0.1, 0.5)])


# --- E. HRP et blocs de risque ----------------------------------------------------------
def test_hrp_diagonale_egale_inverse_variance():
    v = np.array([0.04, 0.01, 0.09, 0.0225])
    S = pd.DataFrame(np.diag(v), index=list("ABCD"), columns=list("ABCD"))
    w = hrp.hrp(S)
    np.testing.assert_allclose(w.values, (1 / v) / (1 / v).sum(), atol=1e-12)


def test_hrp_somme_un_et_plafond(ms):
    _, Sigma = ms
    w = hrp.hrp(Sigma)
    assert w.sum() == pytest.approx(1.0) and (w > 0).all()
    wc = hrp.hrp(Sigma, w_max=0.15)
    assert wc.max() <= 0.15 + 1e-12 and wc.sum() == pytest.approx(1.0)


def test_blocs_de_risque_reperent_le_bloc_tech(rets):
    Sigma = rets[UNIV].cov() * 252                          # corrélations brutes (sans rétrécissement)
    bloc, resume = hrp.blocs_de_risque(Sigma, CLIENT, correlation_min=0.63)
    assert bloc["AAPL"] == bloc["MSFT"] == bloc["SMH"] == bloc["QQQ"]
    assert bloc["TLT"] != bloc["AAPL"] and bloc["ACWI"] != bloc["AAPL"]
    assert resume["part_risque"].sum() == pytest.approx(1.0)
    assert resume.iloc[0]["part_risque"] > 0.8               # le bloc tech porte l'essentiel du risque


def test_remplacement_hrp(ms, modele):
    _, Sigma = ms
    beta = modele.B["ia_tech"]
    e_client = _expo(_w(CLIENT), modele)
    cap = e_client / 2
    w = hrp.remplacement_hrp(Sigma, CLIENT, beta, cap, seuil_beta=0.3)
    assert w.sum() == pytest.approx(1.0) and (w >= -1e-12).all()
    assert _expo(w, modele) == pytest.approx(cap, abs=1e-9)
    s = w.attrs["part_bulle_conservee"]
    assert 0 < s < 1
    for t in w.attrs["actifs_bulle"]:                       # réduction proportionnelle
        if CLIENT.get(t, 0) > 0:
            assert w[t] == pytest.approx(s * CLIENT[t])
    assert hrp.remplacement_hrp(Sigma, CLIENT, beta, e_client + 1, seuil_beta=0.3).equals(_w(CLIENT))
    with pytest.raises(RuntimeError, match="plafond"):
        hrp.remplacement_hrp(Sigma, CLIENT, beta, -5.0, seuil_beta=0.3)


def test_remplacement_hrp_vend_les_exclus(ms, modele):
    _, Sigma = ms
    w = hrp.remplacement_hrp(Sigma, {**CLIENT, "ACWI": 0.10, "XOM": 0.10}, modele.B["ia_tech"], 10.0,
                             seuil_beta=0.3, exclus=["XOM"])
    assert w["XOM"] == 0.0 and w.sum() == pytest.approx(1.0)


# --- Stress -----------------------------------------------------------------------------
def test_chocs_historiques(prix):
    c = st.chocs_historiques(prix)
    assert {"covid_2020", "semis_taux_2022"} <= set(c.index)
    assert "bulle_internet_2000" not in c.index            # avant l'historique
    p = prix["SMH"]
    attendu = p.loc[:"2022-10-14"].iloc[-1] / p.loc[:"2021-12-27"].iloc[-1] - 1
    assert c.loc["semis_taux_2022", "SMH"] == pytest.approx(attendu)
    avant = st.chocs_historiques(prix.loc[:"2022-06-30"])
    assert "semis_taux_2022" not in avant.index             # épisode pas encore terminé


def test_choc_factoriel_et_pertes(modele):
    choc = st.choc_factoriel({"ia_tech": -0.40, "MARCHE": -0.15}, modele)
    attendu = -0.40 * modele.B["ia_tech"] - 0.15 * modele.B["MARCHE"]
    pd.testing.assert_series_equal(choc, attendu, check_names=False)
    chocs = st.chocs_hypothetiques({"krach_ia": {"ia_tech": -0.40, "MARCHE": -0.15}}, modele)
    perte = st.pertes_stress(CLIENT, chocs)["krach_ia"]
    assert perte == pytest.approx(-float(chocs.loc["krach_ia"].reindex(UNIV) @ _w(CLIENT)))
    with pytest.raises(KeyError):
        st.choc_factoriel({"inconnu": -0.1}, modele)


# --- D. Contraintes de stress / CVaR ----------------------------------------------------
def test_methode_d_perte_max(ms, modele, prix):
    mu, Sigma = ms
    chocs = st.construire_chocs(prix, UNIV, st.ParamsStress(
        chocs_facteurs={"krach_ia": {"ia_tech": -0.40, "MARCHE": -0.15}}), modele)
    pertes_client = st.pertes_stress(CLIENT, chocs)
    lim = float(pertes_client.max()) * 0.6
    w = po.min_tracking_error(mu, Sigma, LIBRE, CLIENT, chocs=chocs, perte_max=lim)
    assert st.pertes_stress(w, chocs).max() <= lim + 1e-6
    w_large = po.min_tracking_error(mu, Sigma, LIBRE, CLIENT, chocs=chocs, perte_max=10.0)
    np.testing.assert_allclose(w_large.values, _w(CLIENT).values, atol=1e-5)
    with pytest.raises(RuntimeError, match="perte_max"):
        po.min_tracking_error(mu, Sigma, LIBRE, CLIENT, chocs=chocs, perte_max=-1.0)


def test_methode_d_cvar_max(ms, rets):
    mu, Sigma = ms
    R = rets[UNIV]
    perte = -(R @ _w(CLIENT))
    cvar_client = perte[perte >= perte.quantile(0.95)].mean()
    w = po.min_tracking_error(mu, Sigma, LIBRE, CLIENT, scenarios_cvar=R, cvar_max=0.7 * cvar_client)
    pw = -(R @ w)
    # CVaR de Rockafellar-Uryasev ≥ CVaR empirique au quantile : borne vérifiée avec tolérance
    assert pw[pw >= pw.quantile(0.95)].mean() <= 0.7 * cvar_client * 1.02


# --- B. Budget de risque bulle -----------------------------------------------------------
def test_methode_b_budget(ms, modele):
    mu, Sigma = ms
    part_client = float(dg.decomposition_risque(CLIENT, modele).loc["ia_tech", "part_risque"])
    budget = part_client / 2
    with warnings.catch_warnings():
        warnings.simplefilter("error")                       # pas de repli silencieux attendu ici
        w = po.min_tracking_error_budget(mu, Sigma, LIBRE, CLIENT, modele, {"ia_tech": budget})
    assert dg.decomposition_risque(w, modele).loc["ia_tech", "part_risque"] <= budget + 1e-4
    w_nul = po.min_tracking_error(mu, Sigma, replace_expo(modele), CLIENT)
    assert po.tracking_error(w, CLIENT, Sigma) < po.tracking_error(w_nul, CLIENT, Sigma)
    garde = po.min_tracking_error_budget(mu, Sigma, LIBRE, CLIENT, modele, {"ia_tech": 0.99})
    np.testing.assert_allclose(garde.values, _w(CLIENT).values, atol=1e-12)


def replace_expo(modele):
    return po.Constraints(w_max=1.0, expositions_max={"ia_tech": (modele.B["ia_tech"], 0.0)})


# --- Diagnostic complet ------------------------------------------------------------------
def test_rapport_complet(modele, ms, prix):
    _, Sigma = ms
    chocs = st.construire_chocs(prix, UNIV, st.ParamsStress(), modele)
    r = dg.rapport_complet(CLIENT, modele, Sigma, chocs, w_reference={"ACWI": 1.0})
    assert set(r) == {"facteurs", "decomposition", "blocs", "stress", "risque_actif"}
    assert {"perte", "perte_reference"} <= set(r["stress"].columns)


# --- Backtest des méthodes de suivi -------------------------------------------------------
PARAMS = bt.ParamsBacktest(fenetre_ans=2)


def _strategies(vues_vues=None):
    v = vues_vues or [bl.vue_facteur("ia_tech", -0.10, 0.5)]
    return {
        "A": bt.strategie_optimisee("min_tracking_error", UNIV, LIBRE, PARAMS, w_ref=CLIENT,
                                    plafonds_bulles={"ia_tech": 0.05}),
        "B": bt.strategie_optimisee("budget_risque_bulle", UNIV, LIBRE, PARAMS, w_ref=CLIENT,
                                    budgets_bulles={"ia_tech": 0.05}),
        "C": bt.strategie_optimisee("black_litterman", UNIV, LIBRE, PARAMS, w_ref=CLIENT, vues=v),
        "D": bt.strategie_optimisee("min_tracking_error", UNIV, LIBRE, PARAMS, w_ref=CLIENT,
                                    stress=st.ParamsStress(
                                        chocs_facteurs={"krach_ia": {"ia_tech": -0.4, "MARCHE": -0.15}},
                                        perte_max=0.12)),
        "E": bt.strategie_optimisee("hrp_remplacement", UNIV, LIBRE, PARAMS, w_ref=CLIENT,
                                    facteur="ia_tech", plafonds_bulles={"ia_tech": 0.05},
                                    seuil_beta_hrp=0.3),
    }


def test_backtest_methodes_de_suivi(prix):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = bt.simuler(prix, _strategies(), PARAMS, poids_depart=CLIENT)
    for m in "ABCDE":
        p = res["poids"][m]
        assert (p.sum(axis=1) - 1).abs().max() < 1e-9 and (p >= -1e-9).all().all()
        assert (p["SMH"] < CLIENT["SMH"]).all(), m
    assert set("ABCDE") <= set(res["metrics"].index)


def test_backtest_vues_ne_voient_que_le_passe(prix):
    vues_vues = []

    def vues(date, prix_passe):
        assert prix_passe.index[-1] <= date
        vues_vues.append(date)
        return [bl.vue_facteur("ia_tech", -0.10, 0.5)]

    strat = {"C": bt.strategie_optimisee("black_litterman", UNIV, LIBRE, PARAMS, w_ref=CLIENT, vues=vues)}
    ref = bt.simuler(prix, strat, PARAMS, poids_depart=CLIENT)
    assert len(vues_vues) == len(ref["dates_reequilibrage"])
    d = ref["dates_reequilibrage"][2]
    altere = prix.copy()
    altere.loc[altere.index > d] *= np.linspace(0.3, 3.0, len(altere.columns))
    alt = bt.simuler(altere, strat, PARAMS, poids_depart=CLIENT)
    pd.testing.assert_series_equal(ref["poids"]["C"].loc[d], alt["poids"]["C"].loc[d])


def test_parametres_manquants():
    with pytest.raises(ValueError, match="budgets_bulles"):
        bt.strategie_optimisee("budget_risque_bulle", UNIV, LIBRE, w_ref=CLIENT)
    with pytest.raises(ValueError, match="plafonds_bulles"):
        bt.strategie_optimisee("hrp_remplacement", UNIV, LIBRE, w_ref=CLIENT)
    with pytest.raises(ValueError, match="w_ref"):
        bt.strategie_optimisee("black_litterman", UNIV, LIBRE)
