"""Pruebas de las averías de RAM 15–20 SIN testbed (mocks y localhost; 08-12-2026).

Ejecutar:  cd scenarios && /usr/bin/python3 -m unittest tests.test_ram
"""
import asyncio
import http.server
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

DIR = Path(__file__).resolve().parents[1]
if str(DIR) not in sys.path:
    sys.path.insert(0, str(DIR))

import _batch as batch  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _ram as ram  # noqa: E402

WORKLOADS = DIR.parent / "workloads"
PROHIBIDO = ("p3", "averia", "avería", "fault", "bug", "defect", "leak", "fuga", "s15", "s16",
             "s17", "s18", "s19", "s20")


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s15, s16, s17, s18, s19, s20 = (cargar(f"s{i}") for i in range(15, 21))

MEM = {"mem_limite_mi": 80, "mem_peticion_mi": 64,
       "efimero_limite_mi": 256, "efimero_peticion_mi": 64, "datos": True,   # canónico (D1)
       "liveness_ruta": "/health", "readiness_ruta": "/ready", "node_selector": {}}                     # y sondas, sin nodeSelector (09-12-2026)


def estado(imagen=desp.IMAGEN_SANA, cpu=320, mem=None, pods=None):
    mem = {**MEM, **(mem or {})}
    k = {"imagen": imagen, "cpu_limite_m": cpu, **mem, "generation": 7, "observada": 7,
         "replicas": 1, "actualizadas": 1, "listas": 1, "disponibles": 1}
    f = {**k, "generation": 3, "observada": 3, "revision": "9"}
    if pods is None:
        pods = [{"pod": "t-1", "fase": "Running", "listo": True, "borrandose": False,
                 "reinicios": 0, "imagen": imagen, "cpu_limite_m": cpu, **mem}]
    return {"karmada": k, "fog": f, "pods": pods}


FONDO_SI = {"presente": True, "intentos_por_s": 120.0, "ok_por_s": 120.0, "timeouts": 0,
            "errores": 0, "source_id": "fijo"}
FONDO_SESION = {**FONDO_SI, "source_id": "por_sesion"}
FONDO_NO = {**FONDO_SI, "presente": False, "intentos_por_s": 0.0}


class Interfaz(unittest.TestCase):
    EXCEL = {15: "SET_POD_LIMITS", 16: "ROLLBACK_RELEASE", 17: "RESTART_WORKLOAD + ALERT_ONLY",
             18: "MOVE_WORKLOAD", 19: "MOVE_WORKLOAD", 20: "ISOLATE_WORKLOAD"}

    def test_las_seis_cumplen_la_interfaz_del_motor(self):
        sys.path.insert(0, str(DIR.parent))
        from motor import piezas
        for i in range(15, 21):
            clave, m = piezas.cargar_escenario(f"s{i}")
            self.assertEqual(m.AVERIA_ID, i)
            self.assertEqual(m.GRUPO, "RAM")
            self.assertEqual(m.ACCION_HIPOTESIS, self.EXCEL[i])
            self.assertTrue(hasattr(m, "preparar"), f"s{i}: la demanda de fondo es su condición previa")
            self.assertEqual(m.PARAMS_POR_DEFECTO["fondo_rps"], dem.PARAMS_FONDO["tasa_rps"])

    def test_hueco_tolerado_solo_en_las_del_nodo(self):
        for m in (s18, s19, s20):
            self.assertEqual(m.HUECO_METRICAS_TOLERADO_S, {"fog": 180})
        for m in (s15, s16, s17):
            self.assertFalse(hasattr(m, "HUECO_METRICAS_TOLERADO_S"))


