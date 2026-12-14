import unittest
from backend.news_exclusion import evaluate_exclusions

class TestNewsExclusion(unittest.TestCase):
    def test_exclusion_logic(self):
        result = evaluate_exclusions(selected_risks=["supply_chain_gvc", "regulatory_antitrust"])
        excluded_symbols = [item["ticker"] for item in result["excluded_tickers"]]
        self.assertIn("AAPL", excluded_symbols)
        self.assertNotIn("AAPL", result["eligible_tickers"])

    def test_no_exclusion_when_risk_not_selected(self):
        result = evaluate_exclusions(selected_risks=["climate_esg"])
        eligible = result["eligible_tickers"]
        self.assertIn("AAPL", eligible)

    def test_weight_sum_and_max_cap(self):
        result = evaluate_exclusions(
            selected_risks=["supply_chain_gvc", "regulatory_antitrust"],
            max_weight=0.15
        )
        weights = result["weights_after"]
        
        # Sum of weights must equal 1.0 (within float tolerance)
        total_weight = sum(weights.values())
        self.assertAlmostEqual(total_weight, 1.0, places=4)
        
        # AAPL weight should be 0.0 because it was excluded
        self.assertEqual(weights.get("AAPL", 0.0), 0.0)

        for t, w in weights.items():
            if w > 0:
                self.assertLessEqual(w, 0.15001)

    def test_custom_keywords_and_severity(self):
        # Test custom keyword match with high severity threshold
        result = evaluate_exclusions(
            selected_risks=[],
            custom_keywords=["antitrust"],
            min_severity=0.8
        )
        excluded_symbols = [item["ticker"] for item in result["excluded_tickers"]]
        self.assertIn("AAPL", excluded_symbols)

    def test_custom_initial_weights(self):
        custom_init = {"AAPL": 0.8, "MSFT": 0.2}
        result = evaluate_exclusions(
            selected_risks=[],
            initial_weights=custom_init
        )
        self.assertAlmostEqual(sum(result["weights_after"].values()), 1.0, places=4)

    def test_keep_aapl_weight_constraint(self):
        # Even if AAPL has news alerts, setting keep_aapl_weight=0.25 should ensure AAPL weight >= 0.25 and sum(weights_after) == 1.0
        result = evaluate_exclusions(
            selected_risks=["supply_chain_gvc", "regulatory_antitrust"],
            keep_aapl_weight=0.25
        )
        weights = result["weights_after"]
        self.assertAlmostEqual(sum(weights.values()), 1.0, places=4)
        self.assertGreaterEqual(weights.get("AAPL", 0.0), 0.25 - 1e-6)

    def test_offline_fallback(self):
        result = evaluate_exclusions()
        self.assertGreater(len(result["alerts"]), 0)

if __name__ == "__main__":
    unittest.main()
