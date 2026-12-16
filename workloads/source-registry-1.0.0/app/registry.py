"""source-registry: registro de las fuentes de datos (gateways de ingesta) dadas de alta.

Servicio HTTP pequeño de otro equipo. Contesta si una fuente está dada de alta y activa:

    GET /v1/sources/<source_id>  ->  200 {"source_id": ..., "status": "active", ...}
                                     404 si el identificador no es válido
    GET /health                  ->  200 {"status": "ok"}

Da de alta cualquier identificador con el formato de los gateways (`SOURCE_ID_PATTERN`).
Sin estado y sin dependencias: solo biblioteca estándar.
"""

import json
import logging
import os
import re
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

VERSION = "1.0.0"
HOST = os.getenv("LISTEN_HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8099"))
PATTERN = re.compile(os.getenv("SOURCE_ID_PATTERN", r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"))
TENANT = os.getenv("TENANT", "p0")

log = logging.getLogger("source-registry")
_inicio = datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Handler(BaseHTTPRequestHandler):
    server_version = f"source-registry/{VERSION}"
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802 (nombre de la biblioteca estándar)
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self._send(200, {"status": "ok", "service": "source-registry"})
        if path.startswith("/v1/sources/"):
            sid = unquote(path[len("/v1/sources/"):])
            if PATTERN.match(sid):
                return self._send(200, {"source_id": sid, "status": "active", "tenant": TENANT,
                                        "registered_at": _inicio})
            return self._send(404, {"detail": "unknown source"})
        return self._send(404, {"detail": "Not Found"})

    def log_message(self, fmt, *args):  # sin log de acceso
        pass


def main() -> None:
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True

    def _parar(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _parar)
    signal.signal(signal.SIGINT, _parar)
    log.info("source-registry %s listening on %s:%d", VERSION, HOST, PORT)
    srv.serve_forever()
    log.info("shutting down")


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                        format="%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s: %(message)s",
                        datefmt="%Y-%m-%dT%H:%M:%S")
    logging.Formatter.converter = time.gmtime
    main()