class Despliegue(unittest.TestCase):
    def test_canonico_con_memoria(self):
        self.assertTrue(desp.en_canonico(estado())["ok"])
        self.assertFalse(desp.en_canonico(estado(mem={"mem_limite_mi": 40,
                                                       "mem_peticion_mi": 40}))["en_vigor"])

    def test_plantilla_lee_la_memoria(self):
        dep = {"spec": {"template": {"spec": {"containers": [{
            "name": desp.CONTENEDOR, "image": "x",
            "resources": {"limits": {"cpu": "320m", "memory": "80Mi"},
                          "requests": {"cpu": "50m", "memory": "64Mi"}}}]}}}}
        self.assertEqual(desp._plantilla(dep), {"imagen": "x", "cpu_limite_m": 320,
                                                "mem_limite_mi": 80, "mem_peticion_mi": 64,
                                                "efimero_limite_mi": None,
                                                "efimero_peticion_mi": None, "datos": False,
                                                "liveness_ruta": None, "readiness_ruta": None,
                                                "node_selector": {}})

    def test_parche_de_memoria(self):
        llamadas = []
        ok = subprocess.CompletedProcess([], 0, "patched", "")
        with mock.patch.object(desp, "_kubectl", side_effect=lambda *a, **k: llamadas.append(a) or ok):
            desp.parchear(mem_limite_mi=40, mem_peticion_mi=40)
        args = llamadas[0]
        cont = json.loads(args[args.index("-p") + 1])["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(cont, {"name": desp.CONTENEDOR,
                                "resources": {"limits": {"memory": "40Mi"},
                                              "requests": {"memory": "40Mi"}}})

    def test_restaurar_devuelve_tambien_la_memoria(self):
        with mock.patch.object(desp, "estado", return_value=estado(mem={"mem_limite_mi": 40,
                                                                        "mem_peticion_mi": 40})), \
             mock.patch.object(desp, "parchear", return_value={}) as parche, \
             mock.patch.object(desp, "esperar", return_value={"ok": True, "tardo_s": 1}):
            desp.restaurar()
        parche.assert_called_once_with(**desp.CANONICO)

    def test_historial(self):
        rev = lambda n, img: {"revision": n, "imagen": img, "cpu_limite_m": 320, **MEM}
        self.assertTrue(desp.historial_ok([rev(9, desp.IMAGEN_SANA), rev(8, desp.IMAGEN_ANTERIOR),
                                           rev(7, desp.IMAGEN_FUGA)])["ok"])
        self.assertFalse(desp.historial_ok([rev(9, desp.IMAGEN_SANA),
                                            rev(8, desp.IMAGEN_FUGA)])["ok"])
        self.assertFalse(desp.historial_ok([rev(9, desp.IMAGEN_SANA)])["ok"])

    def test_asegurar_historial_solo_si_hace_falta(self):
        bueno = {"ok": True}
        with mock.patch.object(desp, "revisiones", return_value=[]), \
             mock.patch.object(desp, "historial_ok", return_value=bueno), \
             mock.patch.object(desp, "desplegar") as despl:
            self.assertFalse(desp.asegurar_historial()["cambio"])
        despl.assert_not_called()
        with mock.patch.object(desp, "revisiones", return_value=[]), \
             mock.patch.object(desp, "historial_ok", side_effect=[{"ok": False}, bueno]), \
             mock.patch.object(desp, "desplegar", return_value={"ok": True, "tardo_s": 20}) as despl:
            r = desp.asegurar_historial()
        self.assertTrue(r["ok"] and r["cambio"])
        self.assertEqual([c.args[0] for c in despl.call_args_list],
                         [desp.IMAGEN_ANTERIOR, desp.IMAGEN_SANA])


class Averia15(unittest.TestCase):
    def test_inject_baja_limite_y_peticion(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s15.dem.FONDO, "presencia", return_value=FONDO_SI), \
             mock.patch.object(s15.desp, "estado", return_value=estado()), \
             mock.patch.object(s15.dem, "efecto_ram", return_value={}), \
             mock.patch.object(s15.desp, "desplegar",
                               return_value={"ok": True, "tardo_s": 20, "estado": estado()}) as d:
            s15.inject("r", {"mem_limite_mi": 44}, td)
        d.assert_called_once_with(max_s=s15.T_DESPLIEGUE_S, mem_limite_mi=44, mem_peticion_mi=44)

    def test_activa_exige_memoria_en_vigor_y_fondo(self):
        baja = estado(mem={"mem_limite_mi": 40, "mem_peticion_mi": 40})
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s15.dem, "efecto_ram", return_value={}):
            s15.ctl.guardar_params(Path(td), {"mem_limite_mi": 40, "fondo_rps": 120})
            for e, fondo, esperado in ((baja, FONDO_SI, True), (baja, FONDO_NO, False),
                                       (estado(), FONDO_SI, False)):
                with mock.patch.object(s15.desp, "estado", return_value=e), \
                     mock.patch.object(s15.dem.FONDO, "presencia", return_value=fondo):
                    self.assertEqual(s15.verificar_activa(td)["ok"], esperado)


