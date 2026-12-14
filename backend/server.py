from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
import json

from .workshop import encode_snapshot
from .news_exclusion import evaluate_exclusions

ROUTE = "/api/workshop.json"
EXCLUSION_ROUTE = "/api/exclusions"
P2_PREFIX = "/api/p2/"          # module Personne 2 (portfolio_management/api.py)
P2_MAX_BODY = 1_000_000         # octets


def p2_routes():
    """Routes du module P2, importées à la demande : le serveur et ses tests restent utilisables
    sans les dépendances scientifiques (numpy, pandas, cvxpy…)."""
    from portfolio_management import api
    return api



def create_api_server(snapshot, port):
    payload = encode_snapshot(snapshot)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if urlsplit(self.path).path.startswith(P2_PREFIX):
                self.serve_p2()
            else:
                self.serve_snapshot()

        def do_HEAD(self):
            self.serve_snapshot()

        def do_POST(self):
            if urlsplit(self.path).path.startswith(P2_PREFIX):
                self.serve_p2()
            else:
                self.serve_snapshot()

        def serve_p2(self):
            path = urlsplit(self.path).path
            try:
                api = p2_routes()
            except ImportError as e:
                return self.reply_json(503, {"error": f"Module P2 indisponible ({e}). Installer : "
                                                      "pip install -r portfolio_management/requirements.txt"})
            table = api.ROUTES_GET if self.command == "GET" else api.ROUTES_POST
            autre = api.ROUTES_POST if self.command == "GET" else api.ROUTES_GET
            if path not in table:
                if path in autre:
                    return self.reply(405, b"", allow="POST" if self.command == "GET" else "GET")
                return self.reply_json(404, {"error": "Ressource introuvable"})
            if self.command == "GET":
                return self.reply_json(200, table[path]())
            length = int(self.headers.get("Content-Length") or 0)
            if length > P2_MAX_BODY:
                return self.reply_json(413, {"error": "Requête trop volumineuse."})
            try:
                req = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(req, dict):
                    raise ValueError("objet JSON attendu")
            except ValueError as e:
                return self.reply_json(400, {"error": f"Corps JSON invalide : {e}"})
            try:
                return self.reply_json(200, table[path](req))
            except api.ErreurRequete as e:
                return self.reply_json(400, {"error": str(e)})
            except api.ErreurCalcul as e:
                return self.reply_json(422, {"error": str(e)})
            except Exception as e:  # noqa: BLE001 — message renvoyé à l'interface, pas de trace
                return self.reply_json(500, {"error": f"Erreur interne du module P2 : {type(e).__name__}: {e}"})

        def reply_json(self, status, obj):
            self.reply(status, json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8"))

        do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_POST

        def serve_snapshot(self):
            parsed_url = urlsplit(self.path)
            path = parsed_url.path
            if path == ROUTE:
                if self.command in ("GET", "HEAD"):
                    self.reply(200, payload)
                else:
                    self.reply(405, b"", allow="GET, HEAD")
            elif path == EXCLUSION_ROUTE:
                if self.command in ("GET", "HEAD"):
                    query = parse_qs(parsed_url.query)
                    raw_risks = query.get("risks", ["supply_chain_gvc,regulatory_antitrust"])[0]
                    risks = [r for r in raw_risks.split(",") if r]
                    
                    raw_kw = query.get("keywords", [""])[0]
                    keywords = [k for k in raw_kw.split(",") if k.strip()]
                    
                    min_sev = float(query.get("min_severity", [0.5])[0])
                    max_w = float(query.get("max_weight", [0.10])[0])
                    
                    keep_aapl_param = query.get("keep_aapl_weight", [""])[0]
                    keep_aapl = float(keep_aapl_param) if keep_aapl_param.strip() != "" else None
                    
                    # Parse initial weights if provided as JSON string or comma-separated pairs
                    initial_weights = None
                    init_w_str = query.get("initial_weights", [""])[0]
                    if init_w_str:
                        try:
                            initial_weights = json.loads(init_w_str)
                        except Exception:
                            pass

                    res = evaluate_exclusions(
                        selected_risks=risks,
                        custom_keywords=keywords,
                        min_severity=min_sev,
                        initial_weights=initial_weights,
                        max_weight=max_w,
                        keep_aapl_weight=keep_aapl
                    )
                    body = json.dumps(res, ensure_ascii=False).encode("utf-8")
                    self.reply(200, body)
                else:
                    self.reply(405, b"", allow="GET, HEAD")
            else:
                self.reply(404, b'{"error":"Ressource introuvable"}')

        def reply(self, status, body, allow=None):
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if allow:
                self.send_header("Allow", allow)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
