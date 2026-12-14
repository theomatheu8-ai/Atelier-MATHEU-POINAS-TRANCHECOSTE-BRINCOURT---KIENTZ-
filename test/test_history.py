import unittest

from backend.history import align, parse_prices


class HistoryTests(unittest.TestCase):
    def test_require_adjusted_usd_closes(self):
        result = {
            "meta": {"symbol": "AAPL", "currency": "USD"},
            "timestamp": [86400, 172800, 259200],
            "indicators": {"adjclose": [{"adjclose": [10, None, 12]}]},
        }
        self.assertEqual(parse_prices("AAPL", result), {"1970-01-02": 10, "1970-01-04": 12})
        result["meta"]["currency"] = "EUR"
        with self.assertRaises(ValueError):
            parse_prices("AAPL", result)

    def test_common_sessions_only(self):
        a = {str(i): i + 1 for i in range(3400)}
        b = {str(i): i + 2 for i in range(1, 3400)}
        aligned = align({"A": a, "B": b})
        self.assertEqual(len(aligned["dates"]), 3399)
        self.assertNotIn("0", aligned["dates"])
        self.assertEqual(aligned["prices"]["A"][0], 2)
        with self.assertRaises(ValueError):
            align({"A": a, "B": {}})
