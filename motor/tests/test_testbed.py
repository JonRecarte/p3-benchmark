"""La dirección de management está en un solo sitio (testbed.py) y todo lo demás coincide.

Ejecutar:  cd motor/tests && /usr/bin/python3 -m unittest discover -s .
"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import testbed  # noqa: E402

CODIGO = ("motor", "scenarios", "herramientas", "colector", "validation")


class Direccion(unittest.TestCase):
    def test_los_ficheros_fijos_coinciden(self):
        self.assertEqual(testbed.descuadres(), [])

    def test_nadie_mas_la_lleva_escrita(self):
        """Ni el código ni los manifiestos: solo testbed.py y FICHEROS_FIJOS."""
        for ip in {testbed.IP_MANAGEMENT, "192.168.0.65"}:
            patron = testbed._patron(ip)
            for d in (*CODIGO, "manifests"):
                for f in sorted((RAIZ / d).rglob("*")):
                    rel = f.relative_to(RAIZ).as_posix()
                    if f.suffix not in (".py", ".yaml", ".yml", ".json", ".md", ".sh") or not f.is_file() \
                            or (rel in testbed.FICHEROS_FIJOS and ip == testbed.IP_MANAGEMENT) \
                            or f == Path(__file__).resolve():
                        continue
                    self.assertIsNone(patron.search(f.read_text(encoding="utf-8")), f"{rel} lleva {ip}")

    def test_registro_de_imagenes_no_cambia(self):
        """Es parte del nombre de las imágenes de los runs ya medidos."""
        self.assertEqual(testbed.REGISTRO_IMAGENES, "192.168.0.65:5000")


class Cambiar(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for f in ("testbed.py", *testbed.FICHEROS_FIJOS):
            (self.tmp / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(RAIZ / f, self.tmp / f)

    def _orden(self, *args):
        return subprocess.run([sys.executable, str(self.tmp / "testbed.py"), *args],
                              capture_output=True, text=True)

    def test_cambia_todo_y_vuelve_igual(self):
        antes = {f: (self.tmp / f).read_bytes() for f in ("testbed.py", *testbed.FICHEROS_FIJOS)}
        self.assertEqual(self._orden("--ip", "192.168.0.70").returncode, 0)
        self.assertEqual(self._orden().returncode, 0)
        self.assertEqual(testbed.descuadres(self.tmp, "192.168.0.70"), [])
        target = (self.tmp / "manifests/http-workload-target.yaml").read_text()
        self.assertIn('"http://192.168.0.70:8099"', target)
        self.assertIn("image: 192.168.0.65:5000/", target, "el nombre de la imagen no cambia")
        self.assertEqual(self._orden("--ip", testbed.IP_MANAGEMENT).returncode, 0)
        self.assertEqual(antes, {f: (self.tmp / f).read_bytes() for f in antes})

    def test_rechaza_y_no_toca_nada(self):
        antes = (self.tmp / "testbed.py").read_bytes()
        for mala in ("192.168.0.67", "192.168.0.300", "management"):
            self.assertEqual(self._orden("--ip", mala).returncode, 2, mala)
        (self.tmp / "colector/config.yaml").write_text("url: http://otra\n")
        self.assertEqual(self._orden("--ip", "192.168.0.70").returncode, 2)
        self.assertEqual((self.tmp / "testbed.py").read_bytes(), antes)
        self.assertEqual(self._orden().returncode, 1)

    def test_el_patron_no_confunde(self):
        p = testbed._patron("192.168.0.65")
        for si in ("http://192.168.0.65:9090", "- 192.168.0.65:8098", "192.168.0.65.", "192.168.0.65"):
            self.assertIsNotNone(p.search(si), si)
        for no in ("192.168.0.65:5000/x", "192.168.0.650", "1192.168.0.65", "192.168.0.65.1"):
            self.assertIsNone(p.search(no), no)


if __name__ == "__main__":
    unittest.main()
