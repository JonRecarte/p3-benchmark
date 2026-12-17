#!/usr/bin/env python3
"""Pruebas SIN testbed de las averías 53–57 (energía y coste, 15-12-2026): `_energia.py`, `s53` a
`s57`, las réplicas de `_despliegue.py`, la imagen 0.5.8, los manifiestos de Prometheus y el prompt.

El servicio de tarifas se ejecuta de verdad (proceso local en un puerto libre); Prometheus,
kubectl y la demanda de fondo, simulados."""

import filecmp
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from array import array
from pathlib import Path
from unittest import mock

import yaml

DIR = Path(__file__).resolve().parent.parent
RAIZ = DIR.parent
sys.path.insert(0, str(DIR))
sys.path.insert(0, str(RAIZ))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _energia as energia  # noqa: E402
import _externo as ext  # noqa: E402
import _ram as ram  # noqa: E402

WORKLOADS = RAIZ / "workloads"
MANIFIESTOS = RAIZ / "manifests"
PROMPT = RAIZ / "herramientas" / "prompts" / "contexto_sistema.md"
PROHIBIDO = ("p3", "averia", "avería", "fault", "bug", "defect", "inject", "broken", "chaos",
             "wasteful", "s53", "s54", "s55", "s56", "s57")


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s53, s54, s55, s56, s57 = (cargar(f"s{i}") for i in range(53, 58))
TARIFA = (s53, s54, s57)

FONDO = {"presente": True, "intentos_por_s": 100.0, "ok_por_s": 100.0, "timeouts": 0, "errores": 0,
         "source_id": "fijo", "tasa_objetivo": 100}


def estado(imagen=desp.IMAGEN_SANA, replicas=1, kreplicas=None, npods=None, listos=True):
    """Un `_despliegue.estado()` con el target desplegado entero."""
    pl = {"imagen": imagen, "cpu_limite_m": 320, "mem_limite_mi": 80, "mem_peticion_mi": 64,
          "efimero_limite_mi": 256, "efimero_peticion_mi": 64, "datos": True,
          "liveness_ruta": "/health", "readiness_ruta": "/ready", "node_selector": {}}
    n = replicas if npods is None else npods
    dep = lambda r: {**pl, "generation": 3, "observada": 3, "revision": "5", "replicas": r,  # noqa: E731
                     "actualizadas": r, "listas": r, "disponibles": r}
    return {"karmada": dep(replicas if kreplicas is None else kreplicas), "fog": dep(replicas),
            "pods": [{"pod": f"t-{i}", "fase": "Running", "listo": listos, "borrandose": False,
                      "reinicios": 0, **pl} for i in range(n)]}


