"""Bounded API routes and fixed static assets for the local thesis interface."""
from pathlib import Path
from urllib.parse import parse_qsl

from . import thesis_data as data

WEB = Path(__file__).resolve().parents[1] / "web"
ASSETS = {"index.html": "text/html", "style.css": "text/css", "app.js": "text/javascript",
          "graph.js": "text/javascript", "operations.js": "text/javascript"}


def serve(handler, parsed):
    path = parsed.path
    if path.startswith("/api/tez/"):
        route = path.removeprefix("/api/tez/")
        params = dict(parse_qsl(parsed.query))
        try:
            if route == "overview":
                payload = data.overview()
            elif route == "graph":
                from .thesis_graph import graph
                payload = graph(params)
            elif route == "models":
                from .evren_async import MODEL_PRICING_PER_1M
                state = data.read_source(data.DATA / "pipeline_state.json") or {}
                payload = {"models": state.get("models", {}), "metrics": state.get("metrics", {}),
                           "phase": state.get("current_phase"), "pricing": MODEL_PRICING_PER_1M}
            elif route in data.FILES:
                payload = data.browse(route, params)
            else:
                handler.send_error(404)
                return True
        except ValueError:
            handler._send_json({"error": "Geçersiz parametre."}, 400)
        else:
            handler._send_json(payload)
        return True
    if path in ("/tez", "/tez/"):
        name = "index.html"
    elif path.startswith("/tez/") and path[5:] in ASSETS:
        name = path[5:]
    else:
        return False
    raw = (WEB / name).read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", ASSETS[name] + "; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)
    return True
