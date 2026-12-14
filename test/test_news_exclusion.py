import unittest
from backend.news_exclusion import evaluate_exclusions, compute_news_severity

class TestNewsExclusion(unittest.TestCase):
    def test_exclusion_logic(self):
        result = evaluate_exclusions(selected_risks=["supply_chain_gvc", "regulatory_antitrust"], use_live=False)
        excluded_symbols = [item["ticker"] for item in result["excluded_tickers"]]
        self.assertIn("AAPL", excluded_symbols)
        self.assertNotIn("AAPL", result["eligible_tickers"])

    def test_no_exclusion_when_risk_not_selected(self):
        result = evaluate_exclusions(selected_risks=["climate_esg"], use_live=False)
        eligible = result["eligible_tickers"]
        self.assertIn("AAPL", eligible)

    def test_weight_sum_and_max_cap(self):
        result = evaluate_exclusions(
            selected_risks=["supply_chain_gvc", "regulatory_antitrust"],
            max_weight=0.15,
            use_live=False
        )
        weights = result["weights_after"]
        
        total_weight = sum(weights.values())
        self.assertAlmostEqual(total_weight, 1.0, places=4)
        
        self.assertEqual(weights.get("AAPL", 0.0), 0.0)

        for t, w in weights.items():
            if w > 0:
                self.assertLessEqual(w, 0.15001)

    def test_custom_keywords_and_severity(self):
        result = evaluate_exclusions(
            selected_risks=["regulatory_antitrust"],
            custom_keywords=["antitrust"],
            min_severity=0.5,
            use_live=False
        )
        excluded_symbols = [item["ticker"] for item in result["excluded_tickers"]]
        self.assertIn("AAPL", excluded_symbols)

    def test_custom_initial_weights(self):
        custom_init = {"AAPL": 0.8, "MSFT": 0.2}
        result = evaluate_exclusions(
            selected_risks=[],
            initial_weights=custom_init,
            use_live=False
        )
        self.assertAlmostEqual(sum(result["weights_after"].values()), 1.0, places=4)

    def test_keep_aapl_weight_constraint(self):
        result = evaluate_exclusions(
            selected_risks=["supply_chain_gvc", "regulatory_antitrust"],
            keep_aapl_weight=0.25,
            use_live=False
        )
        weights = result["weights_after"]
        self.assertAlmostEqual(sum(weights.values()), 1.0, places=4)
        self.assertGreaterEqual(weights.get("AAPL", 0.0), 0.25 - 1e-6)

    def test_min_severity_threshold(self):
        res_high = evaluate_exclusions(selected_risks=["supply_chain_gvc", "regulatory_antitrust"], min_severity=0.95, use_live=False)
        excluded_high = [i["ticker"] for i in res_high["excluded_tickers"]]
        self.assertNotIn("AAPL", excluded_high)

        res_low = evaluate_exclusions(selected_risks=["supply_chain_gvc", "regulatory_antitrust"], min_severity=0.50, use_live=False)
        excluded_low = [i["ticker"] for i in res_low["excluded_tickers"]]
        self.assertIn("AAPL", excluded_low)

    def test_algorithmic_severity_computation(self):
        # Critical shock + Tier-1 source should score higher than moderate signal + secondary source
        crit_score = compute_news_severity("Massive bankruptcy and fraud investigation", "earnings_credit", source="Reuters")
        mod_score = compute_news_severity("Minor regulatory concern raised", "regulatory_antitrust", source="Local Blog")
        
        self.assertGreater(crit_score, mod_score)
        self.assertGreaterEqual(crit_score, 0.0)
        self.assertLessEqual(crit_score, 1.0)
        self.assertGreaterEqual(mod_score, 0.0)
        self.assertLessEqual(mod_score, 1.0)

    def test_offline_fallback(self):
        result = evaluate_exclusions(use_live=False)
        self.assertGreater(len(result["alerts"]), 0)

if __name__ == "__main__":
    unittest.main()
