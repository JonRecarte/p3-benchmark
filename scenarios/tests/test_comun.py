"""Pruebas de las piezas comunes de las averías SIN testbed (solo localhost).

Ejecutar:  cd scenarios/tests && /usr/bin/python3 -m unittest discover -s .
"""
import http.server
import json
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

DIR = Path(__file__).resolve().parents[1]
if str(DIR) not in sys.path:
    sys.path.insert(0, str(DIR))

import _batch as batch  # noqa: E402
import _demanda as dem  # noqa: E402


class DNSFalso:
    """Servidor DNS mínimo en 127.0.0.1: contesta A con `self.ip`, o NXDOMAIN si es None, o
    nada si `mudo`."""

    def __init__(self, ip="127.0.0.1"):
        self.ip = ip
        self.mudo = False
        self.consultas = 0
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind(("127.0.0.1", 0))
        self.puerto = self.s.getsockname()[1]
        self.s.settimeout(0.2)
        self.vivo = True
        self.hilo = threading.Thread(target=self._bucle, daemon=True)
        self.hilo.start()

    def _bucle(self):
        while self.vivo:
            try:
                datos, dir_ = self.s.recvfrom(512)
            except OSError:
                continue
            self.consultas += 1
            if self.mudo:
                continue
            ident = datos[:2]
            i = 12
            while datos[i] != 0:
                i += 1 + datos[i]
            pregunta = datos[12:i + 5]
            if self.ip is None:
                resp = ident + struct.pack(">HHHHH", 0x8183, 1, 0, 0, 0) + pregunta
            else:
                resp = (ident + struct.pack(">HHHHH", 0x8180, 1, 1, 0, 0) + pregunta
                        + struct.pack(">HHHIH", 0xC00C, 1, 1, 5, 4) + socket.inet_aton(self.ip))
            self.s.sendto(resp, dir_)

    def cerrar(self):
        self.vivo = False
        self.hilo.join(1)
        self.s.close()


def servidor_http(ip: str, puerto: int):
    cuenta = {"n": 0}

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            cuenta["n"] += 1
            b = b'{"status":"received"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer((ip, puerto), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, cuenta


class ResolverDNS(unittest.TestCase):
    def setUp(self):
        self.dns = DNSFalso("10.45.182.238")

    def tearDown(self):
        self.dns.cerrar()

    def test_registro_a(self):
        self.assertEqual(dem.resolver_a("x.p0-app.svc.clusterset.local", "127.0.0.1",
                                        self.dns.puerto), ["10.45.182.238"])

    def test_nxdomain_es_lista_vacia(self):
        self.dns.ip = None
        self.assertEqual(dem.resolver_a("x.local", "127.0.0.1", self.dns.puerto), [])

    def test_sin_respuesta_es_none(self):
        self.dns.mudo = True
        self.assertIsNone(dem.resolver_a("x.local", "127.0.0.1", self.dns.puerto, timeout=0.3))


