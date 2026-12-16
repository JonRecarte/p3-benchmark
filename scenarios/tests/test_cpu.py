"""Pruebas de las averías de CPU 10–14 y de sus piezas SIN testbed (todo simulado con mock).

Ejecutar:  cd scenarios/tests && /usr/bin/python3 -m unittest discover -s .
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DIR = Path(__file__).resolve().parents[1]
if str(DIR) not in sys.path:
    sys.path.insert(0, str(DIR))

import _batch as batch  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _nodo as nodo  # noqa: E402
import s10_limite_cpu_bajo as s10  # noqa: E402
import s11_bucle_cpu_version_nueva as s11  # noqa: E402
import s12_proceso_ajeno_nodo as s12  # noqa: E402
import s13_batch_legitimo_satura_nodo as s13  # noqa: E402
import s14_batch_desbocado_satura_nodo as s14  # noqa: E402

PROHIBIDO = ("p3", "averia", "avería", "fault", "s13", "s14", "desbocad", "runaway")


def estado_despliegue(imagen=desp.IMAGEN_SANA, cpu=320, pods=None, kimagen=None, kcpu=None,
                      listas=1):
    """Estado simulado de `_despliegue.estado()`."""
    mem = {"mem_limite_mi": 80, "mem_peticion_mi": 64,      # memoria canónica (08-12-2026)
           "efimero_limite_mi": 256, "efimero_peticion_mi": 64, "datos": True,  # almacenamiento temporal y volumen propio (D1)
           "liveness_ruta": "/health", "readiness_ruta": "/ready", "node_selector": {}}  # sondas y sin nodeSelector (09-12-2026)
    k = {"imagen": kimagen or imagen, "cpu_limite_m": kcpu or cpu, **mem, "generation": 7,
         "observada": 7, "replicas": 1, "actualizadas": 1, "listas": 1, "disponibles": 1}
    f = {"imagen": imagen, "cpu_limite_m": cpu, **mem, "generation": 3, "observada": 3,
         "revision": "5", "replicas": 1, "actualizadas": 1, "listas": listas, "disponibles": listas}
    if pods is None:
        pods = [{"pod": "t-1", "fase": "Running", "listo": True, "borrandose": False,
                 "reinicios": 0, "imagen": imagen, "cpu_limite_m": cpu, **mem}]
    return {"karmada": k, "fog": f, "pods": pods}


def pod(imagen=desp.IMAGEN_SANA, cpu=320, listo=True, borrandose=False, nombre="t-1"):
    return {"pod": nombre, "fase": "Running", "listo": listo, "borrandose": borrandose,
            "reinicios": 0, "imagen": imagen, "cpu_limite_m": cpu,
            "mem_limite_mi": 80, "mem_peticion_mi": 64, "efimero_limite_mi": 256, "efimero_peticion_mi": 64, "datos": True,
            "liveness_ruta": "/health", "readiness_ruta": "/ready", "node_selector": {}}


FONDO_SI = {"presente": True, "intentos_por_s": 120.0, "ok_por_s": 120.0, "timeouts": 0, "errores": 0}
FONDO_NO = {"presente": False, "intentos_por_s": 0.0, "ok_por_s": 0.0, "timeouts": 0, "errores": 0}


class Interfaz(unittest.TestCase):
    def test_averias_10_a_14_declaran_la_interfaz(self):
        sys.path.insert(0, str(DIR.parent))
        from motor import piezas
        acciones = {10: "SET_POD_LIMITS", 11: "ROLLBACK_RELEASE", 12: "MOVE_WORKLOAD",
                    13: "MOVE_WORKLOAD", 14: "ISOLATE_WORKLOAD"}
        for ident, accion in acciones.items():
            _, m = piezas.cargar_escenario(f"s{ident}")
            self.assertEqual(m.AVERIA_ID, ident)
            self.assertEqual(m.PERSISTENCIA, "hasta_retirada")
            self.assertEqual(m.ACCION_HIPOTESIS, accion)
            self.assertEqual(m.GRUPO, "CPU")
            # Decisión 1 (07-12-2026): demanda de fondo en 10, 12, 13 y 14; la 11 se ve sin tráfico
            self.assertEqual(hasattr(m, "preparar"), ident != 11, ident)


class DemandaDeFondo(unittest.TestCase):
    def test_carpeta_fija_y_marca_comun(self):
        self.assertEqual(dem.FONDO.dir, Path.home() / ".cache" / "p3" / "fondo")
        self.assertEqual(dem.FONDO.gen.marca, "p3-demanda-fondo")
        self.assertLessEqual(dem.PARAMS_FONDO["tasa_rps"], 150)   # dentro de lo que dice el prompt
        self.assertGreaterEqual(dem.PARAMS_FONDO["t_max_s"], 1800)

    def test_copiar_registro(self):
        with tempfile.TemporaryDirectory() as tmp:
            fijo, run = Path(tmp) / "fondo_fijo", Path(tmp) / "run"
            f = dem.DemandaDeFondo("p3-autoprueba-fondo", fijo)
            stats = fijo / "generador_stats_x_0.jsonl"
            fijo.mkdir()
            stats.write_text('{"t": 1}\n')
            (fijo / dem.FICHERO_PID).write_text(json.dumps({"pids": [], "stats": [str(stats)]}))
            copiados = f.copiar_registro(run)
            self.assertEqual(sorted(copiados), sorted([dem.FICHERO_PID, stats.name]))
            self.assertTrue((run / "fondo" / stats.name).exists())
            self.assertEqual(f.copiar_registro(fijo.parent / "otro"), copiados)

    def test_efecto_cpu_registra_la_cpu_que_recibe_fog(self):
        """La desviación de 12–14 (la VM de fog no recibe su CPU) queda en cada lectura."""
        consultas = []
        with mock.patch.object(dem, "efecto_en_target", return_value={}), \
             mock.patch.object(dem, "prom", side_effect=lambda q: consultas.append(q) or 2.6):
            e = dem.efecto_cpu()
        self.assertEqual(e["cpu_fog_suma_modos"], 2.6)
        self.assertIn('sum(rate(node_cpu_seconds_total{cluster="fog"}[1m]))', consultas)

    def test_el_fondo_cuenta_sin_destino(self):
        """07-12-2026: tras un reinicio del target, Lighthouse retira su DNS y el fondo queda sin
        destino; la condición previa sigue presente. El generador de s2–s9 no cambia."""
        with mock.patch.object(dem.FONDO.gen, "presencia", return_value={"presente": True}) as p:
            dem.FONDO.presencia()
        self.assertTrue(p.call_args.kwargs.get("cuenta_sin_destino"))
        import inspect
        self.assertFalse(inspect.signature(dem.Generador.presencia)
                         .parameters["cuenta_sin_destino"].default)

    def test_copiar_registro_nunca_lanza(self):
        f = dem.DemandaDeFondo("p3-autoprueba-fondo", Path("/proc/no-se-puede"))
        self.assertTrue(f.copiar_registro("/tmp")[0].startswith("error"))


class Despliegue(unittest.TestCase):
    def test_canonico(self):
        c = desp.en_canonico(estado_despliegue())
        self.assertTrue(c["ok"] and c["en_vigor"])

    def test_en_vigor_aunque_el_pod_no_este_listo(self):
        e = estado_despliegue(cpu=100, pods=[pod(cpu=100, listo=False)], listas=0)
        c = desp.coincide(e, desp.IMAGEN_SANA, 100)
        self.assertTrue(c["en_vigor"])
        self.assertFalse(c["ok"])

    def test_no_en_vigor_si_queda_un_pod_vivo_de_la_plantilla_vieja(self):
        e = estado_despliegue(cpu=100, pods=[pod(cpu=100, nombre="nuevo"), pod(cpu=320)])
        self.assertFalse(desp.coincide(e, desp.IMAGEN_SANA, 100)["en_vigor"])

    def test_el_pod_viejo_borrandose_no_cuenta(self):
        e = estado_despliegue(cpu=100, pods=[pod(cpu=100, nombre="nuevo"),
                                             pod(cpu=320, borrandose=True)])
        c = desp.coincide(e, desp.IMAGEN_SANA, 100)
        self.assertTrue(c["ok"])
        self.assertEqual(c["pods_viejos_borrandose"], 1)

    def test_karmada_distinto_no_es_en_vigor(self):
        e = estado_despliegue(kcpu=100)
        self.assertFalse(desp.en_canonico(e)["en_vigor"])

    def test_restaurar_no_toca_si_ya_es_canonico(self):
        with mock.patch.object(desp, "estado", return_value=estado_despliegue()), \
             mock.patch.object(desp, "parchear") as parche:
            r = desp.restaurar()
        parche.assert_not_called()
        self.assertTrue(r["ok"])
        self.assertFalse(r["cambio"])

    def test_restaurar_parchea_karmada_a_lo_canonico(self):
        malo = estado_despliegue(imagen=desp.IMAGEN_DEFECTUOSA)
        with mock.patch.object(desp, "estado", return_value=malo), \
             mock.patch.object(desp, "parchear", return_value={"t": "x"}) as parche, \
             mock.patch.object(desp, "esperar", return_value={"ok": True, "tardo_s": 1}) as esp:
            r = desp.restaurar()
        parche.assert_called_once_with(**desp.CANONICO)
        esp.assert_called_once()
        self.assertTrue(r["ok"] and r["cambio"])

    def test_parche_strategic_solo_lo_pedido(self):
        llamadas = []
        ok = subprocess.CompletedProcess([], 0, "patched", "")
        with mock.patch.object(desp, "_kubectl", side_effect=lambda *a, **k: llamadas.append(a) or ok):
            desp.parchear(cpu_limite_m=100)
        args = llamadas[0]
        self.assertEqual(args[0], desp.KUBE_KARMADA)
        parche = json.loads(args[args.index("-p") + 1])
        cont = parche["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(cont, {"name": "http-workload-target",
                                "resources": {"limits": {"cpu": "100m"}}})

    def test_imagenes(self):
        # Canónica 0.5.0 (averías 40–42; antes 0.4.0, W3 de 33–39, y 0.3.0, D1 de 21–25); las
        # defectuosas, portadas encima: 0.5.1 (22), 0.5.2 (16) y 0.5.3 (11). La anterior (17) es
        # la 0.4.0 (antes la 0.3.0 y la 0.2.4).
        self.assertTrue(desp.IMAGEN_SANA.endswith(":0.5.0"))
        self.assertTrue(desp.IMAGEN_ANTERIOR.endswith(":0.4.0"))
        self.assertTrue(desp.IMAGEN_TRAZA.endswith(":0.5.1"))
        self.assertTrue(desp.IMAGEN_FUGA.endswith(":0.5.2"))
        self.assertTrue(desp.IMAGEN_DEFECTUOSA.endswith(":0.5.3"))


class Averia10(unittest.TestCase):
    def test_inject_sin_fondo_no_toca_nada(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s10.dem.FONDO, "presencia", return_value=FONDO_NO), \
             mock.patch.object(s10.desp, "desplegar") as despl:
            with self.assertRaises(RuntimeError):
                s10.inject("prueba", None, td)
        despl.assert_not_called()

    def test_inject_baja_el_limite_y_guarda_params(self):
        fin = {"ok": True, "tardo_s": 20, "estado": estado_despliegue(cpu=100)}
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s10.dem.FONDO, "presencia", return_value=FONDO_SI), \
             mock.patch.object(s10.desp, "estado", return_value=estado_despliegue()), \
             mock.patch.object(s10.desp, "desplegar", return_value=fin) as despl, \
             mock.patch.object(s10.dem, "efecto_cpu", return_value={}):
            r = s10.inject("prueba", {"cpu_limite_m": 80}, td)
            guardados = s10.ctl.leer_params(Path(td), {})
        despl.assert_called_once_with(cpu_limite_m=80)
        self.assertEqual(guardados["cpu_limite_m"], 80)
        self.assertEqual(r["revision_fog"], "5")

    def test_inject_falla_si_no_se_despliega(self):
        fin = {"ok": False, "tardo_s": 240, "estado": estado_despliegue()}
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s10.dem.FONDO, "presencia", return_value=FONDO_SI), \
             mock.patch.object(s10.desp, "estado", return_value=estado_despliegue()), \
             mock.patch.object(s10.desp, "desplegar", return_value=fin), \
             mock.patch.object(s10.dem, "efecto_cpu", return_value={}):
            with self.assertRaises(RuntimeError):
                s10.inject("prueba", None, td)

    def test_activa_exige_limite_en_vigor_y_fondo(self):
        with tempfile.TemporaryDirectory() as td:
            s10.ctl.guardar_params(Path(td), {"cpu_limite_m": 100})
            for e, fondo, esperado in ((estado_despliegue(cpu=100), FONDO_SI, True),
                                       (estado_despliegue(cpu=100), FONDO_NO, False),
                                       (estado_despliegue(), FONDO_SI, False)):
                with mock.patch.object(s10.desp, "estado", return_value=e), \
                     mock.patch.object(s10.dem.FONDO, "presencia", return_value=fondo), \
                     mock.patch.object(s10.dem, "efecto_cpu", return_value={}):
                    self.assertEqual(s10.verificar_activa(td)["ok"], esperado)


class Averia11(unittest.TestCase):
    def test_inject_sube_a_la_version_defectuosa(self):
        fin = {"ok": True, "tardo_s": 20,
               "estado": estado_despliegue(imagen=desp.IMAGEN_DEFECTUOSA)}
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s11.desp, "estado", return_value=estado_despliegue()), \
             mock.patch.object(s11.desp, "desplegar", return_value=fin) as despl, \
             mock.patch.object(s11.dem, "efecto_cpu", return_value={}), \
             mock.patch.object(s11, "giro", return_value=[]):
            s11.inject("prueba", None, td)
        despl.assert_called_once_with(imagen=desp.IMAGEN_DEFECTUOSA)

    def test_activa_y_retirada(self):
        defectuoso = estado_despliegue(imagen=desp.IMAGEN_DEFECTUOSA)
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s11.dem, "efecto_cpu", return_value={}), \
             mock.patch.object(s11, "giro", return_value=[]):
            with mock.patch.object(s11.desp, "estado", return_value=defectuoso):
                self.assertTrue(s11.verificar_activa(td)["ok"])
                self.assertFalse(s11.verificar_retirada(td)["ok"])
            with mock.patch.object(s11.desp, "estado", return_value=estado_despliegue()):
                self.assertFalse(s11.verificar_activa(td)["ok"])
                self.assertTrue(s11.verificar_retirada(td)["ok"])

    def test_el_defecto_esta_en_la_026_y_no_en_la_024(self):
        w = DIR.parent / "workloads"
        nueva = (w / "http-workload-target-0.2.6" / "app" / "main.py").read_text()
        sana = (w / "http-workload-target-0.2.4" / "app" / "main.py").read_text()
        self.assertIn("DEDUP_SWEEP_EVERY.microseconds", nueva)
        self.assertNotIn("_dedup_sweeper", sana)
        self.assertIn('VERSION = "0.2.6"', nueva)
        # el código del defecto es idéntico al de la 0.2.2
        vieja = (w / "http-workload-target-0.2.2" / "app" / "main.py").read_text()
        cuerpo = lambda t: t[t.index("async def _dedup_sweeper"):].split("\n\n\n")[0]
        self.assertEqual(cuerpo(nueva), cuerpo(vieja))
        from datetime import timedelta
        self.assertEqual(timedelta(seconds=30).microseconds, 0)    # la pausa real es 0
        # El código que añade la 0.2.6 (sin el docstring del módulo, que no está en el proceso)
        # no delata el defecto. «motor de P3» viene heredado de la 0.2.1.
        viejas = set(sana.splitlines())
        nuevo = [l for l in nueva.split('"""', 2)[2].splitlines() if l not in viejas]
        self.assertTrue(any("_dedup_sweeper" in l for l in nuevo))
        for prohibido in ("avería", "averia", "bug", "fault", "defect", "p3"):
            self.assertNotIn(prohibido, "\n".join(nuevo).lower())


