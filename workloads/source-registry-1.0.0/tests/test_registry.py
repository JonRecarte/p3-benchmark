"""Pruebas del registro de fuentes con el proceso real, sin Docker.

    python3 -m unittest discover -s workloads/source-registry-1.0.0/tests
"""

import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _libre() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Registro(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = _libre()
        env = {**os.environ, "PORT": str(cls.port), "LISTEN_HOST": "127.0.0.1"}
        cls.proc = subprocess.Popen([sys.executable, "-m", "app.registry"], cwd=RAIZ, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)
        cls.salida = cls.proc.stdout.read().decode()
        cls.proc.stdout.close()

    def _get(self, ruta):
        try:
            r = urllib.request.urlopen(f"http://127.0.0.1:{self.port}{ruta}", timeout=2)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_salud(self):
        self.assertEqual(self._get("/health"), (200, {"status": "ok", "service": "source-registry"}))

    def test_fuente_activa(self):
        for sid in ("ingest-gw-01", "ingest-gw-01-3fa2b1", "edge-http-workload-client"):
            st, body = self._get(f"/v1/sources/{sid}")
            self.assertEqual((st, body["source_id"], body["status"]), (200, sid, "active"))

    def test_identificador_invalido(self):
        self.assertEqual(self._get("/v1/sources/%20mal")[0], 404)
        self.assertEqual(self._get("/otra")[0], 404)

    def test_termina_con_sigterm(self):
        p = subprocess.Popen([sys.executable, "-m", "app.registry"], cwd=RAIZ,
                             env={**os.environ, "PORT": str(_libre()), "LISTEN_HOST": "127.0.0.1"},
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        p.terminate()
        self.assertEqual(p.wait(5), 0)


if __name__ == "__main__":
    unittest.main()
