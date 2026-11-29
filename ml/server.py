"""Model-serving process (E6-US1), separate from the trading loop.

    python -m ml.server --model runtime/models/ml_logit.json --port 8500

POST /predict  {"features": [...]}  ->  {"probability": 0.57}
GET  /health                         ->  {"ok": true, "trained_on": 1234}

The current model is a small logistic regression, which runs in microseconds on a
CPU. The process boundary is what matters for the BRD: a heavier GPU model can be
dropped in behind the same REST contract without touching strategy or risk code.
"""

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ml.model import FEATURE_NAMES, LogisticModel


def make_handler(model: LogisticModel) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._reply(200, {"ok": True, "trained_on": model.trained_on})
            else:
                self._reply(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/predict":
                self._reply(404, {"error": "not found"})
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
                x = json.loads(self.rfile.read(n))["features"]
                if len(x) != len(FEATURE_NAMES):
                    raise ValueError(f"expected {len(FEATURE_NAMES)} features")
                self._reply(200, {"probability": model.predict_proba(x)})
            except (ValueError, KeyError, TypeError) as e:
                self._reply(400, {"error": str(e)})

        def log_message(self, *args: Any) -> None:
            pass

    return Handler


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Serve an ML signal model over REST")
    p.add_argument("--model", type=Path, default=Path("runtime/models/ml_logit.json"))
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8500)
    a = p.parse_args(argv)
    model = LogisticModel.load(a.model)
    server = ThreadingHTTPServer((a.host, a.port), make_handler(model))
    print(f"serving {a.model} on http://{a.host}:{a.port}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
