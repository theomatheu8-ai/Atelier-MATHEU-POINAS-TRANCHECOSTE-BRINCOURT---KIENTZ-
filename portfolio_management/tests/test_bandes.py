"""Étape 2 de l'issue #7 : bandes de tolérance (contrôle à chaque date, traitement si besoin)."""
import numpy as np
import pandas as pd
import pytest

from portfolio_management import backtest as bt
from portfolio_management import portfolio_opt as po

UNIV = ["AAPL", "MSFT", "SMH", "QQQ", "XOM", "JNJ", "PG", "TLT", "GLD", "ACWI"]
CLIENT = {"AAPL": 0.25, "MSFT": 0.25, "SMH": 0.20, "QQQ": 0.10, "ACWI": 0.20}
PARAMS = bt.ParamsBacktest(fenetre_ans=2, frequence_reequilibrage="M")    # contrôle mensuel


def _suivi(bandes=None, cap=0.05):
    return bt.strategie_optimisee("min_tracking_error", UNIV, po.Constraints(w_max=1.0), PARAMS,
                                  w_ref=CLIENT, plafonds_bulles={"ia_tech": cap}, bandes=bandes)


# --- Règles de déclenchement (unitaires) -------------------------------------------
def test_regle_5_25():
    b = bt.ParamsBandes(bande_poids=0.05, bande_relative=0.25, bande_min=0.005, bande_expo=None)
    cible = pd.Series({"A": 0.40, "B": 0.08, "C": 0.52})
    assert bt._ecarts_poids(pd.Series({"A": 0.44, "B": 0.09, "C": 0.47}), cible, b) == []
    # B : 0,08 → 0,11 = 3 points < 5 mais > 25 % × 8 % = 2 points → déclenche
    motifs = bt._ecarts_poids(pd.Series({"A": 0.40, "B": 0.11, "C": 0.49}), cible, b)
    assert len(motifs) == 1 and motifs[0].startswith("poids B")


def test_plancher_ignore_les_miettes():
    b = bt.ParamsBandes(bande_poids=0.05, bande_relative=0.25, bande_min=0.005, bande_expo=None)
    cible = pd.Series({"A": 0.0, "B": 1.0})
    assert bt._ecarts_poids(pd.Series({"A": 0.004, "B": 0.996}), cible, b) == []
    assert bt._ecarts_poids(pd.Series({"A": 0.006, "B": 0.994}), cible, b) != []


def test_declencheur_exposition():
    b = bt.ParamsBandes(bande_expo=0.02)
    betas = pd.Series({"A": 1.0, "B": 0.0})
    w = pd.Series({"A": 0.13, "B": 0.87})
    assert bt._ecarts_expo(w, {"ia": (betas, 0.10)}, b) != []                  # 0,13 > 0,12
    assert bt._ecarts_expo(w * 0 + [0.11, 0.89], {"ia": (betas, 0.10)}, b) == []


# --- Backtest -------------------------------------------------------------------------
@pytest.fixture(scope="module")
def runs(prix):
    strat = {
        "sans_bandes": _suivi(),
        "bandes_nulles": _suivi(bt.ParamsBandes(bande_poids=0.0, bande_relative=None,
                                                bande_min=0.0, bande_expo=0.0)),
        "bandes_5_25": _suivi(bt.ParamsBandes()),
        "bandes_larges": _suivi(bt.ParamsBandes(bande_poids=1.0, bande_relative=None, bande_expo=10.0)),
        "client_bandes": bt.avec_bandes(bt.strategie_fixe(CLIENT), bt.ParamsBandes()),
        "client_reequilibre": bt.strategie_fixe(CLIENT),
    }
    return bt.simuler(prix, strat, PARAMS, poids_depart=CLIENT)


def test_bandes_nulles_equivalent_sans_bandes(runs):
    pd.testing.assert_frame_equal(runs["poids"]["sans_bandes"], runs["poids"]["bandes_nulles"])
    pd.testing.assert_series_equal(runs["nav"]["sans_bandes"], runs["nav"]["bandes_nulles"],
                                   check_names=False)


def test_bandes_larges_un_seul_ordre(runs):
    m = runs["metrics"]
    assert m.loc["bandes_larges", "nb_transactions"] == 1
    assert runs["declenchements"]["bandes_larges"].iloc[0] == "premier investissement"


def test_bandes_reduisent_rotation_et_transactions(runs):
    m = runs["metrics"]
    n_dates = len(runs["dates_reequilibrage"])
    assert m.loc["sans_bandes", "nb_transactions"] == n_dates
    assert m.loc["bandes_5_25", "nb_transactions"] < n_dates
    assert m.loc["bandes_5_25", "turnover_annuel"] < m.loc["sans_bandes", "turnover_annuel"]
    assert m.loc["client_bandes", "nb_transactions"] < m.loc["client_reequilibre", "nb_transactions"]


def test_journal_motifs(runs):
    j = runs["declenchements"]["bandes_5_25"]
    assert len(j) == len(runs["dates_reequilibrage"])
    traites = runs["turnover"]["bandes_5_25"].dropna()
    traites = traites[traites > 1e-9].index
    assert all(j[d] != "" for d in traites)                    # chaque ordre a un motif
    assert all(j[d] == "" for d in j.index.difference(traites))
    assert "client_reequilibre" not in runs["declenchements"]


def test_bandes_sans_look_ahead(prix):
    strat = {"b": _suivi(bt.ParamsBandes())}
    ref = bt.simuler(prix, strat, PARAMS, poids_depart=CLIENT)
    d = ref["poids"]["b"].index[1]
    altere = prix.copy()
    altere.loc[altere.index > d] *= np.linspace(0.3, 3.0, len(altere.columns))
    alt = bt.simuler(altere, strat, PARAMS, poids_depart=CLIENT)
    pd.testing.assert_series_equal(ref["poids"]["b"].loc[d], alt["poids"]["b"].loc[d])
    avant = ref["declenchements"]["b"].loc[:d]
    pd.testing.assert_series_equal(avant, alt["declenchements"]["b"].loc[:d])
