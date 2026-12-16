"""Pruebas locales de replica-sync 1.0.0: almacén y emisor de verdad, en puertos libres."""

import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def lanzar(papel: str, **env) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "app.replica_sync", papel], cwd=RAIZ,
                            env={**os.environ, **{k: str(v) for k, v in env.items()}},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


class ReplicaSync(unittest.TestCase):
    def setUp(self):
        self.p, self.ps = libre(), libre()
        self.almacen = lanzar("receive", PORT=self.p, STATS_PORT=self.ps)
        for _ in range(50):
            try:
                self.stats()
                break
            except OSError:
                time.sleep(0.1)

    def tearDown(self):
        self.almacen.terminate()
        self.almacen.wait(10)
        self.almacen.stdout.close()

    def stats(self) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.ps}/stats", timeout=2) as r:
            return json.load(r)

    def test_copia_entera_y_confirmada(self):
        e = lanzar("send", TARGET=f"127.0.0.1:{self.p}", SNAPSHOT_MB=64, SEGMENT_MB=4,
                   PROGRESS_EVERY_SECONDS=0)
        salida, _ = e.communicate(timeout=60)
        self.assertEqual(e.returncode, 0, salida)
        self.assertIn("complete (64 MiB)", salida)
        self.assertIn("'OK 67108864'", salida)
        time.sleep(0.3)
        s = self.stats()
        self.assertEqual(s["bytes_total"], 64 << 20)
        self.assertEqual((s["sessions_total"], s["sessions_active"]), (1, 0))

    def test_limite_de_ancho_de_banda(self):
        e = lanzar("send", TARGET=f"127.0.0.1:{self.p}", SNAPSHOT_MB=8, SEGMENT_MB=1,
                   BANDWIDTH_LIMIT_MBIT=32)
        t0 = time.monotonic()
        salida, _ = e.communicate(timeout=60)
        dt = time.monotonic() - t0
        self.assertEqual(e.returncode, 0, salida)
        self.assertIn("bandwidth limit 32 Mbit/s", salida)
        self.assertGreater(dt, 8 * 8 * 1.048576 / 32 * 0.9)      # 8 MiB a 32 Mbit/s ≈ 2,1 s

    def test_sigterm_para_el_emisor(self):
        e = lanzar("send", TARGET=f"127.0.0.1:{self.p}", SNAPSHOT_MB=100000,
                   BANDWIDTH_LIMIT_MBIT=40)
        time.sleep(2)
        self.assertGreater(self.stats()["rate_bps_10s"], 0)
        e.terminate()
        salida, _ = e.communicate(timeout=20)
        self.assertEqual(e.returncode, 143, salida)
        self.assertIn("stopped at", salida)

    def test_reintenta_sin_almacen(self):
        e = lanzar("send", TARGET=f"127.0.0.1:{libre()}", SNAPSHOT_MB=8, RETRY_SECONDS=0.2)
        time.sleep(1.5)
        e.terminate()
        salida, _ = e.communicate(timeout=20)
        self.assertIn("retrying in 0.2s", salida)

    def test_sin_papel(self):
        r = subprocess.run([sys.executable, "-m", "app.replica_sync"], cwd=RAIZ,
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 2)

    def test_health(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.ps}/health", timeout=2) as r:
            self.assertEqual(json.load(r), {"status": "ok"})


if __name__ == "__main__":
    unittest.main()