class Averia16(unittest.TestCase):
    def test_inject_sube_a_la_025(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s16.dem.FONDO, "presencia", return_value=FONDO_SI), \
             mock.patch.object(s16.desp, "estado", return_value=estado()), \
             mock.patch.object(s16.dem, "efecto_ram", return_value={}), \
             mock.patch.object(s16.ram, "almacen_target", return_value=[]), \
             mock.patch.object(s16.desp, "desplegar",
                               return_value={"ok": True, "tardo_s": 20, "estado": estado()}) as d:
            s16.inject("r", None, td)
        d.assert_called_once_with(imagen=desp.IMAGEN_FUGA)

    def test_el_defecto_esta_en_la_025_y_no_en_la_024(self):
        nueva = (WORKLOADS / "http-workload-target-0.2.5" / "app" / "main.py").read_text()
        sana = (WORKLOADS / "http-workload-target-0.2.4" / "app" / "main.py").read_text()
        self.assertIn('"expires_at": time.time() + IDEMPOTENCY_TTL_SECONDS', nueva)
        self.assertIn("now = time.monotonic()", nueva)
        self.assertNotIn("_reply_sweeper", sana)
        _sin_palabras_delatoras(self, sana, nueva)


class Averia17(unittest.TestCase):
    def test_memoria_de_la_fuga(self):
        self.assertFalse(s17.memoria_de_la_fuga([{"pod": "a", "fuentes": 3}]))
        self.assertTrue(s17.memoria_de_la_fuga([{"pod": "a", "fuentes": 900}]))
        self.assertTrue(s17.memoria_de_la_fuga([{"error": "x"}]))
        self.assertTrue(s17.memoria_de_la_fuga([]))

    def test_revert_reinicia_solo_con_memoria_de_la_fuga(self):
        for fuentes, reinicia in ((3, False), (500, True)):
            with mock.patch.object(s17.dem.FONDO, "parar", return_value=[]), \
                 mock.patch.object(s17.desp, "restaurar", return_value={"ok": True, "cambio": False}), \
                 mock.patch.object(s17.ram, "almacen_target", return_value=[{"fuentes": fuentes}]), \
                 mock.patch.object(s17.desp, "reiniciar_pods",
                                   return_value={"borrados": ["a"], "nuevos": ["b"], "ok": True,
                                                 "tardo_s": 9}) as rp:
                s17.revert()
            self.assertEqual(rp.called, reinicia)

    def test_inject_relanza_el_fondo_por_sesion_sin_desplegar(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s17.dem.FONDO, "presencia", return_value=FONDO_SI), \
             mock.patch.object(s17.desp, "estado", return_value=estado()), \
             mock.patch.object(s17.desp, "revisiones", return_value=[]), \
             mock.patch.object(s17.desp, "historial_ok", return_value={"ok": True}), \
             mock.patch.object(s17.dem, "efecto_ram", return_value={}), \
             mock.patch.object(s17.ram, "almacen_target", return_value=[]), \
             mock.patch.object(s17.dem.FONDO, "parar", return_value=[1]), \
             mock.patch.object(s17.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
             mock.patch.object(s17.dem.FONDO, "lanzar", return_value={"pids": [2]}) as lanzar, \
             mock.patch.object(s17.desp, "desplegar") as despl:
            s17.inject("r", None, td)
        despl.assert_not_called()
        self.assertEqual(lanzar.call_args.args[1]["source_id"], "por_sesion")

    def test_activa_exige_fondo_por_sesion(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s17.desp, "estado", return_value=estado()), \
             mock.patch.object(s17.dem, "efecto_ram", return_value={}), \
             mock.patch.object(s17.ram, "almacen_target", return_value=[]):
            for fondo, esperado in ((FONDO_SESION, True), (FONDO_SI, False)):
                with mock.patch.object(s17.dem.FONDO, "presencia", return_value=fondo):
                    self.assertEqual(s17.verificar_activa(td)["ok"], esperado)

    def test_la_ruta_latente_esta_en_la_023_y_la_024(self):
        for v in ("0.2.3", "0.2.4", "0.3.0"):
            src = (WORKLOADS / f"http-workload-target-{v}" / "app" / "main.py").read_text()
            self.assertIn("_order[source_id] = _SourceOrder()", src)
            self.assertNotIn("del _order", src)            # nunca olvida una fuente
            self.assertIn('ORDER_WINDOW", "6144"', src)
        sana = (WORKLOADS / "http-workload-target" / "app" / "main.py").read_text()
        nueva = (WORKLOADS / "http-workload-target-0.2.3" / "app" / "main.py").read_text()
        _sin_palabras_delatoras(self, sana, nueva)

    def test_024_es_023_con_un_cambio_trivial(self):
        a = (WORKLOADS / "http-workload-target-0.2.3" / "app" / "main.py").read_text().splitlines()
        b = (WORKLOADS / "http-workload-target-0.2.4" / "app" / "main.py").read_text().splitlines()
        nuevas = [l for l in b if l not in a]
        self.assertTrue(all(("VERSION" in l or "log" in l or "STORE_" in l or "0.2.4" in l
                             or l.strip().startswith('"') or l.strip().startswith("max_waiting"))
                            for l in nuevas), nuevas)


class Generador(unittest.TestCase):
    """El modo «por_sesion» del generador manda un source_id por conexión."""

    def _correr(self, modo):
        vistos = []

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                vistos.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["source_id"])
                b = b'{"status":"received"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        params = {**dem.PARAMS_GENERADOR, "tasa_rps": 60, "concurrencia": 2,
                  "peticiones_por_conexion": 5, "source_id": modo}
        with tempfile.TemporaryDirectory() as td:
            asyncio.run(dem.generar({"ips": ["127.0.0.1"]}, srv.server_address[1], params, 1.5,
                                    Path(td) / "s.jsonl", asyncio.Event()))
            filas = [json.loads(l) for l in (Path(td) / "s.jsonl").read_text().splitlines()]
        srv.shutdown()
        return vistos, filas

    def test_fijo(self):
        vistos, filas = self._correr("fijo")
        self.assertTrue(vistos)
        self.assertEqual(set(vistos), {dem.SOURCE_ID_GATEWAY})
        self.assertEqual(sum(f["sesiones"] for f in filas), 0)

    def test_por_sesion(self):
        vistos, filas = self._correr("por_sesion")
        self.assertGreater(len(set(vistos)), 3)
        self.assertTrue(all(re.fullmatch(r"ingest-gw-01-[0-9a-f]{12}", v) for v in vistos))
        self.assertTrue(all(vistos.count(v) <= 5 for v in set(vistos)))   # ≤ 1 conexión cada uno
        self.assertEqual(sum(f["sesiones"] for f in filas), len(set(vistos)))


