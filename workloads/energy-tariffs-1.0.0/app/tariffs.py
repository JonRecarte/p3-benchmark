"""energy-tariffs: current electricity price of each site, for Prometheus.

    GET /metrics          Prometheus text format: price per site and the coefficients of the
                          per-workload power estimate
    GET /v1/tariffs       the same prices as JSON
    GET /health           200 {"status": "ok"}

Operator endpoints, only from the local host (404 for anybody else):

    GET    /admin/tariffs                                                 current state
    PUT    /admin/tariffs {"cluster", "eur_per_kwh", "ttl_seconds"}        price for a while
    DELETE /admin/tariffs                                                 back to the contract

A price set by the operator always expires (`ttl_seconds` is mandatory) and lives only in this
process: a restart goes back to the contract prices. Standard library only.
"""

import json
import logging
import math
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1.0.0"
HOST = os.getenv("LISTEN_HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8098"))
TTL_RANGE_S = (1.0, 86400.0)
PRICE_RANGE = (0.0, 10.0)
LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def parse_tariffs(text: str) -> dict:
    """"fog=0.15,cloud=0.14" -> {"fog": 0.15, "cloud": 0.14}"""
    out = {}
    for part in text.split(","):
        name, _, value = part.strip().partition("=")
        price = float(value)
        if not name or not math.isfinite(price) or price < 0:
            raise ValueError(f"bad tariff: {part!r}")
        out[name] = price
    return out


CONTRACT = parse_tariffs(os.getenv("TARIFFS_EUR_PER_KWH", "edge=0.16,fog=0.15,cloud=0.14"))
WATTS_PER_USED_CORE = float(os.getenv("WATTS_PER_USED_CORE", "12"))
WATTS_PER_RESERVED_CORE = float(os.getenv("WATTS_PER_RESERVED_CORE", "6"))

log = logging.getLogger("energy-tariffs")


class Tariffs:
    """Contract prices plus, per site, an optional price with an expiry time."""

    def __init__(self, contract: dict, clock=time.monotonic) -> None:
        self.contract = dict(contract)
        self._clock = clock
        self._lock = threading.Lock()
        self._set: dict = {}                     # site -> (price, until)

    def _purge(self) -> None:
        now = self._clock()
        for k in [k for k, (_, until) in self._set.items() if until <= now]:
            del self._set[k]

    def current(self) -> dict:
        with self._lock:
            self._purge()
            return {k: self._set[k][0] if k in self._set else v for k, v in self.contract.items()}

    def set(self, site: str, price: float, ttl_s: float) -> None:
        with self._lock:
            self._set[site] = (price, self._clock() + ttl_s)

    def reset(self) -> None:
        with self._lock:
            self._set.clear()

    def state(self) -> dict:
        current = self.current()
        with self._lock:
            now = self._clock()
            return {"version": VERSION, "contract": self.contract, "current": current,
                    "temporary": {k: {"eur_per_kwh": p, "ttl_remaining_s": round(u - now, 1)}
                                  for k, (p, u) in self._set.items()}}


TARIFFS = Tariffs(CONTRACT)


def metrics(prices: dict) -> str:
    lines = ["# HELP energy_tariff_eur_per_kwh Current electricity price of the site (EUR/kWh).",
             "# TYPE energy_tariff_eur_per_kwh gauge"]
    lines += [f'energy_tariff_eur_per_kwh{{cluster="{k}"}} {v:g}' for k, v in sorted(prices.items())]
    lines += ["# HELP energy_model_watts_per_used_core Power attributed to a CPU core in use (W).",
              "# TYPE energy_model_watts_per_used_core gauge",
              f"energy_model_watts_per_used_core {WATTS_PER_USED_CORE:g}",
              "# HELP energy_model_watts_per_reserved_core Power attributed to a requested CPU core (W).",
              "# TYPE energy_model_watts_per_reserved_core gauge",
              f"energy_model_watts_per_reserved_core {WATTS_PER_RESERVED_CORE:g}"]
    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    server_version = f"energy-tariffs/{VERSION}"
    protocol_version = "HTTP/1.1"
    timeout = 30

    def _send(self, status: int, body, content_type: str = "application/json") -> None:
        data = body.encode() if isinstance(body, str) else json.dumps(body, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        return self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536))

    def _admin(self) -> bool:
        return (self.path.split("?", 1)[0] == "/admin/tariffs"
                and self.client_address[0] in LOOPBACK)

    def _not_found(self) -> None:
        self._send(404, {"detail": "Not Found"})

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/metrics":
            return self._send(200, metrics(TARIFFS.current()),
                              "text/plain; version=0.0.4; charset=utf-8")
        if path == "/v1/tariffs":
            return self._send(200, {"currency": "EUR", "unit": "kWh", "tariffs": TARIFFS.current()})
        if path == "/health":
            return self._send(200, {"status": "ok", "service": "energy-tariffs"})
        if self._admin():
            return self._send(200, TARIFFS.state())
        return self._not_found()

    def do_PUT(self):  # noqa: N802
        raw = self._body()
        if not self._admin():
            return self._not_found()
        try:
            b = json.loads(raw)
            site, price, ttl = b["cluster"], float(b["eur_per_kwh"]), float(b["ttl_seconds"])
        except (ValueError, TypeError, KeyError) as e:
            return self._send(400, {"detail": f"cluster, eur_per_kwh and ttl_seconds required: {e!r}"})
        if site not in TARIFFS.contract:
            return self._send(400, {"detail": f"unknown cluster {site!r}"})
        if not PRICE_RANGE[0] <= price <= PRICE_RANGE[1]:
            return self._send(400, {"detail": f"eur_per_kwh out of range {PRICE_RANGE}"})
        if not TTL_RANGE_S[0] <= ttl <= TTL_RANGE_S[1]:
            return self._send(400, {"detail": f"ttl_seconds out of range {TTL_RANGE_S}"})
        TARIFFS.set(site, price, ttl)
        return self._send(200, TARIFFS.state())

    def do_DELETE(self):  # noqa: N802
        self._body()
        if not self._admin():
            return self._not_found()
        TARIFFS.reset()
        return self._send(200, TARIFFS.state())

    def log_message(self, fmt, *args):  # no access log
        pass


def main() -> None:
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True

    def _stop(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("energy-tariffs %s listening on %s:%d (%s)", VERSION, HOST, PORT,
             ", ".join(f"{k} {v:g} EUR/kWh" for k, v in CONTRACT.items()))
    srv.serve_forever()
    log.info("shutting down")


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                        format="%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s: %(message)s",
                        datefmt="%Y-%m-%dT%H:%M:%S")
    logging.Formatter.converter = time.gmtime
    main()