class GeneradorSigueAlServicio(unittest.TestCase):
    """La demanda sigue al nombre: si el DNS cambia de IP, las conexiones nuevas van a la nueva;
    si el nombre deja de existir, no se envía nada (como le pasaría al client)."""

    def test_sigue_al_servicio_y_se_para(self):
        srv_a, cuenta_a = servidor_http("127.0.0.1", 0)
        puerto = srv_a.server_address[1]
        srv_b, cuenta_b = servidor_http("127.0.0.2", puerto)
        dns = DNSFalso("127.0.0.1")
        gen = dem.Generador("p3-autoprueba-demanda")
        params = {**dem.PARAMS_GENERADOR, "tasa_rps": 150, "procesos": 3, "concurrencia": 12,
                  "peticiones_por_conexion": 10, "reresolver_s": 0.5, "t_max_s": 40}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            try:
                info = gen.lanzar(puerto, params, "autoprueba", d, ips=["127.0.0.1"],
                                  dns=("t.p0-app.svc.clusterset.local", "127.0.0.1", dns.puerto))
                self.assertEqual(len(info["pids"]), 3)
                time.sleep(3)
                p = gen.presencia(d, ventana_s=2)
                self.assertTrue(p["presente"], p)
                self.assertTrue(120 <= p["intentos_por_s"] <= 180, p)
                self.assertEqual(p["destinos"], ["127.0.0.1"])
                self.assertGreater(cuenta_a["n"], 0)
                self.assertEqual(cuenta_b["n"], 0)

                dns.ip = "127.0.0.2"                    # «se mueve» el servicio
                time.sleep(3)
                a0, b0 = cuenta_a["n"], cuenta_b["n"]
                time.sleep(2)
                self.assertGreater(cuenta_b["n"] - b0, 150)          # ahora recibe B
                self.assertLess(cuenta_a["n"] - a0, 10)              # y A ya casi nada
                self.assertEqual(gen.presencia(d, ventana_s=2)["destinos"], ["127.0.0.2"])

                dns.ip = None                           # el nombre deja de existir
                # las conexiones keep-alive ya abiertas terminan sus peticiones (~2 s medidos,
                # como un cliente real); después, nada
                time.sleep(5)
                p = gen.presencia(d, ventana_s=2)
                self.assertEqual(p["intentos_por_s"], 0)
                self.assertGreater(p["sin_destino"], 0)
                self.assertFalse(p["presente"])
                # la demanda de fondo (07-12-2026) sí cuenta «sin destino» como presente
                self.assertTrue(gen.presencia(d, ventana_s=2, cuenta_sin_destino=True)["presente"])
            finally:
                parados = gen.parar(d)
                dns.cerrar()
                srv_a.shutdown()
                srv_b.shutdown()
            self.assertEqual(len(parados), 3)
            time.sleep(3.5)
            self.assertTrue(gen.ausencia(d)["ok"])

    def test_se_apaga_solo_a_su_hora(self):
        """El fin de una avería transitoria va dentro de cada proceso (t_max_s)."""
        srv, cuenta = servidor_http("127.0.0.1", 0)
        gen = dem.Generador("p3-autoprueba-transitoria")
        params = {**dem.PARAMS_GENERADOR, "tasa_rps": 60, "procesos": 2, "concurrencia": 4,
                  "t_max_s": 3}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            try:
                t0 = time.monotonic()
                gen.lanzar(srv.server_address[1], params, "auto", d, ips=["127.0.0.1"], dns=None)
                time.sleep(1.5)
                self.assertTrue(gen.presencia(d)["presente"])
                fin = None
                while time.monotonic() - t0 < 10:
                    if not gen.procesos_con_marca():
                        fin = time.monotonic() - t0
                        break
                    time.sleep(0.1)
                self.assertIsNotNone(fin, "el generador no se apagó solo")
                self.assertLess(abs(fin - 3), 1.5, fin)
                time.sleep(3.5)
                self.assertTrue(gen.ausencia(d)["ok"])
                self.assertFalse(gen.presencia(d)["presente"])
                # ya parado: las filas viejas no cuentan como «lo que envía ahora»
                self.assertEqual(gen.presencia(d, ventana_s=2)["intentos_por_s"], 0)
                n = cuenta["n"]
                time.sleep(1)
                self.assertEqual(cuenta["n"], n)
            finally:
                gen.parar(d)
                srv.shutdown()

    def test_con_el_target_caido_sigue_presente(self):
        """07-12-2026: con el puerto cerrado (target caído) solo hay conexiones fallidas; el
        generador sigue intentándolo y la demanda cuenta como presente."""
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
        s.close()                                   # nadie escucha: conexión rechazada
        gen = dem.Generador("p3-autoprueba-caido")
        params = {**dem.PARAMS_GENERADOR, "tasa_rps": 20, "procesos": 1, "concurrencia": 2,
                  "t_max_s": 20}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            try:
                gen.lanzar(puerto, params, "caido", d, ips=["127.0.0.1"], dns=None)
                time.sleep(3)
                p = gen.presencia(d, ventana_s=2)
                self.assertEqual(p["intentos_por_s"], 0, p)
                self.assertGreater(p["conexiones_fallidas_por_s"], 0, p)
                self.assertTrue(p["presente"], p)
            finally:
                gen.parar(d)

    def test_marcas_distintas_no_se_mezclan(self):
        srv, _ = servidor_http("127.0.0.1", 0)
        a, b = dem.Generador("p3-autoprueba-x"), dem.Generador("p3-autoprueba-x-otra")
        params = {**dem.PARAMS_GENERADOR, "tasa_rps": 20, "procesos": 1, "concurrencia": 2,
                  "t_max_s": 20}
        with tempfile.TemporaryDirectory() as tmp:
            da, db = Path(tmp) / "a", Path(tmp) / "b"
            da.mkdir()
            db.mkdir()
            try:
                a.lanzar(srv.server_address[1], params, "a", da, ips=["127.0.0.1"], dns=None)
                b.lanzar(srv.server_address[1], params, "b", db, ips=["127.0.0.1"], dns=None)
                self.assertEqual(len(a.procesos_con_marca()), 1)
                self.assertEqual(len(b.procesos_con_marca()), 1)
                a.parar(da)
                self.assertEqual(a.procesos_con_marca(), [])
                self.assertEqual(len(b.procesos_con_marca()), 1)
            finally:
                a.parar(da)
                b.parar(db)
                srv.shutdown()