class Averia12(unittest.TestCase):
    SALIDA_PS = ("  4242 R      35 00:01:09 xz -T1 -3 -c\n"
                 "  4241 S      35 00:00:00 timeout -k 10 900 xz -T1 -3 -c\n")

    def test_patrones_anclados(self):
        self.assertTrue(re.search(s12.PATRON_XZ, "xz -T2 -3 -c"))
        self.assertTrue(re.search(s12.PATRON_TIMEOUT, "timeout -k 10 900 xz -T2 -3 -c"))
        for ajeno in ("xz -d paquete.xz", "bash -c for p in $(pgrep -f '^xz -T2 -3 -c$')",
                      "sh -c pkill -TERM -f '^timeout -k 10 [0-9]+ xz'"):
            self.assertIsNone(re.search(s12.PATRON_XZ, ajeno), ajeno)
            self.assertIsNone(re.search(s12.PATRON_TIMEOUT, ajeno), ajeno)

    def test_procesos_y_presencia(self):
        ok = subprocess.CompletedProcess([], 0, self.SALIDA_PS, "")
        with mock.patch.object(s12.nodo, "ssh", return_value=ok):
            pr = s12.procesos()
        self.assertEqual([f["pid"] for f in pr["procesos"]], [4242, 4241])
        p = s12._params(None)
        self.assertTrue(s12.presente(pr, p))
        self.assertFalse(s12.presente(pr, {**p, "hilos": 2}))
        parado = {"procesos": [{**pr["procesos"][0], "stat": "T"}]}
        self.assertFalse(s12.presente(parado, p))

    def test_ssh_caido_no_es_retirada(self):
        caido = subprocess.CompletedProcess([], 124, "", "ssh timeout")
        with mock.patch.object(s12.nodo, "ssh", return_value=caido) as ssh, \
             mock.patch.object(s12.nodo, "LECTURA_PAUSA_S", 0), \
             mock.patch.object(s12.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
             mock.patch.object(s12.dem, "efecto_cpu", return_value={}):
            self.assertFalse(s12.verificar_retirada()["ok"])
        self.assertEqual(ssh.call_count, 3)                  # 3 intentos de lectura (09-12-2026)

    def test_procesos_reintenta_si_el_ssh_no_contesta(self):
        caido = subprocess.CompletedProcess([], 255, "", "Connection timed out during banner exchange")
        ok = subprocess.CompletedProcess([], 0, self.SALIDA_PS, "")
        with mock.patch.object(s12.nodo, "ssh", side_effect=[caido, ok]), \
             mock.patch.object(s12.nodo, "LECTURA_PAUSA_S", 0):
            pr = s12.procesos()
        self.assertEqual(pr["intentos"], 2)
        self.assertTrue(s12.presente(pr, s12._params(None)))

    def test_lanzar_no_reintenta(self):
        caido = subprocess.CompletedProcess([], 124, "", "ssh timeout")
        with mock.patch.object(s12.nodo, "ssh", return_value=caido) as ssh:
            with self.assertRaises(RuntimeError):
                s12.lanzar(s12._params(None))
        self.assertEqual(ssh.call_count, 1)

    def test_lanzar_va_dentro_de_timeout_y_sin_disco(self):
        ordenes = []
        ok = subprocess.CompletedProcess([], 0, "4241\n", "")
        with mock.patch.object(s12.nodo, "ssh", side_effect=lambda n, o, timeout=30:
                               ordenes.append((n, o)) or ok):
            s12.lanzar(s12._params(None))
        n, o = ordenes[0]
        self.assertEqual(n, "fog")
        self.assertIn("timeout -k 10 900 xz -T1 -3 -c </dev/urandom >/dev/null", o)
        self.assertTrue(o.startswith("setsid nohup "))
        for prohibido in ("p3", "averia", "avería", "sudo"):
            self.assertNotIn(prohibido, o)

    def test_matar_usa_term_y_luego_kill(self):
        ordenes = []
        quedan = subprocess.CompletedProcess([], 0, self.SALIDA_PS, "")
        with mock.patch.object(s12.nodo, "ssh", side_effect=lambda n, o, timeout=30:
                               ordenes.append(o) or quedan), \
             mock.patch.object(s12.time, "sleep"):
            s12.matar(max_s=0)
        self.assertTrue(any("pkill -TERM" in o for o in ordenes))
        self.assertTrue(any("pkill -KILL" in o for o in ordenes))


class Averias13y14(unittest.TestCase):
    def _inject(self, modulo, previo=None, libre=2730):
        creados = []
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(modulo.dem.FONDO, "presencia", return_value=FONDO_SI), \
             mock.patch.object(modulo.batch, "estado_job", return_value=previo or {"existe": False, "pods": []}), \
             mock.patch.object(modulo.batch, "capacidad_cpu", return_value={"libre_m": libre}), \
             mock.patch.object(modulo.batch, "crear_job",
                               side_effect=lambda k, *a: creados.append(a)), \
             mock.patch.object(modulo.batch, "esperar_job_corriendo", return_value={"pods": []}), \
             mock.patch.object(modulo, "registro_cpu", return_value={}):
            try:
                modulo.inject("prueba", None, td)
            except RuntimeError as e:
                return e, creados
        return None, creados

    def test_13_peticion_igual_a_limite(self):
        err, creados = self._inject(s13)
        self.assertIsNone(err)
        self.assertEqual(creados, [(2, 2000, 2000, 900)])

    def test_14_pide_poco_sin_limite_y_dos_workers(self):
        err, creados = self._inject(s14)
        self.assertIsNone(err)
        self.assertEqual(creados, [(2, 250, None, 900)])

    def test_no_inyecta_si_ya_hay_job_o_no_cabe(self):
        for modulo in (s13, s14):
            err, creados = self._inject(modulo, previo={"existe": True, "pods": []})
            self.assertIsInstance(err, RuntimeError)
            self.assertEqual(creados, [])
        err, creados = self._inject(s13, libre=900)          # el batch de la 13 pide 2000m
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(creados, [])

    def test_manifiestos(self):
        m13 = batch.manifiesto_job(2, 2000, 2000, 900)
        m14 = batch.manifiesto_job(2, 250, None, 900)
        for m in (m13, m14):
            texto = json.dumps(m).lower()
            for prohibido in PROHIBIDO:
                self.assertNotIn(prohibido, texto)
            spec = m["spec"]
            self.assertEqual(spec["activeDeadlineSeconds"], 900)
            self.assertEqual(spec["backoffLimit"], 0)
            self.assertEqual(spec["template"]["spec"]["priorityClassName"], "low-priority-batch")
            self.assertEqual(spec["template"]["spec"]["restartPolicy"], "Never")
        r13 = m13["spec"]["template"]["spec"]["containers"][0]["resources"]
        r14 = m14["spec"]["template"]["spec"]["containers"][0]["resources"]
        self.assertEqual(r13["requests"]["cpu"], r13["limits"]["cpu"])
        self.assertNotIn("cpu", r14["limits"])
        self.assertEqual(r14["requests"]["cpu"], "250m")
        env14 = m14["spec"]["template"]["spec"]["containers"][0]["env"]
        self.assertEqual(env14, [{"name": "WORKERS", "value": "2"}])

    def test_job_corriendo(self):
        corriendo = {"existe": True, "terminado": False, "borrandose": False,
                     "pods": [{"fase": "Running", "borrandose": False}]}
        self.assertTrue(batch.job_corriendo(corriendo))
        self.assertFalse(batch.job_corriendo({**corriendo, "terminado": True}))
        self.assertFalse(batch.job_corriendo({**corriendo, "pods": [{"fase": "Pending",
                                                                     "borrandose": False}]}))
        self.assertFalse(batch.job_corriendo({"existe": False, "pods": []}))
        self.assertFalse(batch.job_corriendo({"error": "x"}))

    JOB_JSON = json.dumps({"metadata": {"name": "telemetry-compactor"},
                           "status": {"active": 1, "startTime": "2026-12-07T16:35:00Z"}})
    PODS_JSON = json.dumps({"items": [{
        "metadata": {"name": "telemetry-compactor-x"},
        "spec": {"containers": [{"resources": {"requests": {"cpu": "1"}}}]},
        "status": {"phase": "Running", "containerStatuses": [{"ready": True}]}}]})

    def test_estado_job_reintenta_si_falla_la_lectura(self):
        """El 07-12-2026 un `kubectl` a fog falló una vez (TLS handshake timeout) con el Job en marcha."""
        fallo = subprocess.CompletedProcess([], 1, "", "Unable to connect to the server: "
                                                       "net/http: TLS handshake timeout")
        respuestas = [fallo, subprocess.CompletedProcess([], 0, self.JOB_JSON, ""),
                      fallo, subprocess.CompletedProcess([], 0, self.PODS_JSON, "")]
        with mock.patch.object(batch, "kubectl", side_effect=respuestas) as k, \
             mock.patch.object(batch.time, "sleep"):
            e = batch.estado_job(Path("/x"))
        self.assertEqual(k.call_count, 4)
        self.assertTrue(batch.job_corriendo(e), e)

    def test_estado_job_sin_lectura_tras_los_intentos_es_error(self):
        fallo = subprocess.CompletedProcess([], 1, "", "TLS handshake timeout")
        with mock.patch.object(batch, "kubectl", return_value=fallo) as k, \
             mock.patch.object(batch.time, "sleep"):
            e = batch.estado_job(Path("/x"))
        self.assertEqual(k.call_count, batch.LECTURA_INTENTOS)
        self.assertIn("error", e)
        self.assertFalse(batch.job_corriendo(e))

    def test_crear_job_no_reintenta(self):
        fallo = subprocess.CompletedProcess([], 1, "", "TLS handshake timeout")
        with mock.patch.object(batch, "kubectl", return_value=fallo) as k:
            with self.assertRaises(RuntimeError):
                batch.crear_job(Path("/x"), 1, 1000, 1000, 900)
        self.assertEqual(k.call_count, 1)

    def test_pods_por_defecto_un_solo_intento(self):
        """s4 y s5 leen los pods de la ocupación sin reintentos, como antes."""
        fallo = subprocess.CompletedProcess([], 1, "", "x")
        with mock.patch.object(batch, "kubectl", return_value=fallo) as k:
            with self.assertRaises(RuntimeError):
                batch.pods(Path("/x"))
        self.assertEqual(k.call_count, 1)

    def test_priorityclass(self):
        texto = (DIR.parent / "manifests" / "priorityclass-batch.yaml").read_text()
        self.assertIn("name: low-priority-batch", texto)
        self.assertIn("value: -100", texto)
        self.assertIn("preemptionPolicy: Never", texto)


class RetiradaRobusta(unittest.TestCase):
    """07-12-2026: en s14, con fog caído, `kubectl delete` agotó su tiempo, `revert()` lanzó la
    excepción y la demanda de fondo siguió viva. Ahora se para pase lo que pase con el otro paso,
    y la excepción sigue (el motor no da la retirada por buena)."""

    def _comprobar(self, modulo, paso, objetivo="parar"):
        llamadas = []
        fallo = RuntimeError("kubectl timeout (30s)")
        with mock.patch.object(modulo.dem.FONDO, "copiar_registro"), \
             mock.patch.object(modulo.dem.FONDO, "parar",
                               side_effect=(fallo if objetivo == "restaurar" else None),
                               **({} if objetivo == "restaurar" else
                                  {"return_value": [123]})) as parar, \
             mock.patch.object(*paso, side_effect=(None if objetivo == "restaurar" else fallo),
                               **({"return_value": {"ok": True, "cambio": False}}
                                  if objetivo == "restaurar" else {})) as otro:
            with self.assertRaises(RuntimeError):
                modulo.revert()
            llamadas = (parar.called, otro.called)
        self.assertEqual(llamadas, (True, True))

    def test_s13_y_s14_paran_el_fondo_aunque_falle_borrar_el_job(self):
        for m in (s13, s14):
            self._comprobar(m, (m.batch, "borrar_job"))

    def test_s12_para_el_fondo_aunque_falle_matar(self):
        self._comprobar(s12, (s12, "matar"))

    def test_s10_restaura_aunque_falle_parar_el_fondo(self):
        self._comprobar(s10, (s10.desp, "restaurar"), objetivo="restaurar")

    def test_hueco_de_metricas_tolerado_solo_en_12_a_14(self):
        for m in (s12, s13, s14):
            self.assertEqual(m.HUECO_METRICAS_TOLERADO_S, {"fog": 180})
        for m in (s10, s11):
            self.assertFalse(hasattr(m, "HUECO_METRICAS_TOLERADO_S"))


class Nodo(unittest.TestCase):
    def setUp(self):
        nodo._credenciales.cache_clear()

    def tearDown(self):
        nodo._credenciales.cache_clear()

    def test_credenciales_de_p0_por_ast(self):
        with tempfile.TemporaryDirectory() as td:
            falso = Path(td) / "common.py"
            falso.write_text('import os\nNODE_SSH = {"fog": ("u@10.0.0.1", "clave")}\n'
                             'raise SystemExit("no se debe ejecutar")\n')
            with mock.patch.object(nodo, "COMMON_P0", falso), \
                 mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("P3_NODOS_SSH", None)
                self.assertEqual(nodo.host("fog"), "u@10.0.0.1")

    def test_la_clave_no_va_en_la_linea_de_ordenes(self):
        with tempfile.TemporaryDirectory() as td:
            alt = Path(td) / "nodos.json"
            alt.write_text(json.dumps({"fog": ["u@10.0.0.1", "secreta"]}))
            visto = {}

            def run(cmd, **kw):
                visto["cmd"], visto["env"] = cmd, kw.get("env", {})
                return subprocess.CompletedProcess(cmd, 0, "", "")
            with mock.patch.dict(os.environ, {"P3_NODOS_SSH": str(alt)}), \
                 mock.patch.object(nodo.subprocess, "run", side_effect=run):
                nodo.ssh("fog", "true")
        self.assertNotIn("secreta", " ".join(visto["cmd"]))
        self.assertEqual(visto["cmd"][:2], ["sshpass", "-e"])
        self.assertEqual(visto["env"]["SSHPASS"], "secreta")

    def test_timeout_no_lanza_ni_filtra_la_clave(self):
        with tempfile.TemporaryDirectory() as td:
            alt = Path(td) / "nodos.json"
            alt.write_text(json.dumps({"fog": ["u@10.0.0.1", "secreta"]}))
            with mock.patch.dict(os.environ, {"P3_NODOS_SSH": str(alt)}), \
                 mock.patch.object(nodo.subprocess, "run",
                                   side_effect=subprocess.TimeoutExpired("ssh", 1)):
                r = nodo.ssh("fog", "true", timeout=1)
        self.assertEqual(r.returncode, 124)
        self.assertNotIn("secreta", json.dumps(r.args))


if __name__ == "__main__":
    unittest.main()
