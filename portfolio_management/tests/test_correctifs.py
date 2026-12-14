"""Tests des correctifs de l'issue #7 sur données synthétiques (hors ligne, déterministes).
Lancer depuis la racine du dépôt : python -m pytest portfolio_management/tests"""
import io
import warnings

import numpy as np
import pandas as pd
import pytest

from portfolio_management import backtest as bt
from portfolio_management import portfolio_opt as po
from portfolio_management.config import RF_ANNUEL
from portfolio_management.lookthrough import (LookThrough, _with_residual, ishares_to_yahoo,
                                              load_ishares_csv)
from portfolio_management.selection_antibulle import composer_rendements

UNIV = ["AAPL", "MSFT", "XOM", "JNJ", "PG", "TLT", "GLD", "ACWI"]


@pytest.fixture(scope="module")
def entrees(prix):
    rets = prix.pct_change().dropna()
    hebdo = composer_rendements(rets).dropna()
    mu, Sigma = po.estimate_inputs(hebdo, periodes=52)
    univ = list(UNIV)
    return rets[univ], mu[univ], Sigma.loc[univ, univ]


# --- 1. Fréquences ------------------------------------------------------------
def test_composition_hebdo_exacte():
    idx = pd.bdate_range("2024-01-01", periods=10)          # lundi 1er -> vendredi 12
    r = pd.Series(0.01, index=idx)
    h = composer_rendements(r, "W-FRI")
    assert h.iloc[0] == pytest.approx(1.01**5 - 1)


def test_bubble_exposure_hebdo_bifactoriel(prix):
    rets = prix.pct_change().dropna()
    f = rets["SMH"] - rets["ACWI"]
    expo = po.bubble_exposure(rets[["AAPL", "XOM"]], f, rets["ACWI"])
    assert {"beta_bulle", "beta_marche", "lambda_bulle"} <= set(expo.columns)
    assert expo.loc["AAPL", "n_obs"] < 300                    # ~260 semaines, pas ~1300 jours
    assert expo.loc["AAPL", "beta_bulle"] > expo.loc["XOM", "beta_bulle"]


# --- 2. rf --------------------------------------------------------------------
def test_rf_par_defaut_2pct():
    import inspect
    for fn in (po.max_sharpe, po.portfolio_stats, po.run_all):
        assert inspect.signature(fn).parameters["rf"].default == RF_ANNUEL == 0.02


# --- 3. Plafonds sectoriels sur l'exposition totale -----------------------------
def _lookthrough_acwi():
    top = pd.DataFrame({"ticker": ["AAPL", "MSFT"], "name": ["Apple", "Microsoft"],
                        "sector": ["Information Technology"] * 2, "weight": [0.045, 0.04]})
    sect = pd.Series({"Information Technology": 0.25, "Energy": 0.05, "Health Care": 0.10,
                      "Consumer Staples": 0.06, "Financials": 0.54})
    return LookThrough(holdings={"ACWI": _with_residual(top, sect, "ACWI")})


def test_plafond_sectoriel_compte_la_part_tech_de_l_acwi(entrees):
    _, mu, Sigma = entrees
    secteurs = pd.Series({"AAPL": "Information Technology", "MSFT": "Information Technology",
                          "XOM": "Energy", "JNJ": "Health Care", "PG": "Consumer Staples",
                          "TLT": "Obligations", "GLD": "Or"})
    E = _lookthrough_acwi().sector_matrix(["ACWI"])
    assert E.loc["ACWI", "Information Technology"] == pytest.approx(0.25)
    c = po.Constraints(w_max=0.5, fixed={"AAPL": 0.30, "ACWI": 0.30}, sectors=secteurs,
                       sector_caps={"Information Technology": 0.40}, sector_exposure=E)
    w = po.min_variance(mu, Sigma, c)
    tech_total = w["AAPL"] + w["MSFT"] + 0.25 * w["ACWI"]
    assert tech_total <= 0.40 + 1e-6
    # 0,30 AAPL imposé + 0,25 × 0,30 ACWI imposé = 0,375 de tech : un plafond à 0,36 n'est
    # infaisable que si la part tech de l'ACWI est comptée (sans transparence : 0,30 ≤ 0,36).
    c_serre = po.Constraints(**{**c.__dict__, "sector_caps": {"Information Technology": 0.36}})
    with pytest.raises(RuntimeError):
        po.min_variance(mu, Sigma, c_serre)


# --- 4. Tickers iShares -> Yahoo ------------------------------------------------
@pytest.mark.parametrize("brut, place, attendu", [
    ("BRKB", "New York Stock Exchange Inc.", "BRK-B"),
    ("BFB", "New York Stock Exchange Inc.", "BF-B"),
    ("BRK.B", None, "BRK-B"),
    ("GOOGL", "NASDAQ", "GOOGL"),
    ("700", "Hong Kong Exchanges And Clearing Ltd", "0700.HK"),
    ("7203", "Tokyo Stock Exchange", "7203.T"),
    ("MC", "Nyse Euronext - Euronext Paris", "MC.PA"),
])
def test_ishares_to_yahoo(brut, place, attendu):
    assert ishares_to_yahoo(brut, place) == attendu


def test_load_ishares_csv_mappe_les_classes():
    csv = ("iShares MSCI ACWI ETF\nFund Holdings as of,\"Dec 12, 2026\"\n\n"
           "Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Exchange\n"
           "AAPL,APPLE INC,Information Technology,Equity,\"1,000\",4.50,NASDAQ\n"
           "BRKB,BERKSHIRE HATHAWAY INC CLASS B,Financials,Equity,500,0.70,New York Stock Exchange Inc.\n"
           "USD,USD CASH,Cash and/or Derivatives,Cash,10,0.10,-\n")
    h = load_ishares_csv(io.StringIO(csv))
    assert set(h["ticker"]) == {"AAPL", "BRK-B"}


