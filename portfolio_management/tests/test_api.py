"""Adaptateur JSON (portfolio_management/api.py) : contrats d'entrée / sortie, sur prix simulés."""
import json

import pytest

from portfolio_management import api

CLIENT = {"AAPL": 0.25, "MSFT": 0.25, "SMH": 0.20, "QQQ": 0.10, "ACWI": 0.20}
UNIV = ["AAPL", "MSFT", "SMH", "QQQ", "ACWI", "XOM", "JNJ", "PG", "TLT", "GLD"]
BASE = {"source_prix": "demo", "date_debut": "2019-01-01", "date_fin": "2023-12-29",
        "portefeuille": CLIENT, "univers": UNIV}


def _json(res):
    """La réponse doit passer en JSON strict (pas de NaN)."""
    return json.loads(json.dumps(res, allow_nan=False))


@pytest.fixture(autouse=True)
def cache_temporaire(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "CACHE_BACKTEST", str(tmp_path / "bt"))


def test_catalogue():
    c = _json(api.catalogue())
    assert "min_tracking_error" in c["methodes_suivi"] and "ia_tech" in c["facteurs"]
    assert c["unites"]["poids"].startswith("fraction")


def test_diagnostic():
    r = _json(api.diagnostic({**BASE, "facteurs_style": [], "stress": {
        "chocs_facteurs": {"krach_ia_50": {"ia_tech": -0.5}}}}))
    assert {a["facteur"] for a in r["alertes"]} == {"ia_tech", "tech", "petrole"}
    assert "krach_ia_50" in {s["scenario"] for s in r["stress"]}
    assert r["risque_actif"]["tracking_error"] > 0
    assert sum(f["part_TE"] for f in r["risque_actif"]["facteurs"]) == pytest.approx(1.0)
    assert r["meta"]["source_prix"].startswith("Données simulées")
    assert r["meta"]["unites"]["pertes"]


@pytest.mark.parametrize("methode, extra", [
    ("min_tracking_error", {"plafonds_bulles": {"ia_tech": 0.05}}),
    ("budget_risque_bulle", {"budgets_bulles": {"ia_tech": 0.05}}),
    ("black_litterman", {"vues": [{"facteur": "ia_tech", "rendement": -0.10, "confiance": 0.5}]}),
    ("hrp_remplacement", {"facteur": "ia_tech", "plafonds_bulles": {"ia_tech": 0.15}, "seuil_beta_hrp": 0.3}),
    ("min_tracking_error", {"stress": {"chocs_facteurs": {"krach": {"ia_tech": -0.4}}, "perte_max": 0.15}}),
    ("min_variance", {"contraintes": {"w_max": 0.3}}),
])
def test_optimiser_toutes_methodes(methode, extra):
    r = _json(api.optimiser({**BASE, "methode": methode, **extra}))
    assert sum(p["cible"] for p in r["poids"]) == pytest.approx(1.0, abs=1e-6)
    assert all(p["cible"] >= -1e-9 for p in r["poids"])
    assert 0 <= r["rotation"] <= 1
    assert r["meta"]["note"].startswith("Estimation ex ante")


def test_optimiser_positions_imposees():
    r = _json(api.optimiser({**BASE, "plafonds_bulles": {"ia_tech": 0.2},
                             "contraintes": {"positions_imposees": {"AAPL": 0.25}}}))
    assert next(p["cible"] for p in r["poids"] if p["ticker"] == "AAPL") == pytest.approx(0.25)


def test_backtest_et_cache():
    req = {**BASE, "fenetre_ans": 2, "strategies": [
        {"nom": "anti_bulle", "methode": "min_tracking_error", "plafonds_bulles": {"ia_tech": 0.05},
         "bandes": {"bande_poids": 0.05}}]}
    r = _json(api.backtester(req))
    noms = {m["strategie"] for m in r["metrics"]}
    assert {"initial_buy_hold", "initial_reequilibre", "ACWI", "anti_bulle"} <= noms
    assert r["nav"][0]["anti_bulle"] == pytest.approx(1.0, abs=0.01)
    assert r["meta"]["depuis_cache"] is False
    assert api.backtester(req)["meta"]["depuis_cache"] is True


@pytest.mark.parametrize("req, message", [
    ({"portefeuille": {"AAPL": 0.5}}, "somme"),
    ({"portefeuille": {"AAPL": -0.5, "MSFT": 1.5}}, "courte"),
    ({"portefeuille": CLIENT, "methode": "magie"}, "inconnue"),
    ({"portefeuille": CLIENT, "plafonds_bulles": {"astrologie": 0.1}}, "inconnus"),
    ({"portefeuille": CLIENT, "source_prix": "bloomberg"}, "source_prix"),
])
def test_requetes_invalides(req, message):
    with pytest.raises(api.ErreurRequete, match=message):
        api.optimiser({"date_fin": "2023-12-29", "source_prix": "demo", **req})


def test_infaisable_message_clair():
    # seule la rotation bloque : le message nomme turnover_max
    with pytest.raises(api.ErreurCalcul, match="turnover_max"):
        api.optimiser({**BASE, "plafonds_bulles": {"ia_tech": 0.2}, "turnover_max": 0.01})
    # impossible quoi qu'il arrive : message général sur les contraintes incompatibles
    with pytest.raises(api.ErreurCalcul, match="incompatibles"):
        api.optimiser({**BASE, "plafonds_bulles": {"ia_tech": -5.0}})


def test_selection():
    r = _json(api.selectionner({**BASE, "exclus": ["AAPL"], "n_retenus": 3}))
    tickers = [s["ticker"] for s in r["scores"]]
    assert "AAPL" not in tickers and sum(s["retenu"] for s in r["scores"]) == 3
