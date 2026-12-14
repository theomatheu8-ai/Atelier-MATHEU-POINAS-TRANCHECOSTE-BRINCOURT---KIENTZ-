"""Étape 5 de l'issue #7 : modèle de risque inspiré de Barra."""
import numpy as np
import pandas as pd
import pytest

from portfolio_management import backtest as bt
from portfolio_management import diagnostic as dg
from portfolio_management import portfolio_opt as po
from portfolio_management import risque_factoriel as rf
from portfolio_management.selection_antibulle import composer_rendements

UNIV = ["AAPL", "MSFT", "SMH", "QQQ", "XOM", "JNJ", "PG", "TLT", "GLD", "ACWI"]
CLIENT = {"AAPL": 0.25, "MSFT": 0.25, "SMH": 0.20, "QQQ": 0.10, "ACWI": 0.20}


# --- 1. Catalogue de facteurs ETF ---------------------------------------------------
def test_facteurs_style_et_region(prix):
    rets = prix.pct_change().dropna()
    fac = dg.construire_facteurs(rets, bulles=("ia_tech", "momentum", "emergents"))
    assert list(fac.columns) == ["MARCHE", "ia_tech", "momentum", "emergents"]
    h = composer_rendements(rets[["MTUM", "SPY"]])
    pd.testing.assert_series_equal(fac["momentum"], (h["MTUM"] - h["SPY"]).loc[fac.index],
                                   check_names=False)
    with pytest.raises(KeyError, match="VLUE"):
        dg.construire_facteurs(rets, bulles=("valeur",))         # ETF absent des prix
    with pytest.raises(KeyError, match="inconnus"):
        dg.construire_facteurs(rets, bulles=("astrologie",))


# --- 2. Covariance réactive -----------------------------------------------------------
def test_ewma_demi_vie_infinie_egale_echantillon():
    X = np.random.default_rng(2).normal(size=(300, 3))
    S = rf.covariance_ewma(X, 1e12, 1e12, newey_west=0)
    np.testing.assert_allclose(S, np.cov(X, rowvar=False, bias=True), rtol=1e-8, atol=1e-12)


def test_ewma_reagit_a_un_choc_de_volatilite():
    rng = np.random.default_rng(3)
    X = np.vstack([rng.normal(0, 0.01, (250, 1)), rng.normal(0, 0.04, (20, 1))])
    vol_ewma = np.sqrt(rf.covariance_ewma(X, 13, 52)[0, 0])
    assert vol_ewma > 1.8 * X.std()                               # la fenêtre égale dilue le choc


def test_newey_west_augmente_la_variance_si_autocorrelation():
    rng = np.random.default_rng(4)
    e = rng.normal(size=2000)
    x = np.empty_like(e)
    x[0] = e[0]
    for t in range(1, len(e)):
        x[t] = 0.5 * x[t - 1] + e[t]
    X = x[:, None]
    assert rf.covariance_ewma(X, 1e12, 1e12, 3)[0, 0] > 1.5 * rf.covariance_ewma(X, 1e12, 1e12, 0)[0, 0]


def test_vra():
    rng = np.random.default_rng(5)
    calme = rng.normal(0, 0.01, (400, 4))
    assert rf.lambda_vra(calme, 13, 8) == pytest.approx(1.0, abs=0.2)
    choc = np.vstack([calme, rng.normal(0, 0.03, (10, 4))])
    assert rf.lambda_vra(choc, 13, 8) > 1.5
    # sans look-ahead : la prévision de t n'utilise pas f_t (λ calculé sur les seules dates passées)
    assert rf.lambda_vra(choc[:400], 13, 8) == pytest.approx(rf.lambda_vra(calme, 13, 8))