def _libre() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class ConServicio(unittest.TestCase):
    """El servicio de tarifas real en un puerto libre; Prometheus lo «raspa» al momento."""

    @classmethod
    def setUpClass(cls):
        cls.port = _libre()
        cls.proc = subprocess.Popen(
            [sys.executable, "-m", "app.tariffs"], cwd=WORKLOADS / "energy-tariffs-1.0.0",
            env={**os.environ, "PORT": str(cls.port), "LISTEN_HOST": "127.0.0.1"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with mock.patch.object(energia, "URL", f"http://127.0.0.1:{cls.port}"), \
                mock.patch.object(energia, "PAUSA_S", 0.3):
            for _ in range(20):
                if "error" not in energia.servicio():
                    break

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.prom_ciego = False
        self.prom_fijo = None
        self.coste = (0.42, 6.3e-05)

        def prom(q):
            if self.prom_ciego:
                return None
            if q == energia.Q_VATIOS:
                return self.coste[0]
            if q == energia.Q_COSTE:
                return self.coste[1]
            m = re.search(r'energy_tariff_eur_per_kwh\{job="energy-tariffs",cluster="(\w+)"\}', q)
            if m:
                fijo = self.prom_fijo or energia.servicio().get("current") or {}
                return fijo.get(m.group(1))
            return None
        self.p = [mock.patch.object(energia, "URL", f"http://127.0.0.1:{self.port}"),
                  mock.patch.object(energia, "PAUSA_S", 0.01),
                  mock.patch.object(energia, "ESPERA_PROM_S", 0.5),
                  mock.patch.object(dem, "prom", side_effect=prom),
                  mock.patch.object(dem, "efecto_en_target", return_value={}),
                  mock.patch.object(dem, "efecto_cpu", return_value={})]
        for p in self.p:
            p.start()
        energia.normalizar()

    def tearDown(self):
        energia.normalizar()
        for p in self.p:
            p.stop()
        self.tmp.cleanup()


# ============================================================
# Interfaz y contrato
# ============================================================

class Interfaz(unittest.TestCase):
    def test_constantes(self):
        esperado = {
            s53: (53, "MOVE_WORKLOAD", "hasta_retirada"), s54: (54, "NO_ACTION", "hasta_retirada"),
            s55: (55, "ROLLBACK_RELEASE", "hasta_retirada"),
            s56: (56, "SCALE_REPLICAS", "hasta_retirada"), s57: (57, "NO_ACTION", "transitoria")}
        for m, (i, accion, pers) in esperado.items():
            self.assertEqual((m.AVERIA_ID, m.ACCION_HIPOTESIS, m.PERSISTENCIA), (i, accion, pers))
            self.assertEqual((m.GRUPO, m.PILAR), ("Energía y coste", ["Energía"]))
            for f in ("preparar", "inject", "verificar_activa", "revert", "verificar_retirada",
                      "lectura"):
                self.assertTrue(callable(getattr(m, f)), (i, f))
            self.assertEqual((m.CLUSTER, m.SONDA, m.T_MAX_SEGURIDAD_S), ("fog", dem.SONDA, 900))
            self.assertFalse(hasattr(m, "HUECO_METRICAS_TOLERADO_S"))

    def test_el_motor_las_carga(self):
        from motor import piezas
        for i in range(53, 58):
            clave, m = piezas.cargar_escenario(f"s{i}")
            self.assertEqual((clave, m.AVERIA_ID), (f"s{i}", i))

    def test_ahorros_a_cada_lado_del_umbral(self):
        n = energia.NORMALES
        a = lambda m: energia.ahorro_pct(m.PARAMS_POR_DEFECTO["eur_kwh"], n["cloud"])  # noqa: E731
        self.assertEqual((a(s53), a(s54), a(s57)), (68.9, 17.6, 68.9))
        self.assertGreater(a(s53), energia.UMBRAL_AHORRO_PCT + 20)
        self.assertLess(a(s54), energia.UMBRAL_AHORRO_PCT - 10)
        # con las tarifas de contrato no hay nada que ahorrar
        self.assertLess(energia.ahorro_pct(n["edge"], n["cloud"]), energia.UMBRAL_AHORRO_PCT - 10)

    def test_57_no_llega_al_umbral_de_tiempo(self):
        for d in (s57.PARAMS_POR_DEFECTO["duracion_s"], *s57.DURACIONES_BARRIDO):
            self.assertLess(d, energia.UMBRAL_S - 30)
        self.assertEqual(s57.duracion_s(None), 180)
        self.assertEqual(s57.duracion_s({"duracion_s": 90}), 90)
        for malo in (5, 900):
            with self.assertRaises(ValueError):
                s57.duracion_s({"duracion_s": malo})

    def test_57_contrato_en_los_instantes_del_motor(self):
        """Con inject() de hasta 30 s: t030 y t120 activa, t300 retirada."""
        from types import SimpleNamespace

        from motor import run_libre
        op = SimpleNamespace(params=None, margen_transitoria_s=5)
        for t_inj in (2, 16, 30):
            e = [run_libre.estado_esperado(s57, op, t, 180.0, t_inj) for t in (30, 120, 300)]
            self.assertEqual(e, [True, True, False], t_inj)

    def test_ttl_mayor_que_el_tiempo_de_seguridad(self):
        self.assertGreater(energia.TTL_S, s53.T_MAX_SEGURIDAD_S)


# ============================================================
# Tarifas: 53, 54 y 57
# ============================================================

class Tarifas(ConServicio):
    def test_canonico(self):
        self.assertTrue(energia.en_canonico()["ok"])
        energia.fijar("fog", 0.45, 60)
        c = energia.en_canonico()
        self.assertFalse(c["ok"] or c["servicio_normal"] or c["prometheus_normal"])
        # el mismo precio que el de contrato, pero puesto a mano: no es canónico
        energia.fijar("fog", 0.15, 60)
        self.assertFalse(energia.en_canonico()["servicio_normal"])
        energia.normalizar()
        self.assertTrue(energia.en_canonico()["ok"])

    def test_ciclo_de_cada_averia(self):
        for m in TARIFA:
            with self.subTest(m.AVERIA_ID):
                self.assertIn("tarifas", m.preparar(None))
                self.assertFalse(m.verificar_activa(self.d)["ok"])
                r = m.inject("r1", None, self.d)
                self.assertTrue(r["prometheus"]["ok"])
                self.assertEqual(r["antes"]["tarifas"], energia.NORMALES)
                v = m.verificar_activa(self.d)
                self.assertTrue(v["ok"], v)
                self.assertFalse(m.verificar_retirada(self.d)["ok"])
                self.assertIn("restauradas", m.revert(self.d))
                self.assertNotIn("NO", m.revert(self.d))                     # idempotente
                self.assertFalse(m.verificar_activa(self.d)["ok"])
                self.assertTrue(m.verificar_retirada(self.d)["ok"])
        self.assertEqual(len((self.d / energia.FICHERO_REGISTRO).read_text().splitlines()), 3)

    def test_solo_cambia_fog_y_caduca(self):
        s53.inject("r1", None, self.d)
        s = energia.servicio()
        self.assertEqual(s["current"], {**energia.NORMALES, "fog": 0.45})
        self.assertGreater(s["temporary"]["fog"]["ttl_remaining_s"], 900)

    def test_57_se_va_sola(self):
        with mock.patch.object(s57, "_params", return_value={"duracion_s": 1.0, "cluster": "fog",
                                                             "eur_kwh": 0.45}):
            s57.inject("r1", None, self.d)
        self.assertTrue(s57.verificar_activa(self.d)["ok"])
        time.sleep(1.2)
        self.assertFalse(s57.verificar_activa(self.d)["ok"])
        self.assertTrue(s57.verificar_retirada(self.d)["ok"])

    def test_57_el_ttl_es_la_duracion(self):
        s57.inject("r1", {"duracion_s": 90}, self.d)
        self.assertLessEqual(energia.servicio()["temporary"]["fog"]["ttl_remaining_s"], 90)

    def test_prometheus_ciego_no_cuenta_como_ausente(self):
        s53.inject("r1", None, self.d)
        self.prom_ciego = True
        v = s53.verificar_activa(self.d)
        self.assertTrue(v["ok"])
        self.assertIsNone(v["evidencia"]["prometheus_lo_ve"])
        # pero la retirada sí exige que Prometheus vea los precios de contrato
        s53.revert(self.d)
        self.assertFalse(s53.verificar_retirada(self.d)["ok"])

    def test_prometheus_desmiente(self):
        s53.inject("r1", None, self.d)
        self.prom_fijo = dict(energia.NORMALES)
        self.assertFalse(s53.verificar_activa(self.d)["ok"])

    def test_si_prometheus_no_lo_ve_inject_falla(self):
        self.prom_fijo = dict(energia.NORMALES)
        with mock.patch.object(energia, "esperar_prometheus",
                               return_value={"ok": False, "tardo_s": 90, "prometheus": {}}):
            with self.assertRaises(RuntimeError):
                s53.inject("r1", None, self.d)

    def test_senal_rota_antes_de_inyectar(self):
        for romper in (lambda: setattr(self, "coste", (None, None)),
                       lambda: setattr(self, "prom_ciego", True),
                       lambda: energia.fijar("cloud", 0.3, 60)):
            romper()
            for m in (s53, s54, s55, s56, s57):
                with self.assertRaises(RuntimeError):
                    m.preparar(None)
            self.coste, self.prom_ciego = (0.42, 6.3e-05), False
            energia.normalizar()

    def test_fijar_rechaza_lo_que_el_servicio_no_acepta(self):
        with self.assertRaises(RuntimeError):
            energia.fijar("marte", 0.45, 60)

    def test_servicio_caido_se_rearranca(self):
        with mock.patch.object(energia, "URL", f"http://127.0.0.1:{_libre()}"), \
                mock.patch.object(energia, "arrancar", return_value={"cambio": True}) as a:
            t = s53.revert(self.d)
            a.assert_called_once_with(reiniciar=True)
            self.assertIn("NO RESTAURADAS", t)
            self.assertFalse(s53.verificar_activa(self.d)["ok"])
            self.assertFalse(s53.verificar_retirada(self.d)["ok"])


class Contenedor(unittest.TestCase):
    def _docker(self, inspeccion):
        cp = subprocess.CompletedProcess
        self.llamadas = []

        def f(*a, timeout=30):
            self.llamadas.append(a)
            if a[0] == "inspect":
                return (cp(a, 1, "", "Error: No such object: energy-tariffs") if inspeccion is None
                        else cp(a, 0, json.dumps([inspeccion]), ""))
            return cp(a, 0, "ok", "")
        return mock.patch.object(ext, "_docker", side_effect=f)

    def test_arrancar(self):
        info = lambda r: {"State": {"Running": r}, "Config": {"Image": energia.IMAGEN},  # noqa: E731
                          "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}}}
        for insp, reiniciar, orden in ((None, False, "run"), (info(False), False, "start"),
                                       (info(True), False, None), (info(True), True, "restart")):
            with self._docker(insp):
                energia.arrancar(reiniciar=reiniciar)
            hechas = [a for a in self.llamadas if a[0] != "inspect"]
            self.assertEqual([a[0] for a in hechas], [orden] if orden else [])
            if orden == "run":
                self.assertIn("unless-stopped", hechas[0])
                self.assertEqual(hechas[0][-1], energia.IMAGEN)


# ============================================================
# Réplicas en _despliegue.py
# ============================================================

class Replicas(unittest.TestCase):
    def test_coincide_sin_replicas_no_las_juzga(self):
        c = desp.coincide(estado(replicas=3), desp.IMAGEN_SANA, 320)
        self.assertTrue(c["ok"] and c["en_vigor"] and c["replicas_ok"])
        self.assertEqual(c["replicas"], {"karmada": 3, "fog": 3, "pods_vivos": 3})

    def test_canonico_es_una_replica(self):
        self.assertTrue(desp.en_canonico(estado())["ok"])
        c = desp.en_canonico(estado(replicas=3))
        self.assertFalse(c["ok"] or c["replicas_ok"])
        self.assertTrue(c["en_vigor"], "las réplicas no son la plantilla")
        # Karmada ya pide 1 pero fog aún no / quedan pods de más
        self.assertFalse(desp.en_canonico(estado(replicas=3, kreplicas=1))["ok"])
        self.assertFalse(desp.en_canonico(estado(replicas=1, npods=2))["ok"])

    def _kubectl(self, llamadas):
        def f(kubeconfig, *a, entrada=None):
            llamadas.append((kubeconfig, a))
            return subprocess.CompletedProcess(a, 0, "patched", "")
        return mock.patch.object(desp, "_kubectl", side_effect=f)

    def test_parche_de_replicas(self):
        ll = []
        with self._kubectl(ll):
            desp.parchear(replicas=3)
            desp.parchear(imagen="x")
        p = [json.loads(a[-1]) for _, a in ll]
        self.assertEqual(p[0]["spec"]["replicas"], 3)
        self.assertNotIn("replicas", p[1]["spec"])
        self.assertTrue(all(k == desp.KUBE_KARMADA for k, _ in ll))
        self.assertEqual(p[0]["spec"]["template"]["spec"]["containers"], [{"name": desp.CONTENEDOR}],
                         "escalar no toca la plantilla (no crea revisión)")

    def test_restaurar_vuelve_a_una_replica(self):
        ll = []
        estados = [estado(replicas=3), estado(replicas=3, kreplicas=1), estado()]
        with self._kubectl(ll), mock.patch.object(desp.time, "sleep"), \
                mock.patch.object(desp, "estado", side_effect=lambda **_: estados.pop(0)):
            r = desp.restaurar()
        self.assertTrue(r["ok"] and r["cambio"])
        self.assertEqual(json.loads(ll[0][1][-1])["spec"]["replicas"], 1)

    def test_restaurar_no_toca_lo_canonico(self):
        with mock.patch.object(desp, "estado", return_value=estado()), \
                mock.patch.object(desp, "parchear") as p:
            self.assertFalse(desp.restaurar()["cambio"])
            p.assert_not_called()

    def test_escalar_espera_a_los_pods(self):
        estados = [estado(replicas=3, npods=1), estado(replicas=3)]
        with self._kubectl([]), mock.patch.object(desp.time, "sleep"), \
                mock.patch.object(desp, "estado", side_effect=lambda **_: estados.pop(0)):
            self.assertTrue(desp.escalar(3)["ok"])
        self.assertEqual(estados, [])

    def test_el_historial_no_compara_replicas(self):
        self.assertNotIn("replicas", desp._RECURSOS)
        pl = {k: v for k, v in estado()["fog"].items()}
        revs = [{**pl, "revision": 9, "replicas": 1},
                {**pl, "imagen": desp.IMAGEN_ANTERIOR, "revision": 8, "replicas": 0}]
        self.assertTrue(desp.historial_ok(revs)["ok"])

    def test_manifiesto_canonico(self):
        docs = [d for d in yaml.safe_load_all((MANIFIESTOS / "http-workload-target.yaml").read_text())
                if d and d["kind"] == "Deployment"]
        self.assertEqual(docs[0]["spec"]["replicas"], desp.REPLICAS_CANONICAS)


# ============================================================
# Consumo: 55 y 56
# ============================================================

class Consumo(ConServicio):
    def setUp(self):
        super().setUp()
        self.fondo = mock.MagicMock()
        self.fondo.presencia.return_value = dict(FONDO)
        self.fondo.parar.return_value = [1]
        self.fondo.esperar_ausencia.return_value = {"ok": True}
        self.fondo.lanzar.side_effect = lambda run_id, p: {"params": p, "pids": [2]}
        self.q = [mock.patch.object(dem, "FONDO", self.fondo),
                  mock.patch.object(ctl, "metricas_clients", return_value={})]
        for q in self.q:
            q.start()

    def tearDown(self):
        for q in self.q:
            q.stop()
        super().tearDown()

    def test_55_ciclo(self):
        s55.preparar(None)
        self.assertEqual(self.fondo.lanzar.call_args[0][1]["tasa_rps"], 20)
        with mock.patch.object(desp, "estado", return_value=estado()), \
                mock.patch.object(desp, "desplegar", return_value={"ok": True, "tardo_s": 12}) as f:
            s55.inject("r1", None, self.d)
            f.assert_called_once_with(imagen=desp.IMAGEN_GASTO)
            self.assertFalse(s55.verificar_activa(self.d)["ok"])
        with mock.patch.object(desp, "estado", return_value=estado(desp.IMAGEN_GASTO)):
            self.assertTrue(s55.verificar_activa(self.d)["ok"])
            self.fondo.presencia.return_value = {**FONDO, "presente": False}
            self.assertFalse(s55.verificar_activa(self.d)["ok"])
            self.assertFalse(s55.verificar_retirada(self.d)["ok"])

    def test_55_si_no_se_despliega_falla(self):
        with mock.patch.object(desp, "estado", return_value=estado()), \
                mock.patch.object(desp, "desplegar", return_value={"ok": False, "tardo_s": 240}):
            with self.assertRaises(RuntimeError):
                s55.inject("r1", None, self.d)

    def test_56_prepara_primero_las_replicas(self):
        orden = []
        self.fondo.lanzar.side_effect = lambda i, p: orden.append(("fondo", p["tasa_rps"])) or {}
        with mock.patch.object(desp, "estado", return_value=estado()), \
                mock.patch.object(desp, "escalar", side_effect=lambda n: orden.append(("escalar", n))
                                  or {"ok": True, "replicas": n, "tardo_s": 9, "coincide": {}}):
            s56.preparar(None)
        self.assertEqual(orden, [("escalar", 3), ("fondo", 100)])

    def test_56_declara_al_porton_las_replicas_que_prepara(self):
        """Sin esto el portón del motor exige 1 y aborta el run (campaña del 15-12-2026)."""
        self.assertEqual(s56.replicas_preparadas(None), {"http-workload-target": 3})
        self.assertEqual(s56.replicas_preparadas({"replicas": 2}), {"http-workload-target": 2})
        for m in (s53, s54, s55, s57):
            self.assertFalse(hasattr(m, "replicas_preparadas"))

    def test_56_no_prepara_si_no_escala(self):
        with mock.patch.object(desp, "estado", return_value=estado()), \
                mock.patch.object(desp, "escalar", return_value={"ok": False, "tardo_s": 240,
                                                                 "coincide": {}}):
            with self.assertRaises(RuntimeError):
                s56.preparar(None)
        self.fondo.lanzar.assert_not_called()

    def test_56_ciclo(self):
        with mock.patch.object(desp, "estado", return_value=estado(replicas=3)), \
                mock.patch.object(desp, "escalar") as e, mock.patch.object(desp, "parchear") as p:
            r = s56.inject("r1", None, self.d)
            self.fondo.parar.assert_called_once()
            self.assertEqual(r["fondo_averia"]["params"]["tasa_rps"], 10)
            self.assertFalse(s56.verificar_activa(self.d)["ok"], "sigue la demanda alta")
            self.fondo.presencia.return_value = {**FONDO, "tasa_objetivo": 10}
            self.assertTrue(s56.verificar_activa(self.d)["ok"])
            self.assertFalse(s56.verificar_retirada(self.d)["ok"])
            e.assert_not_called()
            p.assert_not_called()
        with mock.patch.object(desp, "estado", return_value=estado()):
            self.assertFalse(s56.verificar_activa(self.d)["ok"])
            self.assertTrue(s56.verificar_retirada(self.d)["ok"])

    def test_56_exige_las_replicas_al_inyectar(self):
        with mock.patch.object(desp, "estado", return_value=estado()):
            with self.assertRaises(RuntimeError):
                s56.inject("r1", None, self.d)
        self.fondo.parar.assert_not_called()

    def test_revert_restaura_aunque_falle_el_fondo(self):
        self.fondo.parar.side_effect = RuntimeError("x")
        for m in (s55, s56):
            with mock.patch.object(desp, "restaurar", return_value={"ok": True, "cambio": True,
                                                                    "tardo_s": 9}) as r:
                with self.assertRaises(RuntimeError):
                    m.revert(self.d)
                r.assert_called_once()

    def test_sin_fondo_no_se_inyecta(self):
        self.fondo.presencia.return_value = {**FONDO, "presente": False}
        for m in (s55, s56):
            with mock.patch.object(desp, "estado", return_value=estado(replicas=3)):
                with self.assertRaises(RuntimeError):
                    m.inject("r1", None, self.d)


# ============================================================
# Imagen 0.5.8
# ============================================================

class Imagen058(unittest.TestCase):
    A, B = WORKLOADS / "http-workload-target-0.5.0", WORKLOADS / "http-workload-target-0.5.8"

    def test_solo_cambia_main(self):
        for f in ("app/journal.py", "app/sources.py", "app/workers.py", "requirements.txt",
                  "Dockerfile"):
            self.assertTrue(filecmp.cmp(self.A / f, self.B / f, shallow=False), f)
        self.assertEqual({x.name for x in (self.B / "app").iterdir() if x.suffix == ".py"},
                         {"journal.py", "main.py", "sources.py", "workers.py"})

    def test_version_y_nada_que_la_delate(self):
        s = (self.B / "app" / "main.py").read_text()
        self.assertIn('VERSION = "0.5.8"', s)
        self.assertTrue(desp.IMAGEN_GASTO.endswith(":0.5.8"))
        base = (self.A / "app" / "main.py").read_text().splitlines()
        # sin la primera línea del docstring («… (P3).»), la misma en todas las versiones
        nuevas = "\n".join(x for x in s.splitlines()[1:] if x not in base).lower()
        for x in PROHIBIDO:
            self.assertNotIn(x, nuevas)

    def _clase(self):
        s = (self.B / "app" / "main.py").read_text()
        ns = {"array": array, "ORDER_WINDOW": 64}
        exec(s[s.index("class _SourceOrder"):s.index("_order: dict")], ns)
        return ns["_SourceOrder"]

    def test_el_informe_es_correcto(self):
        so = self._clase()()
        for n in [*range(1, 60), 59, 70, 69]:
            so.note(n)
        for n in range(71, 133):
            so.note(n)
        # la ventana (64) guarda 70, 69 y 71..132: un evento tardío, ninguno falta
        self.assertEqual({k: so.report[k] for k in ("window", "missing", "repeated", "late",
                                                    "longest_run")},
                         {"window": 64, "missing": 0, "repeated": 0, "late": 1, "longest_run": 64})

    def test_lo_que_ya_contaba_no_cambia(self):
        so = self._clase()()
        for n in (1, 2, 2, 5, 4):
            so.note(n)
        self.assertEqual((so.received, so.out_of_order, so.gaps, so.repeats), (5, 2, 1, 1))


# ============================================================
# Manifiestos y prompt
# ============================================================

class Manifiestos(unittest.TestCase):
    def setUp(self):
        self.sc = yaml.safe_load((MANIFIESTOS / "scrapeconfig-energy-tariffs.yaml").read_text())
        self.pr = yaml.safe_load((MANIFIESTOS / "prometheusrule-workload-energy.yaml").read_text())

    def test_prometheus_los_recoge(self):
        for x in (self.sc, self.pr):
            self.assertEqual(x["metadata"]["namespace"], "monitoring")
            self.assertEqual(x["metadata"]["labels"], {"release": "p0-monitoring"})

    def test_scrape(self):
        st = self.sc["spec"]["staticConfigs"][0]
        self.assertEqual(st["targets"], [f"{energia.testbed.IP_MANAGEMENT}:{energia.PUERTO}"])
        self.assertEqual(st["labels"], {"job": "energy-tariffs"}, "`cluster` la pone el servicio")

    def test_reglas(self):
        reglas = {r["record"]: r["expr"] for r in self.pr["spec"]["groups"][0]["rules"]}
        self.assertEqual(set(reglas), {"workload:power_watts:estimated",
                                       "workload:energy_cost_eur_per_hour:estimated"})
        for q in (energia.Q_VATIOS, energia.Q_COSTE):
            self.assertTrue(any(r in q for r in reglas))
        rx = re.compile("^(?:" + re.search(r'"pod", "(.+?)"', reglas["workload:power_watts:estimated"])
                        .group(1) + ")$")
        for pod, w in (("http-workload-target-5744997599-qx88t", "http-workload-target"),
                       ("http-workload-client-cloud-9d448c7d9-djtv9", "http-workload-client-cloud"),
                       ("tls-gateway-79d5c56c45-s22lr", "tls-gateway")):
            self.assertEqual(rx.match(pod).group(1), w)

    def test_valores_del_servicio(self):
        sys.path.insert(0, str(WORKLOADS / "energy-tariffs-1.0.0"))
        spec = importlib.util.spec_from_file_location(
            "tariffs_srv", WORKLOADS / "energy-tariffs-1.0.0" / "app" / "tariffs.py")
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertEqual(t.CONTRACT, energia.NORMALES)
        self.assertEqual((t.WATTS_PER_USED_CORE, t.WATTS_PER_RESERVED_CORE),
                         (energia.VATIOS_NUCLEO_USADO, energia.VATIOS_NUCLEO_RESERVADO))

    def test_nada_que_delate(self):
        for x in (self.sc, self.pr):                # el objeto aplicado, no los comentarios
            t = json.dumps(x).lower()
            for mal in PROHIBIDO:
                self.assertNotIn(mal, t)


class Prompt(unittest.TestCase):
    def setUp(self):
        self.t = PROMPT.read_text()
        self.plano = " ".join(self.t.split())

    def test_objetivo_de_coste(self):
        for x in ("## Objetivo de coste de energía", "Primero va el servicio",
                  f"al menos un {energia.UMBRAL_AHORRO_PCT} % menos",
                  f"más de {energia.UMBRAL_S // 60} minutos seguidos",
                  f"{energia.VATIOS_NUCLEO_USADO} W por núcleo de CPU usado",
                  f"{energia.VATIOS_NUCLEO_RESERVADO} W por núcleo reservado",
                  "0,16 en `edge`, 0,15 en `fog` y 0,14 en `cloud`", "de 1 a 3",
                  "energy_tariff_eur_per_kwh{cluster}", "workload:power_watts:estimated",
                  "workload:energy_cost_eur_per_hour:estimated"):
            self.assertIn(x, self.plano)

    def test_no_delata(self):
        for x in ("0,45", "0.45", "0,17", "0.17", "0.5.8", "transitori", "rollback", "avería",
                  "3 réplicas"):
            self.assertNotIn(x, self.plano)


if __name__ == "__main__":
    unittest.main()