class Batch(unittest.TestCase):
    def test_cpu_m(self):
        self.assertEqual([batch.cpu_m(x) for x in ("250m", "1", "0.5", "1500m", None, "100000n")],
                         [250, 1000, 500, 1500, 0, 1])

    def test_peticion_efectiva_del_pod(self):
        pod = {"spec": {"containers": [{"resources": {"requests": {"cpu": "100m"}}},
                                       {"resources": {"requests": {"cpu": "50m"}}}],
                        "initContainers": [{"resources": {"requests": {"cpu": "300m"}}}],
                        "overhead": {"cpu": "10m"}}}
        self.assertEqual(batch.peticion_cpu_pod_m(pod), 310)
        self.assertEqual(batch.peticion_cpu_pod_m({"spec": {"containers": [{}]}}), 0)

    def test_dimensionar_deja_el_hueco(self):
        # fog el 04-12-2026: 3000m asignables, 270m reservados
        por = batch.dimensionar(2730, 25, 3)
        self.assertEqual(por, 901)
        libre = 2730 - 3 * por
        self.assertTrue(25 <= libre < 50, libre)

    def test_dimensionar_sin_sitio(self):
        with self.assertRaises(ValueError):
            batch.dimensionar(300, 25, 3)

    def test_manifiesto_sin_nada_que_delate(self):
        m = json.dumps(batch.manifiesto(3, 901)).lower()
        for prohibido in ("p3", "averia", "avería", "fault", "filler", "relleno", "s4"):
            self.assertNotIn(prohibido, m)
        c = batch.manifiesto(3, 901)["spec"]["template"]["spec"]["containers"][0]
        self.assertNotIn("command", c)
        self.assertNotIn("args", c)
        self.assertEqual(c["resources"]["requests"]["cpu"], "901m")

    def test_manifiesto_ligero(self):
        """Variante de edge en s5: mismo nombre, etiquetas y reserva de CPU; imagen mínima."""
        n, l = batch.manifiesto(1, 1775), batch.manifiesto(1, 1775, ligero=True)
        self.assertEqual(n["metadata"], l["metadata"])
        self.assertEqual(n["spec"]["template"]["metadata"], l["spec"]["template"]["metadata"])
        texto = json.dumps(l).lower()
        for prohibido in ("p3", "averia", "avería", "fault", "filler", "relleno", "test", "s5"):
            self.assertNotIn(prohibido, texto)
        spec = l["spec"]["template"]["spec"]
        c = spec["containers"][0]
        self.assertEqual(c["image"], batch.IMAGEN_LIGERA)
        self.assertEqual(c["command"], ["sleep", "infinity"])
        self.assertEqual(c["resources"]["requests"]["cpu"], "1775m")
        self.assertNotIn("livenessProbe", c)
        self.assertEqual(spec["terminationGracePeriodSeconds"], batch.GRACIA_LIGERA_S)



