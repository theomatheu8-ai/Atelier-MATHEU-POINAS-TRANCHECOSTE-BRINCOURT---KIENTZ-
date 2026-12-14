"""Données synthétiques partagées par les tests (hors ligne, déterministes)."""
import numpy as np
import pandas as pd
import pytest

TICKERS = ["AAPL", "MSFT", "XOM", "JNJ", "PG", "TLT", "GLD", "ACWI", "SMH", "QQQ", "XLE", "SPY", "MTUM", "EEM"]


@pytest.fixture(scope="module")
def prix():
    """5 ans de prix quotidiens : un facteur marché + un facteur tech + bruit."""
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2019-01-01", "2023-12-29")
    n = len(idx)
    mkt = rng.normal(0.0004, 0.010, n)
    tech = rng.normal(0.0002, 0.008, n)
    expo = {"AAPL": (1.1, 0.9), "MSFT": (1.0, 0.8), "XOM": (0.9, -0.4), "JNJ": (0.6, -0.2),
            "PG": (0.5, -0.2), "TLT": (-0.2, -0.1), "GLD": (0.1, 0.0), "ACWI": (1.0, 0.0),
            "SMH": (1.3, 1.5), "QQQ": (1.1, 0.8), "XLE": (0.9, -0.5),
            "SPY": (1.0, 0.1), "MTUM": (1.1, 0.6), "EEM": (0.9, -0.1)}
    r = {t: 0.0002 + bm * mkt + bt_ * tech + rng.normal(0, 0.008, n) for t, (bm, bt_) in expo.items()}
    return 100 * (1 + pd.DataFrame(r, index=idx)).cumprod()


