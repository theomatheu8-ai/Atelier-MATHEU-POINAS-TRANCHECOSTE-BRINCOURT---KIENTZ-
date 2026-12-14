"""Routes HTTP du module P2 (/api/p2/*). Ignoré si les dépendances scientifiques manquent
(la CI actuelle n'installe que la bibliothèque standard)."""
import importlib.util
import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.server import create_api_server
from backend.workshop import load_workshop

DEPENDANCES = all(importlib.util.find_spec(m) for m in ("numpy", "pandas", "scipy", "cvxpy"))
CLIENT = {"AAPL": 0.5, "MSFT": 0.3, "ACWI": 0.2}


@unittest.skipUnless(DEPENDANCES, "pip install -r portfolio_management/requirements.txt")
class ApiP2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = create_api_server(load_workshop(), port=0)
        cls.thread = threading.Thread(target=cls.api.serve_forever)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.api.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.api.shutdown()
        cls.thread.join()

    def post(self, path, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = Request(self.base + path, data=data, method="POST",
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    def statut(self, path, method="GET", data=None):
        with self.assertRaises(HTTPError) as e:
            urlopen(Request(self.base + path, data=data, method=method), timeout=60)
        return e.exception.code, json.loads(e.exception.read() or b"{}")

    def test_methodes(self):
        with urlopen(self.base + "/api/p2/methodes", timeout=10) as r:
            self.assertIn("min_tracking_error", json.loads(r.read())["methodes_suivi"])

    def test_optimisation(self):
        res = self.post("/api/p2/optimisation", {
            "source_prix": "demo", "date_fin": "2023-12-29", "portefeuille": CLIENT,
            "univers": ["AAPL", "MSFT", "ACWI", "SMH", "JNJ", "TLT"],
            "plafonds_bulles": {"ia_tech": 0.0}})
        self.assertAlmostEqual(sum(p["cible"] for p in res["poids"]), 1.0, places=6)

    def test_erreurs(self):
        code, corps = self.statut("/api/p2/optimisation", "POST",
                                  json.dumps({"portefeuille": {"AAPL": 0.4}, "source_prix": "demo"}).encode())
        self.assertEqual(code, 400)
        self.assertIn("somme", corps["error"])
        self.assertEqual(self.statut("/api/p2/optimisation", "POST", b"pas du json")[0], 400)
        self.assertEqual(self.statut("/api/p2/optimisation")[0], 405)
        self.assertEqual(self.statut("/api/p2/inconnu", "POST", b"{}")[0], 404)
        self.assertEqual(self.statut("/api/workshop.json", "POST", b"{}")[0], 405)   # inchangé


if __name__ == "__main__":
    unittest.main()
