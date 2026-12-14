import unittest
from unittest.mock import patch

from backend.holdings import ishares_rows
from backend.news_exclusion import evaluate_exclusions


class FundTests(unittest.TestCase):
    def test_local_codes_require_country_and_equity(self):
        day, positions = ishares_rows(b'''Fund
Fund Holdings as of,"Dec 11, 2026"
Ticker,Asset Class,Weight (%),Location
7203,Equity,4.2,Japan
7203,Equity,0.2,Saudi Arabia
AAPL,Equity,5.24,United States
AAPL,Futures,0.7,United States
''')
        self.assertEqual(day.isoformat(), "2026-12-11")
        self.assertEqual(positions, [("7203.T", 4.2), (None, .2), ("AAPL", 5.24), (None, .7)])

    @patch("backend.news_exclusion._NEWS_CACHE", {"data": None})
    @patch("backend.news_exclusion.classify_news_batch", side_effect=lambda rows, _: rows)
    @patch("backend.news_exclusion.fetch_live_news")
    def test_offline_snapshot_is_independent_of_rss_cache(self, fetch, classify):
        fetch.return_value = [{"ticker": "7203.T", "title": "Fraud",
                               "category": "earnings_credit", "source": "Reuters"}]
        offline = evaluate_exclusions(use_live=False)
        live = evaluate_exclusions(selected_risks=["earnings_credit"], use_live=True)
        self.assertEqual(live["feed"], "rss")
        self.assertEqual(live["excluded_tickers"][0]["ticker"], "7203.T")
        self.assertEqual(offline["feed"], "sample")
        self.assertEqual(evaluate_exclusions(use_live=False), offline)
        fetch.assert_called_once()