# --- 4. Rétrécissement du spécifique -----------------------------------------------------
def test_retrecissement_specifique():
    s = pd.Series({"A": 0.10, "B": 0.12, "C": 0.11, "D": 0.60})
    r = rf.retrecir_specifique(s, q=0.1)
    assert r["D"] < s["D"] and r["D"] > s.mean()                 # tiré vers la moyenne
    assert (r - s.mean()).abs().sum() < (s - s.mean()).abs().sum()
    pd.testing.assert_series_equal(rf.retrecir_specifique(s, q=0.0), s)
    egal = pd.Series(0.2, index=list("ABC"))
    pd.testing.assert_series_equal(rf.retrecir_specifique(egal), egal)
    g = pd.Series({"A": "x", "B": "x", "C": "y", "D": "y"})
    rg = rf.retrecir_specifique(s, g, q=0.1)
    assert rg["A"] != r["A"]                                      # moyenne de groupe différente


# --- Modèle complet ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def modeles(prix):
    rets = prix.pct_change().dropna()
    fac = dg.construire_facteurs(rets, bulles=("ia_tech", "tech", "momentum", "emergents"))
    r = composer_rendements(rets[UNIV]).dropna()
    return dg.modele_factoriel(r, fac), dg.modele_factoriel(r, fac, risque=rf.ParamsRisque())


def test_modele_barra_coherent(modeles):
    base, barra = modeles
    pd.testing.assert_frame_equal(base.B, barra.B)                # mêmes bêtas (MCO)
    assert np.all(np.linalg.eigvalsh(barra.sigma().values) > 0)  # Σ définie positive
    assert barra.infos["lambda_vra"] > 0 and base.infos["risque"] is None


# --- 3. Décomposition du risque actif ------------------------------------------------------
def test_decomposition_risque_actif(modeles):
    _, m = modeles
    ref = {"ACWI": 1.0}
    d = rf.decomposition_risque_actif(CLIENT, ref, m)
    a = (pd.Series(CLIENT).reindex(UNIV, fill_value=0) - pd.Series(ref).reindex(UNIV, fill_value=0))
    te = float(np.sqrt(a @ m.sigma() @ a))
    assert d["facteurs"].attrs["TE"] == pytest.approx(te)
    assert d["facteurs"]["part_TE"].sum() == pytest.approx(1.0)
    assert d["titres"]["contrib_TE"].sum() == pytest.approx(te)
    f = d["facteurs"].drop("specifique")
    np.testing.assert_allclose(f["contrib_variance"] / te,                       # x-sigma-rho
                               f["expo_active"] * f["vol_facteur"] * f["correlation"], rtol=1e-9)
    assert d["familles"].sum() == pytest.approx(1.0)
    assert set(d["familles"].index) <= {"marche", "bulle", "style", "region", "specifique"}
    assert d["facteurs"].index[0] in ("ia_tech", "tech", "MARCHE", "momentum")   # risque actif = tech


def test_decomposition_sans_ecart(modeles):
    _, m = modeles
    d = rf.decomposition_risque_actif(CLIENT, CLIENT, m)
    assert d["facteurs"].attrs["TE"] == 0.0 and d["titres"].empty


# --- Backtest ----------------------------------------------------------------------------
def test_backtest_covariance_factorielle_barra(prix):
    params = bt.ParamsBacktest(fenetre_ans=2, covariance="factorielle", risque=rf.ParamsRisque(),
                               facteurs_risque=("momentum", "emergents"))
    strat = {"A": bt.strategie_optimisee("min_tracking_error", UNIV, po.Constraints(w_max=1.0), params,
                                         w_ref=CLIENT, plafonds_bulles={"ia_tech": 0.05})}
    ref = bt.simuler(prix, strat, params, poids_depart=CLIENT)
    p = ref["poids"]["A"]
    assert (p.sum(axis=1) - 1).abs().max() < 1e-9 and (p["SMH"] < CLIENT["SMH"]).all()
    d = ref["dates_reequilibrage"][2]
    altere = prix.copy()
    altere.loc[altere.index > d] *= np.linspace(0.3, 3.0, len(altere.columns))
    alt = bt.simuler(altere, strat, params, poids_depart=CLIENT)
    pd.testing.assert_series_equal(ref["poids"]["A"].loc[d], alt["poids"]["A"].loc[d])
    with pytest.raises(ValueError, match="covariance"):
        bt.strategie_optimisee("min_variance", UNIV, po.Constraints(), bt.ParamsBacktest(covariance="x"))