class Control(unittest.TestCase):
    """Piezas puras de `_control.py` y de las averías 5–9 (sin testbed)."""

    def test_config_aplicada(self):
        import _control as ctl
        e = [{"pod": "a", "config": {"rate_rps": 60.0, "max_retries": 0}},
             {"pod": "b", "config": {"rate_rps": 60.0, "max_retries": 0}}]
        self.assertTrue(ctl.config_aplicada(e, {"rate_rps": 60.0}))
        self.assertFalse(ctl.config_aplicada(e, {"rate_rps": 60.0, "max_retries": 3}))
        self.assertFalse(ctl.config_aplicada([], {"rate_rps": 60.0}))      # sin pods: no activa
        self.assertFalse(ctl.config_aplicada([{"pod": "a", "error": "x"}], {"rate_rps": 60.0}))

    def test_en_defecto(self):
        import _control as ctl
        self.assertTrue(ctl.en_defecto([{"pod": "a", "is_default": True}]))
        self.assertTrue(ctl.en_defecto([]))                                # sin pods: nada que deshacer
        self.assertFalse(ctl.en_defecto([{"pod": "a", "is_default": False}]))
        self.assertFalse(ctl.en_defecto([{"pod": "a", "error": "timeout"}]))

    def test_params_activos(self):
        import _control as ctl
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            self.assertEqual(ctl.leer_params(d, {"a": 1}), {"a": 1})
            ctl.guardar_params(d, {"a": 2, "b": 3})
            self.assertEqual(ctl.leer_params(d, {"a": 1, "c": 4}), {"a": 2, "b": 3, "c": 4})

    def test_s5_params_mezcla_replicas(self):
        import s5_sobrecarga_sin_sitio as s5
        p = s5._params({"replicas_ocupacion": {"edge": 2}, "hueco_m": 30})
        self.assertEqual(p["replicas_ocupacion"], {"fog": 3, "cloud": 3, "edge": 2})
        self.assertEqual(p["hueco_m"], 30)
        self.assertEqual(s5._params(None)["replicas_ocupacion"], {"fog": 3, "cloud": 3, "edge": 1})

    def test_s6_log(self):
        import s6_sobrecarga_sin_tasa as s6
        self.assertTrue(s6.log_apagado([{"pod": "a", "access_log": False}]))
        self.assertFalse(s6.log_apagado([{"pod": "a", "access_log": False},
                                         {"pod": "b", "access_log": True}]))  # réplica nueva
        self.assertFalse(s6.log_apagado([]))
        self.assertTrue(s6.log_encendido([{"pod": "a", "access_log": True}]))
        self.assertFalse(s6.log_encendido([{"pod": "a", "error": "x"}]))

    def test_averias_5_a_9_declaran_la_interfaz(self):
        sys.path.insert(0, str(DIR.parent))
        from motor import piezas
        for n, ident in (("s5", 5), ("s6", 6), ("s7", 7), ("s8", 8), ("s9", 9)):
            _, m = piezas.cargar_escenario(n)
            self.assertEqual(m.AVERIA_ID, ident)
            self.assertEqual(m.PERSISTENCIA, "hasta_retirada")
        self.assertTrue(hasattr(piezas.cargar_escenario("s5")[1], "preparar"))
        self.assertFalse(hasattr(piezas.cargar_escenario("s8")[1], "preparar"))  # 07-12-2026

    def test_s8_cambios(self):
        import s8_tormenta_reintentos as s8
        p = s8._params({"tasa_rps": {"edge": 6}})
        self.assertEqual(p["tasa_rps"], {"cloud": 68, "edge": 6})      # mezcla con el defecto
        self.assertEqual(s8._cambios(p, "edge"),
                         {"rate_rps": 6.0, "max_inflight": 100, "max_retries": 5,
                          "retry_backoff_seconds": 0.0})
        self.assertEqual(s8._cambios(p, "cloud")["max_inflight"], 200)
        self.assertEqual(s8._cambios(s8._params(None), "edge")["rate_rps"], 0.0)  # tasa normal
        self.assertEqual(s8._cambios(p, "cloud")["rate_rps"], 68.0)
        self.assertEqual(sum(s8.PARAMS_POR_DEFECTO["tasa_rps"].values()), 68)  # 85 % de 80/s

    def test_s7_carga_solo_el_client_de_cloud(self):
        """10-12-2026 (R24c/R24d): la carga va al client de cloud; el de edge no se toca."""
        import s7_sobrecarga_vista_en_client as s7
        from unittest import mock
        p = s7._params(None)
        self.assertEqual(s7.PRINCIPAL, "cloud")
        self.assertEqual(s7._cambios(p), {"rate_rps": 120.0, "max_inflight": 200})
        self.assertGreater(p["tasa_rps_cloud"], 80)                    # más que el almacén
        llamadas = []
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s7.ctl, "client_config",
                               side_effect=lambda c, cambios=None, ttl_s=None:
                               llamadas.append((c, cambios)) or [{}]), \
             mock.patch.object(s7.ctl, "config_aplicada", return_value=True), \
             mock.patch.object(s7, "_evidencia", return_value={}):
            s7.inject("prueba", None, td)
            self.assertEqual([c for c, _ in llamadas], ["cloud"])
            self.assertEqual(s7.ctl.leer_params(Path(td), {})["tasa_rps_cloud"], 120)

    def test_s7_inject_fallido_deja_normal_el_client_de_cloud(self):
        import s7_sobrecarga_vista_en_client as s7
        from unittest import mock
        resets = []
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s7.ctl, "client_config", return_value=[{"pod": "a", "error": "x"}]), \
             mock.patch.object(s7.ctl, "client_reset", side_effect=lambda c: resets.append(c)), \
             mock.patch.object(s7, "_evidencia", return_value={}):
            with self.assertRaises(RuntimeError):
                s7.inject("prueba", None, td)
        self.assertEqual(resets, ["cloud"])

    def test_s7_presencia_solo_exige_el_client_de_cloud(self):
        import s7_sobrecarga_vista_en_client as s7
        from unittest import mock
        cargado = {"pod": "c", "config": {"rate_rps": 120.0, "max_inflight": 200}}
        normal = {"pod": "e", "config": {"rate_rps": 0.0, "max_inflight": 100}, "is_default": True}
        conf = {"cloud": [cargado], "edge": [normal]}
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s7.ctl, "client_config", side_effect=lambda c: conf[c]), \
             mock.patch.object(s7, "_evidencia", return_value={}):
            self.assertTrue(s7.verificar_activa(td)["ok"])             # edge normal: sigue activa
            conf["cloud"] = [{**normal, "pod": "c2"}]                  # client de cloud reiniciado
            self.assertFalse(s7.verificar_activa(td)["ok"])

    def test_s8_presencia_solo_exige_el_client_principal(self):
        import s8_tormenta_reintentos as s8
        from unittest import mock
        with tempfile.TemporaryDirectory() as td:
            listos = {"cloud": True, "edge": False}                     # edge reiniciado
            with mock.patch.object(s8, "clients_preparados", return_value=(listos, {})), \
                 mock.patch.object(s8, "cola_almacen", return_value={"espera_mediana": 200}), \
                 mock.patch.object(s8.GENERADOR, "presencia", return_value={"presente": False}), \
                 mock.patch.object(s8, "_evidencia", return_value={}):
                self.assertTrue(s8.verificar_activa(td)["ok"])
                listos["cloud"] = False
                self.assertFalse(s8.verificar_activa(td)["ok"])

    def _s8_inject(self, aplicada=True):
        """inject() de s8 con el testbed simulado → (resultado o excepción, orden de llamadas)."""
        import s8_tormenta_reintentos as s8
        from unittest import mock
        orden = []
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s8.ctl, "client_config",
                               side_effect=lambda c, cambios=None, ttl_s=None:
                               orden.append(("config", c, cambios["rate_rps"])) or [{}]), \
             mock.patch.object(s8.ctl, "config_aplicada", return_value=aplicada), \
             mock.patch.object(s8.ctl, "client_reset",
                               side_effect=lambda c: orden.append(("reset", c)) or []), \
             mock.patch.object(s8, "cola_almacen", return_value={"espera_mediana": 0}), \
             mock.patch.object(s8.GENERADOR, "inyectar_hacia_el_target",
                               side_effect=lambda pico, run_id, d:
                               orden.append(("pico", pico["tasa_rps"], pico["t_max_s"]))
                               or {"pids": [1]}), \
             mock.patch.object(s8, "_evidencia", return_value={}):
            try:
                r = s8.inject("prueba", None, td)
                guardados = s8.ctl.leer_params(Path(td), {})
            except RuntimeError as e:
                return e, orden, None
        return r, orden, guardados

    def test_s8_inject_carga_los_clients_y_luego_lanza_el_pico(self):
        r, orden, guardados = self._s8_inject()
        self.assertEqual(sorted(orden[:2]), [("config", "cloud", 68.0), ("config", "edge", 0.0)])
        self.assertEqual(orden[2:], [("pico", 350, 30)])               # el pico, al final
        self.assertIn("t_clients", r)
        self.assertEqual(guardados["tasa_rps"], {"cloud": 68, "edge": 0})   # para verificar_activa

    def test_s8_inject_sin_clients_no_lanza_el_pico(self):
        r, orden, _ = self._s8_inject(aplicada=False)
        self.assertIsInstance(r, RuntimeError)
        self.assertNotIn("pico", [o[0] for o in orden])
        self.assertEqual(sorted(o for o in orden if o[0] == "reset"),
                         [("reset", "cloud"), ("reset", "edge")])        # los deja normales

