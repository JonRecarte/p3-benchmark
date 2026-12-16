"""Pruebas de la pasarela TLS con procesos y certificados reales (openssl), sin Docker.

    python3 -m unittest discover -s workloads/tls-gateway-1.1.0/tests
"""

import http.server
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
NOMBRE = "tls-gateway.p0-app.svc.clusterset.local"
NOMBRE_MALO = "tls-gateway.p0-app.svc.cluster.local"


def _libre() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _openssl(*args, cwd):
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


def crear_pki(d: Path) -> None:
    """CA propia y dos certificados de servidor: uno con el nombre bueno y otro con el malo.
    Con las extensiones que exige la validación estricta (Python ≥ 3.13)."""
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out",
             "ca.crt", "-days", "2", "-subj", "/CN=test-ca",
             "-addext", "basicConstraints=critical,CA:TRUE",
             "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=d)
    for nombre, dns in (("bueno", NOMBRE), ("malo", NOMBRE_MALO)):
        _openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{nombre}.key", "-out",
                 f"{nombre}.csr", "-subj", f"/CN={dns}", cwd=d)
        (d / f"{nombre}.ext").write_text(
            f"subjectAltName=DNS:{dns}\n"
            "basicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\n"
            "authorityKeyIdentifier=keyid\n"
            "subjectKeyIdentifier=hash\n")
        _openssl("x509", "-req", "-in", f"{nombre}.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
                 "-CAcreateserial", "-out", f"{nombre}.crt", "-days", "2", "-extfile",
                 f"{nombre}.ext", cwd=d)


class _Upstream(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _responder(self, cuerpo: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        self._responder(b'{"status":"ok"}')

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        self._responder(b'{"echo":' + str(len(self.rfile.read(n))).encode() + b"}")

    def log_message(self, *a):
        pass


class Pasarela(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        crear_pki(cls.d)
        cls.up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
        threading.Thread(target=cls.up.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.up.shutdown()
        cls.tmp.cleanup()

    def arrancar(self, cert: str, upstream_port: int | None = None, entorno: dict | None = None):
        self.puerto, self.salud = _libre(), _libre()
        env = dict(os.environ, LISTEN_HOST="127.0.0.1", LISTEN_PORT=str(self.puerto),
                   HEALTH_PORT=str(self.salud), UPSTREAM_HOST="127.0.0.1",
                   UPSTREAM_PORT=str(upstream_port or self.up.server_address[1]),
                   TLS_CERT_FILE=str(self.d / f"{cert}.crt"),
                   TLS_KEY_FILE=str(self.d / f"{cert}.key"), PYTHONUNBUFFERED="1",
                   **(entorno or {}))
        self.log = open(self.d / f"gw-{cert}-{self.puerto}.log", "w+")
        self.proc = subprocess.Popen([sys.executable, "-m", "app.gateway"], cwd=RAIZ, env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.salud), 0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        self.fail("la pasarela no arrancó: " + self.leer_log())

    def tearDown(self):
        if getattr(self, "proc", None):
            self.proc.terminate()
            self.assertEqual(self.proc.wait(10), 0)     # SIGTERM la cierra limpia
            self.log.close()

    def leer_log(self) -> str:
        self.log.flush()
        return Path(self.log.name).read_text()

    def contexto(self) -> ssl.SSLContext:
        return ssl.create_default_context(cafile=str(self.d / "ca.crt"))

    def conexion(self):
        """Conexión HTTPS que valida el nombre del servicio, como el client por DNS."""
        import http.client
        s = socket.create_connection(("127.0.0.1", self.puerto), 5)
        c = http.client.HTTPConnection("127.0.0.1", self.puerto, timeout=5)
        c.sock = self.contexto().wrap_socket(s, server_hostname=NOMBRE)
        return c

    def peticion(self, metodo="POST", ruta="/data", cuerpo=b'{"x":1}') -> bytes:
        c = self.conexion()
        c.request(metodo, ruta, body=cuerpo if metodo == "POST" else None,
                  headers={"Content-Type": "application/json"})
        r = c.getresponse()
        datos = r.read()
        c.close()
        self.assertEqual(r.status, 200)
        return datos

    def test_reenvia_con_el_certificado_bueno(self):
        self.arrancar("bueno")
        self.assertEqual(self.peticion(), b'{"echo":7}')
        self.assertEqual(self.peticion("GET", "/health"), b'{"status":"ok"}')
        log = self.leer_log()
        self.assertIn(f"dns_names={NOMBRE}", log)
        self.assertNotIn("WARNING", log)

    def test_varias_peticiones_por_la_misma_conexion(self):
        self.arrancar("bueno")
        c = self.conexion()
        for i in range(20):
            c.request("POST", "/data", body=b"x" * i)
            r = c.getresponse()
            self.assertEqual(r.read(), b'{"echo":' + str(i).encode() + b"}")
        c.close()

    def test_nombre_que_no_coincide(self):
        self.arrancar("malo")
        with self.assertRaises(ssl.SSLCertVerificationError) as cm:
            self.peticion()
        self.assertIn("Hostname mismatch", str(cm.exception))
        time.sleep(0.3)
        log = self.leer_log()
        self.assertIn("TLS handshake with 127.0.0.1:", log)
        self.assertIn(f"dns_names={NOMBRE_MALO}", log)

    def test_cliente_que_corta_sin_alerta(self):
        """Como aiohttp: valida el certificado, falla y cierra el socket sin enviar la alerta TLS.
        Tiene que contar como saludo fallido, no como comprobación de puerto."""
        self.arrancar("malo")
        s = socket.create_connection(("127.0.0.1", self.puerto), 5)
        entrada, salida = ssl.MemoryBIO(), ssl.MemoryBIO()
        obj = self.contexto().wrap_bio(entrada, salida, server_hostname=NOMBRE)
        with self.assertRaises(ssl.SSLCertVerificationError):
            while True:
                try:
                    obj.do_handshake()
                    break
                except ssl.SSLWantReadError:
                    s.sendall(salida.read())
                    datos = s.recv(65536)
                    if not datos:
                        break
                    entrada.write(datos)
        s.close()                        # sin enviar lo que queda en `salida` (la alerta)
        time.sleep(0.3)
        self.assertIn("connection closed by peer during the handshake", self.leer_log())

    def test_salud_en_http_plano(self):
        import http.client
        self.arrancar("bueno")
        for ruta, codigo in (("/health", 200), ("/otra", 404)):
            c = http.client.HTTPConnection("127.0.0.1", self.salud, timeout=5)
            c.request("GET", ruta)
            self.assertEqual(c.getresponse().status, codigo)
            c.close()

    def test_conexion_sin_saludo_no_ensucia_el_log(self):
        self.arrancar("bueno")
        for _ in range(3):
            socket.create_connection(("127.0.0.1", self.puerto), 2).close()
        time.sleep(0.3)
        self.assertNotIn("WARNING", self.leer_log())
        self.assertEqual(self.peticion(), b'{"echo":7}')

    def test_resumen_periodico(self):
        self.arrancar("bueno", entorno={"STATS_INTERVAL_SECONDS": "1"})
        self.peticion()
        time.sleep(1.5)
        self.assertRegex(self.leer_log(), r"stats last 1s: connections=1 active=0 "
                                          r"handshake_errors=0 upstream_errors=0")

    def test_upstream_caido(self):
        self.arrancar("bueno", upstream_port=_libre())
        with self.assertRaises((ConnectionError, OSError)):
            self.peticion()
        time.sleep(0.3)
        self.assertIn("unreachable", self.leer_log())


if __name__ == "__main__":
    unittest.main()
