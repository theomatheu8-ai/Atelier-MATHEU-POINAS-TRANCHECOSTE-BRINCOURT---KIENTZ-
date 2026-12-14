from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
import json

from .workshop import encode_snapshot
from .news_exclusion import evaluate_exclusions
from .history import HISTORY

ROUTE = "/api/workshop.json"
EXCLUSION_ROUTE = "/api/exclusions"



def create_api_server(snapshot, port):
    payload = encode_snapshot(snapshot)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.serve_snapshot()

        def do_HEAD(self):
            self.serve_snapshot()

        def do_POST(self):
            self.serve_snapshot()

        do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_POST

        def serve_snapshot(self):
            parsed_url = urlsplit(self.path)
            path = parsed_url.path
            if path == ROUTE:
                if self.command in ("GET", "HEAD"):
                    self.reply(200, payload)
                else:
                    self.reply(405, b"", allow="GET, HEAD")
            elif path == "/api/history.json" and HISTORY.is_file():
                if self.command in ("GET", "HEAD"):
                    self.reply(200, HISTORY.read_bytes())
                else:
                    self.reply(405, b"", allow="GET, HEAD")
            elif path == EXCLUSION_ROUTE:
                if self.command in ("GET", "HEAD"):
                    query = parse_qs(parsed_url.query, keep_blank_values=True)
                    raw_risks = query.get("risks", ["supply_chain_gvc,regulatory_antitrust"])[0]
                    risks = [r for r in raw_risks.split(",") if r]
                    
                    raw_kw = query.get("keywords", [""])[0]
                    keywords = [k for k in raw_kw.split(",") if k.strip()]
                    
                    min_sev_str = query.get("min_severity", ["0.5"])[0]
                    try:
                        min_sev = float(min_sev_str)
                        if min_sev > 1.0:
                            min_sev /= 100.0
                    except (ValueError, TypeError):
                        min_sev = 0.5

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
                        keep_aapl_weight=keep_aapl,
                        use_live=True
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
