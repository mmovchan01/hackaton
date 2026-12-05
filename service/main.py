#!/usr/bin/env python3
"""HTTP-сервис кейса 3 (заглушка).

Контракт — `case.md` §8: POST /v1/listing, /v1/product, /v1/cart,
/v1/admin/reload, GET /healthz, GET /metrics. Расчёт — в `service/solver.py`.
"""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from service.solver import ApiError, Dataset, Solver

ROUTES = {"/v1/listing": "listing", "/v1/product": "product",
          "/v1/cart": "cart", "/v1/admin/reload": "reload"}

STATS = {"requests": 0, "ok": 0, "client_error": 0, "server_error": 0}
STATS_LOCK = threading.Lock()
LOCK = threading.Lock()
SOLVER: Solver | None = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: dict) -> None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _count(self, status: int) -> None:
        with STATS_LOCK:
            STATS["requests"] += 1
            STATS["ok" if status < 400 else "client_error" if status < 500 else "server_error"] += 1

    def do_GET(self):  # noqa: N802
        if self.path == "/healthz":
            if SOLVER is None:
                self._send(503, {"status": "loading"})
            else:
                with LOCK:
                    self._send(200, SOLVER.health())
            self._count(200)
            return
        if self.path == "/metrics":
            with STATS_LOCK:
                self._send(200, dict(STATS))
            self._count(200)
            return
        self._send(404, {"error": {"code": "not_found", "details": []}})
        self._count(404)

    def do_POST(self):  # noqa: N802
        kind = ROUTES.get(self.path)
        if kind is None:
            self._send(404, {"error": {"code": "not_found", "details": []}})
            self._count(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"error": {"code": "bad_request", "details": [
                {"field": "", "message": "тело не является JSON"}]}})
            self._count(400)
            return
        if not isinstance(payload, dict):
            self._send(400, {"error": {"code": "bad_request", "details": [
                {"field": "", "message": "тело запроса должно быть JSON-объектом"}]}})
            self._count(400)
            return
        if SOLVER is None:
            self._send(503, {"error": {"code": "dataset_not_loaded", "details": []}})
            self._count(503)
            return
        try:
            if kind == "reload":
                with LOCK:
                    body = SOLVER.reload(payload)
                status = 200
            else:
                method = {"listing": SOLVER.listing, "product": SOLVER.product,
                          "cart": SOLVER.cart}[kind]
                status, body = 200, method(payload)
        except ApiError as exc:
            status, body = exc.status, exc.body()
        except Exception as exc:  # noqa: BLE001
            status, body = 500, {"error": {"code": "internal", "details": [
                {"field": "", "message": str(exc)}]}}
        self._send(status, body)
        self._count(status)


def main() -> int:
    global SOLVER
    path = Path(os.environ.get("DATASET_PATH", "data/dataset.json"))
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        SOLVER = Solver(Dataset(raw))
        print(f"датасет {path}: {SOLVER.health()}")
    except Exception as exc:  # noqa: BLE001
        print(f"датасет не загружен: {exc}")
        SOLVER = None
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    print("слушаю 0.0.0.0:8080")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