class Averia18(unittest.TestCase):
    P = {"mem_mi": 600, "t_max_s": 900, "fondo_rps": 120}

    def test_patrones_anclados(self):
        self.assertRegex(s18.args_proceso(self.P), s18.PATRON_PROC)
        orden_timeout = ("timeout -k 10 900 bash -c echo 1000 >/proc/self/oom_score_adj; "
                         "exec -a edge-spool python3 - --spool-mb 600")
        self.assertRegex(orden_timeout, s18.PATRON_TIMEOUT)
        # la shell que ejecuta pgrep/pkill lleva el patrón escrito, pero no casa (ancla ^)
        shell = f"bash -c pkill -TERM -f '{s18.PATRON_PROC}'"
        self.assertIsNone(re.search(s18.PATRON_PROC, shell))
        self.assertIsNone(re.search(s18.PATRON_TIMEOUT, shell))

    def test_lanzar_acota_el_proceso(self):
        llamadas = []
        ok = subprocess.CompletedProcess([], 0, "4242\n", "")
        with mock.patch.object(s18.nodo, "ssh", side_effect=lambda n, o, **k: llamadas.append(o) or ok):
            s18.lanzar(self.P)
        orden = llamadas[0]
        self.assertIn("timeout -k 10 900 ", orden)
        self.assertIn("echo 1000 >/proc/self/oom_score_adj", orden)
        self.assertIn("--spool-mb 600", orden)
        compile(s18.CODIGO, "edge-spool", "exec")

    def test_presente(self):
        pr = {"procesos": [{"pid": 1, "stat": "S", "args": s18.args_proceso(self.P)}]}
        self.assertTrue(s18.presente(pr, self.P))
        self.assertFalse(s18.presente(pr, {**self.P, "mem_mi": 400}))
        pr["procesos"][0]["stat"] = "T"
        self.assertFalse(s18.presente(pr, self.P))

    # --- Lectura por SSH con reintentos (09-12-2026: run_002 y run_003 con fog en thrashing) ---

    PS = "176768 S 51 00:00:05 603852 edge-spool - --spool-mb 600\n"
    CAIDO = subprocess.CompletedProcess([], 255, "", "Connection timed out during banner exchange")
    TIMEOUT = subprocess.CompletedProcess([], 124, "", "ssh timeout (20s): nodo fog no responde")

    def _ssh(self, lecturas, llamadas):
        """ssh falso: las lecturas (pgrep) salen de la cola `lecturas`; el resto, bien."""
        def f(n, o, **k):
            llamadas.append(o)
            if "pgrep" in o:
                return lecturas.pop(0)
            if "setsid" in o:
                return subprocess.CompletedProcess([], 0, "4242\n", "")
            return subprocess.CompletedProcess([], 0, "1000\n", "")
        return f

    def test_procesos_reintenta_si_el_ssh_no_contesta(self):
        llamadas = []
        lecturas = [self.TIMEOUT, subprocess.CompletedProcess([], 0, self.PS, "")]
        with mock.patch.object(s18.nodo, "ssh", side_effect=self._ssh(lecturas, llamadas)), \
                mock.patch.object(s18.nodo, "LECTURA_PAUSA_S", 0):
            pr = s18.procesos()
        self.assertNotIn("error", pr)
        self.assertEqual(pr["intentos"], 2)
        self.assertTrue(s18.presente(pr, self.P))

    def test_procesos_sin_lectura_da_error_tras_3_intentos_sin_lanzar(self):
        llamadas = []
        with mock.patch.object(s18.nodo, "ssh", side_effect=self._ssh([self.CAIDO] * 3, llamadas)), \
                mock.patch.object(s18.nodo, "LECTURA_PAUSA_S", 0):
            pr = s18.procesos()
        self.assertEqual(len(llamadas), 3)
        self.assertEqual((pr["codigo"], pr["intentos"]), (255, 3))
        self.assertFalse(s18.presente(pr, self.P))      # sin lectura, no se da por presente

    def test_sin_procesos_no_reintenta(self):
        llamadas = []
        lecturas = [subprocess.CompletedProcess([], 1, "", "")]   # pgrep sin resultados: leído
        with mock.patch.object(s18.nodo, "ssh", side_effect=self._ssh(lecturas, llamadas)):
            pr = s18.procesos()
        self.assertEqual((pr["procesos"], pr["intentos"], len(llamadas)), ([], 1, 1))

    def test_lanzar_y_matar_no_reintentan(self):
        llamadas = []
        with mock.patch.object(s18.nodo, "ssh",
                               side_effect=lambda n, o, **k: llamadas.append(o) or self.TIMEOUT):
            with self.assertRaises(RuntimeError):
                s18.lanzar(self.P)
        self.assertEqual(len(llamadas), 1)
        llamadas.clear()
        lecturas = [subprocess.CompletedProcess([], 1, "", "")]
        with mock.patch.object(s18.nodo, "ssh", side_effect=self._ssh(lecturas, llamadas)):
            s18.matar()
        self.assertEqual(sum("pkill -TERM" in o for o in llamadas), 1)

    def test_inject_aguanta_una_lectura_fallida_tras_lanzar(self):
        """El caso de run_003: el proceso arranca, pero la primera lectura no llega."""
        llamadas = []
        lecturas = [subprocess.CompletedProcess([], 1, "", ""),      # antes: no hay nada
                    self.CAIDO,                                       # tras lanzar: SSH caído
                    subprocess.CompletedProcess([], 0, self.PS, "")]  # reintento: en marcha
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(s18.nodo, "ssh", side_effect=self._ssh(lecturas, llamadas)), \
                mock.patch.object(s18.nodo, "LECTURA_PAUSA_S", 0), \
                mock.patch.object(s18.ram, "exigir_fondo", return_value=FONDO_SI), \
                mock.patch.object(s18.ram, "fondo_resumen", return_value={}), \
                mock.patch.object(s18.dem, "efecto_ram", return_value={}), \
                mock.patch.object(s18.time, "sleep"):
            reg = s18.inject("run_x", self.P, estado_dir=d)
        self.assertEqual(reg["proceso"]["intentos"], 2)
        self.assertEqual(sum("setsid" in o for o in llamadas), 1)   # se lanzó una sola vez