def test_transparence_apple_33_72():
    top = pd.DataFrame({"ticker": ["AAPL"], "name": ["Apple"],
                        "sector": ["Information Technology"], "weight": [0.0532]})
    lt = LookThrough(holdings={"ACWI": _with_residual(top, pd.Series({"Information Technology": 1.0}), "ACWI")})
    tot = lt.by_security(pd.Series({"AAPL": 0.30, "ACWI": 0.70})).loc["AAPL", "total"]
    assert tot == pytest.approx(0.30 + 0.70 * 0.0532, abs=1e-12)        # 33,724 %


# --- 5. Positions imposées exactes ----------------------------------------------
@pytest.mark.parametrize("methode", ["min_variance", "max_sharpe", "risk_parity", "min_cvar"])
def test_position_imposee_exacte(entrees, methode):
    rets, mu, Sigma = entrees
    c = po.Constraints(w_max=0.15, fixed={"AAPL": 0.30})
    args = (rets,) if methode == "min_cvar" else ()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        w = getattr(po, methode)(mu, Sigma, c, *args)
    assert w["AAPL"] == 0.30                                  # égalité exacte
    assert w.sum() == pytest.approx(1.0, abs=1e-12)
    assert (w >= 0).all() and (w.drop("AAPL") <= 0.15 + 1e-6).all()


def test_contradictions_explicites(entrees):
    _, mu, Sigma = entrees
    with pytest.raises(ValueError, match="w_max"):
        po.min_variance(mu, Sigma, po.Constraints(w_max=0.10))          # 8 × 10 % < 100 %
    with pytest.raises(ValueError, match="absentes"):
        po.min_variance(mu, Sigma, po.Constraints(w_max=0.5, fixed={"NVDA": 0.1}))


# --- 6. risk_parity ne renvoie plus de solution invalide en silence ---------------
def test_risk_parity_infaisable_leve(entrees):
    _, mu, Sigma = entrees
    c = po.Constraints(w_max=0.5, fixed={"AAPL": 0.30}, mu_min=5.0)     # 500 %/an impossible
    with pytest.raises((RuntimeError, ValueError)):
        po.risk_parity(mu, Sigma, c)


def test_risk_parity_non_convergence_avertit(entrees, monkeypatch):
    _, mu, Sigma = entrees
    vrai_minimize = po.minimize

    def minimize_tronque(*a, **k):
        k["options"] = {"maxiter": 1}
        return vrai_minimize(*a, **k)

    monkeypatch.setattr(po, "minimize", minimize_tronque)
    with pytest.warns(UserWarning, match="risk_parity"):
        w = po.risk_parity(mu, Sigma, po.Constraints(w_max=0.5, fixed={"AAPL": 0.30}))
    assert w["AAPL"] == 0.30


# --- 7. Backtest glissant ---------------------------------------------------------
def _strategies(params):
    univ = list(UNIV)
    c = po.Constraints(w_max=0.25, fixed={"AAPL": 0.30}, beta_max=0.3)
    strat = bt.strategies_reference({"AAPL": 1.0}, {"AAPL": 0.30})
    strat["min_variance"] = bt.strategie_optimisee("min_variance", univ, c, params)
    return strat


def test_backtest_tourne_et_compare(prix):
    params = bt.ParamsBacktest(fenetre_ans=2)
    res = bt.simuler(prix, _strategies(params), params, poids_depart={"AAPL": 1.0})
    assert {"initial_buy_hold", "ACWI", "benchmark_personnalise", "min_variance"} <= set(res["nav"])
    assert res["nav"].index[0] == res["dates_reequilibrage"][0]
    assert (res["poids"]["min_variance"]["AAPL"] == 0.30).all()
    # liquidation initiale de 70 % d'AAPL payée : turnover = 1,4 -> 14 pb
    assert res["couts"]["min_variance"].iloc[0] == pytest.approx(1.4 * 10 / 1e4, rel=1e-6)
    assert res["couts"]["initial_buy_hold"].iloc[0] == 0.0
    assert "sharpe" in res["metrics"].columns


def test_backtest_sans_look_ahead(prix):
    params = bt.ParamsBacktest(fenetre_ans=2)
    univ = list(UNIV)
    c = po.Constraints(w_max=0.25, fixed={"AAPL": 0.30}, beta_max=0.3)
    strat = {"mv": bt.strategie_optimisee("min_variance", univ, c, params)}
    ref = bt.simuler(prix, strat, params)
    d = ref["dates_reequilibrage"][2]
    altere = prix.copy()
    altere.loc[altere.index > d] *= np.linspace(0.3, 3.0, len(altere.columns))   # futur faussé
    alt = bt.simuler(altere, strat, params)
    pd.testing.assert_series_equal(ref["poids"]["mv"].loc[d], alt["poids"]["mv"].loc[d])
    assert not ref["poids"]["mv"].iloc[-1].equals(alt["poids"]["mv"].iloc[-1])


def test_calendrier_decale():
    idx = pd.bdate_range("2024-01-01", "2024-12-31")
    d0 = bt.dates_reequilibrage(idx, "Q", 0)
    d10 = bt.dates_reequilibrage(idx, "Q", 10)
    assert len(d0) == len(d10) == 4
    assert (d10 > d0).all()