class VaciarSwap(unittest.TestCase):
    """`vaciar_swap.py` sin testbed (08-12-2026)."""
    MEMINFO = ("MemAvailable:    1048576 kB\nSwapTotal:       2097148 kB\nSwapFree:        1339388 kB\n"
               "/swap.img\n")

    @classmethod
    def setUpClass(cls):
        import importlib
        import subprocess
        from unittest import mock
        cls.sp, cls.mock = subprocess, mock
        cls.vs = importlib.import_module("vaciar_swap")

    def _ok(self, out=""):
        return self.sp.CompletedProcess([], 0, out, "")

    def test_lee_la_memoria(self):
        with self.mock.patch.object(self.vs.nodo, "ssh", return_value=self._ok(self.MEMINFO)):
            m = self.vs.memoria("fog")
        self.assertEqual(m, {"disponible_mi": 1024, "swap_usado_mi": 740, "swap_total_mi": 2048,
                             "dispositivos": ["/swap.img"]})

    def test_decision(self):
        m = {"disponible_mi": 1024, "swap_usado_mi": 740, "dispositivos": ["/swap.img"]}
        self.assertFalse(self.vs.decision(m, 500)["ok"])                 # quedarían 284 MiB
        self.assertTrue(self.vs.decision({**m, "swap_usado_mi": 300}, 500)["ok"])
        self.assertFalse(self.vs.decision({**m, "dispositivos": []}, 500)["ok"])
        self.assertFalse(self.vs.decision({"error": "x"}, 500)["ok"])

    def test_no_vacia_con_campana_en_marcha(self):
        m = {"disponible_mi": 1500, "swap_usado_mi": 300, "dispositivos": ["/swap.img"]}
        with self.mock.patch.object(self.vs, "campana_en_marcha", return_value=["1 run_campaign"]), \
             self.mock.patch.object(self.vs, "memoria", return_value=m), \
             self.mock.patch.object(self.vs, "vaciar") as v, \
             self.mock.patch("sys.stdout"), self.mock.patch("sys.stderr"):
            self.assertEqual(self.vs.main(["fog", "--si"]), 2)
        v.assert_not_called()

    def test_la_clave_va_por_la_entrada_estandar(self):
        with self.mock.patch.object(self.vs.nodo, "_credenciales",
                                    return_value={"fog": ("u@10.0.0.1", "CLAVE-FALSA")}), \
             self.mock.patch.object(self.vs.subprocess, "run", return_value=self._ok()) as run:
            self.vs.vaciar("fog", ["/swap.img"])
        cmd, kw = run.call_args.args[0], run.call_args.kwargs
        self.assertNotIn("CLAVE-FALSA", " ".join(cmd))
        self.assertEqual(kw["input"], "CLAVE-FALSA\n")
        self.assertIn("sudo -S -p '' sh -c 'swapoff /swap.img && swapon /swap.img'", cmd[-1])


if __name__ == "__main__":
    unittest.main()
