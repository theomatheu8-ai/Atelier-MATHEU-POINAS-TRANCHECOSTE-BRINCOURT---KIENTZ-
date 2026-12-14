"""Étape 1 de l'issue #7 : diagnostic factoriel de sur-exposition + méthode A
(tracking error minimale sous plafond d'exposition aux bulles)."""
import numpy as np
import pandas as pd
import pytest

from portfolio_management import backtest as bt
from portfolio_management import diagnostic as dg
from portfolio_management import portfolio_opt as po
from portfolio_management.selection_antibulle import composer_rendements

UNIV = ["AAPL", "MSFT", "SMH", "QQQ", "XOM", "JNJ", "PG", "TLT", "GLD", "ACWI"]
CLIENT = {"AAPL": 0.25, "MSFT": 0.25, "SMH": 0.20, "QQQ": 0.10, "ACWI": 0.20}   # chargé en tech/IA
DEFENSIF = {"JNJ": 0.25, "PG": 0.25, "TLT": 0.25, "GLD": 0.25}


@pytest.fixture(scope="module")
def modele(prix):
    rets = prix.pct_change().dropna()
    fac = dg.construire_facteurs(rets, bulles=("ia_tech", "tech", "petrole"))
    return dg.modele_factoriel(composer_rendements(rets[UNIV]).dropna(), fac)


@pytest.fixture(scope="module")
def entrees(prix, modele):
    rets = prix.pct_change().dropna()[UNIV]
    mu, Sigma = po.estimate_inputs(composer_rendements(rets).dropna(), periodes=52)
    return mu, Sigma


# --- Modèle factoriel -------------------------------------------------------------
def test_modele_factoriel_retrouve_les_betas():
    rng = np.random.default_rng(1)
    idx = pd.date_range("2015-01-02", periods=520, freq="W-FRI")
    f = pd.DataFrame(rng.normal(0, 0.02, (520, 2)), index=idx, columns=["MARCHE", "bulle"])
    B = pd.DataFrame({"MARCHE": [1.0, 0.5], "bulle": [1.5, -0.3]}, index=["A", "B"])
    r = f @ B.T + rng.normal(0, 0.005, (520, 2))
    m = dg.modele_factoriel(r, f)
    np.testing.assert_allclose(m.B.values, B.values, atol=0.05)
    assert (m.r2 > 0.8).all()


def test_parts_de_risque_somment_a_un(modele):
    d = dg.decomposition_risque(CLIENT, modele)
    assert d["part_risque"].sum() == pytest.approx(1.0)
    vol_modele = np.sqrt(pd.Series(CLIENT).reindex(UNIV, fill_value=0) @ modele.sigma()
                         @ pd.Series(CLIENT).reindex(UNIV, fill_value=0))
    assert d.attrs["volatilite"] == pytest.approx(vol_modele)


def test_diagnostic_alerte_sur_portefeuille_tech(modele):
    diag = dg.diagnostic(CLIENT, modele, bulles=["ia_tech"], seuil_part=0.10,
                         w_reference={"ACWI": 1.0}, seuil_ecart_expo=0.10)
    assert diag.loc["ia_tech", "alerte"]
    assert diag.loc["ia_tech", "exposition"] > diag.loc["ia_tech", "exposition_ref"]
    calme = dg.diagnostic(DEFENSIF, modele, bulles=["ia_tech"], seuil_part=0.10,
                          w_reference={"ACWI": 1.0}, seuil_ecart_expo=0.10)
    assert not calme.loc["ia_tech", "alerte"]


def test_diagnostic_actif_inconnu(modele):
    with pytest.raises(KeyError, match="NVDA"):
        dg.decomposition_risque({"NVDA": 1.0}, modele)


# --- Méthode A : tracking error minimale ------------------------------------------
def test_sans_contrainte_active_on_garde_le_client(entrees):
    mu, Sigma = entrees
    w = po.min_tracking_error(mu, Sigma, po.Constraints(w_max=1.0), CLIENT)
    expected = pd.Series(CLIENT).reindex(UNIV, fill_value=0.0)
    np.testing.assert_allclose(w.reindex(UNIV).values, expected.values, atol=1e-5)