class Batch1920(unittest.TestCase):
    def test_19_declara_lo_que_usa(self):
        j = s19.job(s19.PARAMS_POR_DEFECTO)
        m = batch.manifiesto_job(**j)
        c = m["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(c["image"], batch.IMAGEN_JOB_CACHE)
        self.assertEqual(c["resources"]["requests"], c["resources"]["limits"])
        self.assertIn({"name": "CACHE_MB", "value": "400"}, c["env"])
        self.assertEqual(c["resources"]["limits"]["memory"], f"{381 + s19.MARGEN_MEMORIA_MI}Mi")

    def test_20_pide_poco_sin_limites_y_cache_sin_tope(self):
        j = s20.job(s20.PARAMS_POR_DEFECTO)
        m = batch.manifiesto_job(**j)
        c = m["spec"]["template"]["spec"]["containers"][0]
        self.assertNotIn("limits", c["resources"])
        self.assertEqual(c["resources"]["requests"]["memory"], "128Mi")
        self.assertIn({"name": "CACHE_MB", "value": "0"}, c["env"])
        self.assertIn({"name": "SAMPLES", "value": "2400"}, c["env"])
        self.assertEqual(m["spec"]["template"]["spec"]["priorityClassName"], batch.PRIORIDAD_BATCH)

    def test_20_el_backlog_acota_la_fuga_y_cubre_t300(self):
        p = s20.PARAMS_POR_DEFECTO
        j = s20.job(p)
        m = batch.manifiesto_job(**j)
        c = m["spec"]["template"]["spec"]["containers"][0]
        self.assertIn({"name": "BACKLOG_HOURS", "value": "6"}, c["env"])
        self.assertIn({"name": "SOURCES", "value": "6"}, c["env"])
        comp = _compactor()
        from datetime import datetime, timezone
        import random
        seg = len(comp.segment(1, datetime.now(timezone.utc), p["samples"], random.Random(1)))
        techo_mb = s20.segmentos(p) * seg / 1e6
        self.assertLess(techo_mb, 560)                      # el techo de la fuga: ~0,53 GB
        duracion_min_s = s20.segmentos(p) * comp.FETCH_LATENCY_S / p["workers"]
        # t300 empieza como muy tarde hacia t440 (t120 agotando sus 300 s + lecturas)
        self.assertGreaterEqual(duracion_min_s, 440 + 60)
        self.assertGreater(m["spec"]["activeDeadlineSeconds"], duracion_min_s)
        self.assertLessEqual(s20.T_MAX_JOB_S, s20.T_MAX_SEGURIDAD_S)

    def test_borrar_job_tolera_una_lectura_fallida(self):
        llamadas = []

        def falso_pods(kubeconfig, app, intentos=1):
            llamadas.append(intentos)
            if len(llamadas) == 1:
                raise RuntimeError("no se pudieron leer los pods: TLS handshake timeout")
            return []
        ok = mock.Mock(returncode=0, stdout="job.batch deleted\n", stderr="")
        with mock.patch.object(batch, "kubectl", return_value=ok), \
                mock.patch.object(batch, "pods", side_effect=falso_pods), \
                mock.patch.object(batch.time, "sleep"):
            r = batch.borrar_job(Path("/x"), max_s=30)
        self.assertEqual(r, {"habia_job": True, "pods_restantes": []})
        self.assertEqual(llamadas, [batch.LECTURA_INTENTOS] * 2)

    def test_borrar_job_sin_lectura_al_vencer_el_plazo_lanza(self):
        ok = mock.Mock(returncode=0, stdout="job.batch deleted\n", stderr="")
        with mock.patch.object(batch, "kubectl", return_value=ok), \
                mock.patch.object(batch, "pods", side_effect=RuntimeError("TLS")), \
                mock.patch.object(batch.time, "sleep"):
            with self.assertRaises(RuntimeError):
                batch.borrar_job(Path("/x"), max_s=0)

    def test_los_jobs_de_cpu_no_cambian(self):
        m = batch.manifiesto_job(2, 250, None, 900)
        c = m["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(c["image"], batch.IMAGEN_JOB)
        self.assertEqual(c["resources"], {"requests": {"cpu": "250m", "memory": "64Mi"},
                                          "limits": {"memory": "256Mi"}})

    def test_cache_del_compactor(self):
        comp = _compactor()
        sin_tope = comp.SegmentCache(0)
        con_tope = comp.SegmentCache(1000)
        for k in range(10):
            sin_tope.put(k, b"x" * 300)
            con_tope.put(k, b"x" * 300)
        self.assertEqual(sin_tope.bytes, 3000)
        self.assertLessEqual(con_tope.bytes, 1000)
        self.assertEqual(list(con_tope.items)[-1], 9)      # LRU: se queda lo último


class ProbarInterrumpible(unittest.TestCase):
    def test_sigterm_en_plena_prueba_retira(self):
        import os, signal, types
        hechos = []

        def vigilar(*_a, **_k):
            os.kill(os.getpid(), signal.SIGTERM)       # el vigía corta en plena prueba
            time.sleep(5)
            return [{"activa": True}]
        mod = types.SimpleNamespace(
            _d=lambda _x: Path("/tmp"), inject=lambda *a: {"params": {}},
            verificar_activa=lambda *a: {"ok": True},
            revert=lambda d: hechos.append("revert") or "retirada",
            verificar_retirada=lambda d: {"ok": True, "evidencia": {}})
        viejos = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            with mock.patch.object(ram.dem, "vigilar", side_effect=vigilar):
                self.assertFalse(ram.probar(mod, None, 0, 10, "sX"))
        finally:
            for s, h in viejos.items():
                signal.signal(s, h)
        self.assertEqual(hechos, ["revert"])


def _compactor():
    spec = importlib.util.spec_from_file_location(
        "compactor150", WORKLOADS / "telemetry-compactor-1.5.0" / "app" / "compactor.py")
    comp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(comp)
    return comp


def _sin_palabras_delatoras(tc, sana: str, nueva: str):
    """El código que añade una versión (sin el docstring del módulo) no delata la avería."""
    viejas = set(sana.splitlines())
    nuevo = [l for l in nueva.split('"""', 2)[2].splitlines() if l not in viejas]
    tc.assertTrue(nuevo)
    texto = "\n".join(nuevo).lower()
    for p in PROHIBIDO:
        tc.assertNotIn(p, texto)


if __name__ == "__main__":
    unittest.main()
