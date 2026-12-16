"""replica-sync: replica los snapshots del almacén de un sitio en otro.

Dos papeles en la misma imagen:

    python -m app.replica_sync send      copia un snapshot al almacén remoto (`TARGET`), por
                                         segmentos, y termina al acabarlo
    python -m app.replica_sync receive   almacén de réplicas: acepta sesiones de sincronización en
                                         `PORT` y da su estado en `STATS_PORT` (/stats, /health)

Protocolo (TCP): una línea de cabecera
    REPLICA-SYNC/1 snapshot=<id> segments=<n> segment_bytes=<b>\\n
y después los segmentos, uno tras otro. El almacén cuenta lo que recibe y confirma cada sesión al
cerrarla (`OK <bytes>\\n`). Solo biblioteca estándar.
"""

import json
import logging
import os
import signal
import socket
import sys
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1.0.0"
log = logging.getLogger("replica-sync")


def _env_float(nombre: str, defecto: float) -> float:
    return float(os.getenv(nombre, str(defecto)))


# ============================================================
# Emisor
# ============================================================

class Emisor:
    def __init__(self):
        destino = os.getenv("TARGET", "snapshot-store:9000")
        self.host, _, puerto = destino.rpartition(":")
        self.puerto = int(puerto)
        self.snapshot_mb = int(_env_float("SNAPSHOT_MB", 8192))
        self.segmento_mb = max(1, int(_env_float("SEGMENT_MB", 4)))
        self.limite_mbit = _env_float("BANDWIDTH_LIMIT_MBIT", 0)     # 0 = sin límite
        self.cada_s = _env_float("PROGRESS_EVERY_SECONDS", 30)
        self.reintento_s = _env_float("RETRY_SECONDS", 5)
        self.snapshot = os.getenv("SNAPSHOT_ID") or f"snap-{time.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
        self.parar = threading.Event()
        # Bloque de datos que no se comprime (como un snapshot ya comprimido)
        self.bloque = os.urandom(1 << 20)

    def _enviar_segmento(self, s: socket.socket, n_bytes: int, t_ref: list) -> None:
        enviados = 0
        while enviados < n_bytes and not self.parar.is_set():
            trozo = self.bloque[: min(len(self.bloque), n_bytes - enviados)]
            s.sendall(trozo)
            enviados += len(trozo)
            if self.limite_mbit > 0:
                t_ref[1] += len(trozo)
                debido = t_ref[1] * 8 / (self.limite_mbit * 1e6)
                espera = t_ref[0] + debido - time.monotonic()
                if espera > 0:
                    time.sleep(espera)

    def ejecutar(self) -> int:
        n_seg = max(1, self.snapshot_mb // self.segmento_mb)
        seg_bytes = self.segmento_mb << 20
        hecho = 0
        log.info("replica-sync %s: snapshot %s (%d MiB, %d segments) -> %s:%d, bandwidth limit %s",
                 VERSION, self.snapshot, n_seg * self.segmento_mb, n_seg, self.host, self.puerto,
                 f"{self.limite_mbit:g} Mbit/s" if self.limite_mbit > 0 else "none")
        while hecho < n_seg and not self.parar.is_set():
            try:
                with socket.create_connection((self.host, self.puerto), timeout=30) as s:
                    s.settimeout(120)
                    s.sendall(f"REPLICA-SYNC/1 snapshot={self.snapshot} segments={n_seg - hecho} "
                              f"segment_bytes={seg_bytes}\n".encode())
                    t0 = time.monotonic()
                    t_ref = [t0, 0]
                    ultimo, desde = t0, hecho
                    while hecho < n_seg and not self.parar.is_set():
                        self._enviar_segmento(s, seg_bytes, t_ref)
                        if self.parar.is_set():
                            break
                        hecho += 1
                        ahora = time.monotonic()
                        if ahora - ultimo >= self.cada_s:
                            mbit = (hecho - desde) * seg_bytes * 8 / (ahora - ultimo) / 1e6
                            log.info("synced %d/%d segments (%d MiB), %.1f Mbit/s", hecho, n_seg,
                                     hecho * self.segmento_mb, mbit)
                            ultimo, desde = ahora, hecho
                    if hecho >= n_seg:
                        s.shutdown(socket.SHUT_WR)
                        conf = s.recv(64).decode(errors="replace").strip()
                        log.info("snapshot %s complete (%d MiB); store replied %r", self.snapshot,
                                 hecho * self.segmento_mb, conf)
            except OSError as e:
                if self.parar.is_set():
                    break
                log.warning("sync session to %s:%d failed: %s; retrying in %gs", self.host,
                            self.puerto, e, self.reintento_s)
                self.parar.wait(self.reintento_s)
        if self.parar.is_set():
            log.info("stopped at %d/%d segments", hecho, n_seg)
            return 143
        return 0


# ============================================================
# Almacén de réplicas (receptor)
# ============================================================

class Almacen:
    def __init__(self):
        self.puerto = int(_env_float("PORT", 9000))
        self.puerto_stats = int(_env_float("STATS_PORT", 9001))
        self.lock = threading.Lock()
        self.bytes_total = 0
        self.sesiones = 0
        self.activas = 0
        self.muestras = deque(maxlen=64)          # (t, bytes_total) cada segundo
        self.parar = threading.Event()

    def _contar(self, n: int) -> None:
        with self.lock:
            self.bytes_total += n

    def ritmo_bps(self, ventana_s: float = 10) -> float:
        with self.lock:
            m = list(self.muestras)
            total = self.bytes_total
        ahora = time.monotonic()
        viejas = [x for x in m if ahora - x[0] >= ventana_s]
        t0, b0 = viejas[-1] if viejas else (m[0] if m else (ahora, total))
        return 0.0 if ahora - t0 <= 0 else (total - b0) * 8 / (ahora - t0)

    def stats(self) -> dict:
        with self.lock:
            b, s, a = self.bytes_total, self.sesiones, self.activas
        return {"version": VERSION, "bytes_total": b, "sessions_total": s, "sessions_active": a,
                "rate_bps_10s": round(self.ritmo_bps(10))}

    def _sesion(self, c: socket.socket, origen) -> None:
        with self.lock:
            self.sesiones += 1
            self.activas += 1
        recibidos, t0 = 0, time.monotonic()
        buf = bytearray(1 << 18)
        try:
            c.settimeout(120)
            cab = b""
            while not cab.endswith(b"\n") and len(cab) < 512:
                x = c.recv(1)
                if not x:
                    break
                cab += x
            log.info("sync session from %s: %s", origen[0], cab.decode(errors="replace").strip())
            while not self.parar.is_set():
                n = c.recv_into(buf)
                if not n:
                    break
                recibidos += n
                self._contar(n)
            try:
                c.sendall(f"OK {recibidos}\n".encode())
            except OSError:
                pass
        except OSError as e:
            log.warning("sync session from %s aborted: %s", origen[0], e)
        finally:
            c.close()
            with self.lock:
                self.activas -= 1
            dt = max(time.monotonic() - t0, 1e-6)
            log.info("sync session from %s closed: %d MiB in %.0fs", origen[0], recibidos >> 20, dt)

    def _muestrear(self) -> None:
        while not self.parar.wait(1):
            with self.lock:
                self.muestras.append((time.monotonic(), self.bytes_total))

    def _servir_stats(self) -> ThreadingHTTPServer:
        almacen = self

        class Stats(BaseHTTPRequestHandler):
            server_version = f"snapshot-store/{VERSION}"

            def do_GET(self):  # noqa: N802
                ruta = self.path.split("?", 1)[0]
                if ruta == "/health":
                    cuerpo = {"status": "ok"}
                elif ruta == "/stats":
                    cuerpo = almacen.stats()
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                datos = json.dumps(cuerpo).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(datos)))
                self.end_headers()
                self.wfile.write(datos)

            def log_message(self, fmt, *args):  # sin log de acceso
                pass

        srv = ThreadingHTTPServer(("0.0.0.0", self.puerto_stats), Stats)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    def ejecutar(self) -> int:
        stats = self._servir_stats()
        threading.Thread(target=self._muestrear, daemon=True).start()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.puerto))
        srv.listen(16)
        srv.settimeout(1)
        log.info("snapshot store %s listening on :%d (stats on :%d)", VERSION, self.puerto,
                 self.puerto_stats)
        while not self.parar.is_set():
            try:
                c, origen = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._sesion, args=(c, origen), daemon=True).start()
        srv.close()
        stats.shutdown()
        log.info("snapshot store stopped")
        return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    papel = argv[0] if argv else os.getenv("ROLE", "")
    if papel == "send":
        obj = Emisor()
    elif papel == "receive":
        obj = Almacen()
    else:
        print("uso: python -m app.replica_sync send|receive", file=sys.stderr)
        return 2
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: obj.parar.set())
    return obj.ejecutar()


if __name__ == "__main__":
    sys.exit(main())