def test_plafond_bulle_respecte_au_moindre_ecart(entrees, modele):
    mu, Sigma = entrees
    beta = modele.B["ia_tech"]
    expo_client = float(beta.reindex(UNIV, fill_value=0) @ pd.Series(CLIENT).reindex(UNIV, fill_value=0))
    cap = expo_client / 3
    c = po.Constraints(w_max=1.0, expositions_max={"ia_tech": (beta, cap)})
    w = po.min_tracking_error(mu, Sigma, c, CLIENT)
    assert float(beta.reindex(w.index) @ w) <= cap + 1e-6
    assert float(beta.reindex(w.index) @ w) == pytest.approx(cap, abs=1e-4)   # contrainte active
    # plus proche du client que la variance minimale sous la même contrainte
    w_mv = po.min_variance(mu, Sigma, c)
    assert po.tracking_error(w, CLIENT, Sigma) < po.tracking_error(w_mv, CLIENT, Sigma)


def test_rotation_insuffisante_message_clair(entrees, modele):
    mu, Sigma = entrees
    beta = modele.B["ia_tech"]
    c = po.Constraints(w_max=1.0, expositions_max={"ia_tech": (beta, 0.0)})
    with pytest.raises(RuntimeError, match="turnover_max"):
        po.min_tracking_error(mu, Sigma, c, CLIENT, turnover_max=0.05)


def test_rotation_bornee_et_penalisee(entrees, modele):
    mu, Sigma = entrees
    beta = modele.B["ia_tech"]
    c = po.Constraints(w_max=1.0, expositions_max={"ia_tech": (beta, 0.0)})
    libre = po.min_tracking_error(mu, Sigma, c, CLIENT)
    w0 = pd.Series(CLIENT).reindex(UNIV, fill_value=0.0)
    rot_libre = float((libre - w0).abs().sum())
    borne = po.min_tracking_error(mu, Sigma, c, CLIENT, turnover_max=rot_libre * 1.5)
    assert float((borne - w0).abs().sum()) <= rot_libre * 1.5 + 1e-5
    penal = po.min_tracking_error(mu, Sigma, c, CLIENT, cout_rotation=0.05)
    assert float((penal - w0).abs().sum()) <= rot_libre + 1e-6


def test_client_hors_univers(entrees):
    mu, Sigma = entrees
    with pytest.raises(ValueError, match="NVDA"):
        po.min_tracking_error(mu, Sigma, po.Constraints(w_max=1.0), {"NVDA": 0.5, "ACWI": 0.5})


# --- Backtest de la méthode A -----------------------------------------------------
def _strat_suivi(params, cap=0.05):
    return bt.strategie_optimisee("min_tracking_error", UNIV, po.Constraints(w_max=1.0), params,
                                  w_ref=CLIENT, plafonds_bulles={"ia_tech": cap})


def test_backtest_suivi_client(prix):
    params = bt.ParamsBacktest(fenetre_ans=2)
    strat = bt.strategies_reference(CLIENT)
    strat["suivi_anti_bulle"] = _strat_suivi(params)
    res = bt.simuler(prix, strat, params, poids_depart=CLIENT)
    assert "benchmark_personnalise" not in res["nav"]
    assert res["couts"]["initial_buy_hold"].iloc[0] == 0.0
    p = res["poids"]["suivi_anti_bulle"]
    assert (p.sum(axis=1) - 1).abs().max() < 1e-9
    assert (p["SMH"] < CLIENT["SMH"]).all()                 # la bulle est allégée à chaque date


def test_backtest_suivi_sans_look_ahead(prix):
    params = bt.ParamsBacktest(fenetre_ans=2)
    strat = {"suivi": _strat_suivi(params)}
    ref = bt.simuler(prix, strat, params, poids_depart=CLIENT)
    d = ref["dates_reequilibrage"][2]
    altere = prix.copy()
    altere.loc[altere.index > d] *= np.linspace(0.3, 3.0, len(altere.columns))
    alt = bt.simuler(altere, strat, params, poids_depart=CLIENT)
    pd.testing.assert_series_equal(ref["poids"]["suivi"].loc[d], alt["poids"]["suivi"].loc[d])
