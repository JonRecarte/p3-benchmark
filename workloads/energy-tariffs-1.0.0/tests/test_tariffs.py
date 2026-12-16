"""Pruebas del servicio de tarifas con el proceso real, sin Docker.

    python3 -m unittest discover -s workloads/energy-tariffs-1.0.0/tests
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
sys.path.insert(0, str(RAIZ))
from app import tariffs  # noqa: E402


def _libre() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _ip_local() -> str | None:
    """Una IP propia que no sea de loopback (para comprobar que /admin no contesta por ella)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))              # UDP: no envía nada
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


class Modelo(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(tariffs.parse_tariffs("fog=0.15, cloud=0.14"), {"fog": 0.15, "cloud": 0.14})
        for malo in ("fog", "fog=x", "=1", "fog=-1", "fog=nan"):
            with self.assertRaises(ValueError):
                tariffs.parse_tariffs(malo)

    def test_caduca_solo(self):
        t = [100.0]
        x = tariffs.Tariffs({"fog": 0.15, "cloud": 0.14}, clock=lambda: t[0])
        x.set("fog", 0.45, 30)
        t[0] = 129.9
        self.assertEqual(x.current(), {"fog": 0.45, "cloud": 0.14})
        self.assertEqual(x.state()["temporary"]["fog"]["ttl_remaining_s"], 0.1)
        t[0] = 130.0
        self.assertEqual(x.current(), {"fog": 0.15, "cloud": 0.14})
        self.assertEqual(x.state()["temporary"], {})


class Servicio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = _libre()
        env = {**os.environ, "PORT": str(cls.port), "LISTEN_HOST": "0.0.0.0"}
        cls.proc = subprocess.Popen([sys.executable, "-m", "app.tariffs"], cwd=RAIZ, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)
        cls.proc.stdout.close()

    def pedir(self, ruta, metodo="GET", cuerpo=None, host="127.0.0.1"):
        r = urllib.request.Request(f"http://{host}:{self.port}{ruta}", method=metodo,
                                   data=None if cuerpo is None else json.dumps(cuerpo).encode())
        try:
            with urllib.request.urlopen(r, timeout=3) as x:
                return x.status, x.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def tearDown(self):
        self.pedir("/admin/tariffs", "DELETE")

    def test_metricas_de_contrato(self):
        c, t = self.pedir("/metrics")
        self.assertEqual(c, 200)
        for x in ('energy_tariff_eur_per_kwh{cluster="fog"} 0.15',
                  'energy_tariff_eur_per_kwh{cluster="cloud"} 0.14',
                  'energy_tariff_eur_per_kwh{cluster="edge"} 0.16',
                  "energy_model_watts_per_used_core 12", "energy_model_watts_per_reserved_core 6"):
            self.assertIn(x + "\n", t)

    def test_cambio_con_caducidad_y_vuelta(self):
        c, t = self.pedir("/admin/tariffs", "PUT", {"cluster": "fog", "eur_per_kwh": 0.45,
                                                    "ttl_seconds": 1})
        self.assertEqual(c, 200)
        self.assertEqual(json.loads(t)["current"]["fog"], 0.45)
        self.assertIn('cluster="fog"} 0.45\n', self.pedir("/metrics")[1])
        time.sleep(1.2)
        self.assertIn('cluster="fog"} 0.15\n', self.pedir("/metrics")[1])

    def test_delete_vuelve_al_contrato(self):
        self.pedir("/admin/tariffs", "PUT", {"cluster": "fog", "eur_per_kwh": 0.45, "ttl_seconds": 60})
        c, t = self.pedir("/admin/tariffs", "DELETE")
        self.assertEqual((c, json.loads(t)["current"]["fog"]), (200, 0.15))

    def test_cambios_invalidos(self):
        for b in ({"cluster": "fog", "eur_per_kwh": 0.45}, {"cluster": "x", "eur_per_kwh": 1, "ttl_seconds": 5},
                  {"cluster": "fog", "eur_per_kwh": -1, "ttl_seconds": 5},
                  {"cluster": "fog", "eur_per_kwh": float("nan"), "ttl_seconds": 5},
                  {"cluster": "fog", "eur_per_kwh": 1, "ttl_seconds": 0}, [1], "x"):
            self.assertEqual(self.pedir("/admin/tariffs", "PUT", b)[0], 400, b)
        self.assertEqual(json.loads(self.pedir("/v1/tariffs")[1])["tariffs"]["fog"], 0.15)

    def test_admin_solo_desde_el_propio_host(self):
        ip = _ip_local()
        if not ip or ip.startswith("127."):
            self.skipTest("sin IP propia fuera de loopback")
        self.assertEqual(self.pedir("/metrics", host=ip)[0], 200)
        for m, b in (("GET", None), ("DELETE", None),
                     ("PUT", {"cluster": "fog", "eur_per_kwh": 0.45, "ttl_seconds": 60})):
            self.assertEqual(self.pedir("/admin/tariffs", m, b, host=ip)[0], 404)
        self.assertIn('cluster="fog"} 0.15\n', self.pedir("/metrics")[1])

    def test_ruta_desconocida(self):
        self.assertEqual(self.pedir("/x")[0], 404)


if __name__ == "__main__":
    unittest.main()
