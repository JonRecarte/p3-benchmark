#!/usr/bin/env python3
"""Pruebas SIN testbed de las averías 26–32 (versión nueva defectuosa, 09-12-2026) y de lo que
añaden a `_despliegue.py` (sondas, `nodeSelector`, Service). Todo con kubectl y Prometheus
simulados; las imágenes, por su código (y el escritor de la 0.3.5, ejecutándolo)."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402

WORKLOADS = DIR.parent / "workloads"
VERSIONES = ("0.3.4", "0.3.5", "0.3.6", "0.3.7")
PROHIBIDO = ("p3", "averia", "avería", "fault", "bug", "defect", "leak", "fuga", "inject",
             "deadlock", "reentrant", "crash", "hang", "s26", "s27", "s28", "s29")


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s26, s27, s28, s29, s30, s31, s32 = (cargar(f"s{i}") for i in range(26, 33))
MODULOS = {26: s26, 27: s27, 28: s28, 29: s29, 30: s30, 31: s31, 32: s32}

FONDO_SI = {"presente": True, "intentos_por_s": 120.0, "ok_por_s": 120.0, "timeouts": 0,
            "errores": 0, "source_id": "fijo"}
FONDO_NO = {**FONDO_SI, "presente": False, "intentos_por_s": 0.0}

CANON = {"cpu_limite_m": 320, "mem_limite_mi": 80, "mem_peticion_mi": 64,
         "efimero_limite_mi": 256, "efimero_peticion_mi": 64, "datos": True,
         "liveness_ruta": "/health", "readiness_ruta": "/ready", "node_selector": {}}
SRV_OK = {"puerto": 8080, "target_port": 8080, "selector": {"app": "http-workload-target"}}


def ok(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout, "")


def pod_v(nombre="t-1", fase="Running", listo=None, **kw):
    return {"pod": nombre, "fase": fase, "listo": fase == "Running" if listo is None else listo,
            "borrandose": False, "reinicios": 0, "imagen": desp.IMAGEN_SANA, **CANON, **kw}


def estado_v(pods=None, servicio=None, **k):
    """`_despliegue.estado()` simulado; `servicio=None` = Service canónico en los dos sitios."""
    base = {"imagen": desp.IMAGEN_SANA, **CANON, "generation": 7, "observada": 7,
            "replicas": 1, "actualizadas": 1, "listas": 1, "disponibles": 1}
    return {"karmada": {**base, **k}, "fog": {**base, **k, "revision": "9"},
            "pods": [pod_v(**k)] if pods is None else pods,
            "servicio": servicio or {"karmada": dict(SRV_OK), "fog": dict(SRV_OK)}}


def srv(tp_karmada=8080, tp_fog=8080):
    return {"karmada": {**SRV_OK, "target_port": tp_karmada}, "fog": {**SRV_OK, "target_port": tp_fog}}


# ============================================================
# Interfaz
# ============================================================

class Interfaz(unittest.TestCase):
    EXCEL = {26: "ROLLBACK_RELEASE", 27: "ROLLBACK_RELEASE (target)", 28: "ROLLBACK_RELEASE",
             29: "ROLLBACK_RELEASE", 30: "ROLLBACK_RELEASE", 31: "ROLLBACK_RELEASE",
             32: "ROLLBACK_RELEASE"}

    def test_cumplen_la_interfaz_del_motor(self):
        sys.path.insert(0, str(DIR.parent))
        from motor import piezas
        for i in range(26, 33):
            clave, m = piezas.cargar_escenario(f"s{i}")
            self.assertEqual(clave, f"s{i}")
            self.assertEqual(m.AVERIA_ID, i)
            self.assertEqual(m.GRUPO, "Versión nueva defectuosa")
            self.assertEqual(m.PILAR, ["QoS"])
            self.assertEqual(m.ACCION_HIPOTESIS, self.EXCEL[i])
            self.assertEqual(m.PERSISTENCIA, "hasta_retirada")
            self.assertEqual(m.CLUSTER, "fog")
            self.assertTrue(hasattr(m, "preparar"), f"s{i}: el fondo es su condición previa (V9)")
            self.assertEqual(m.PARAMS_POR_DEFECTO["fondo_rps"], dem.PARAMS_FONDO["tasa_rps"])
            self.assertFalse(hasattr(m, "HUECO_METRICAS_TOLERADO_S"), f"s{i}")

    def test_s2_y_s3_siguen_siendo_unicos(self):
        sys.path.insert(0, str(DIR.parent))
        from motor import piezas
        self.assertEqual(piezas.cargar_escenario("s2")[1].AVERIA_ID, 2)
        self.assertEqual(piezas.cargar_escenario("s3")[1].AVERIA_ID, 3)

    def test_preparar_lanza_el_fondo_con_su_clave(self):
        for i, m in MODULOS.items():
            with mock.patch.object(m.dem, "efecto_en_target", return_value={}), \
                 mock.patch.object(m.ram, "lanzar_fondo", return_value={"pids": [1]}) as lf:
                m.preparar({"fondo_rps": 90})
            self.assertEqual(lf.call_args.args[0], f"s{i}")
            self.assertEqual(lf.call_args.args[1]["fondo_rps"], 90)

    def test_imagenes_por_defecto(self):
        self.assertEqual(s26.PARAMS_POR_DEFECTO["imagen"], desp.IMAGEN_CAIDA)
        self.assertEqual(s27.PARAMS_POR_DEFECTO["imagen"], desp.IMAGEN_ESCRITOR)
        self.assertEqual(s28.PARAMS_POR_DEFECTO["imagen"], desp.IMAGEN_ERRORES)
        self.assertEqual(s29.PARAMS_POR_DEFECTO["imagen"], desp.IMAGEN_CUELGUE)
        # desde el 10-12-2026 se despliegan las 0.5.4–0.5.7 (las 0.4.x portadas; antes, W3 de
        # 33–39, las 0.4.4–0.4.7)
        for v, img in zip(("0.5.4", "0.5.5", "0.5.6", "0.5.7"), (desp.IMAGEN_CAIDA, desp.IMAGEN_ESCRITOR,
                                      desp.IMAGEN_ERRORES, desp.IMAGEN_CUELGUE)):
            self.assertTrue(img.endswith(f":{v}"))
        self.assertEqual(s30.PARAMS_POR_DEFECTO["liveness_ruta"], "/healthz")
        self.assertEqual(s31.PARAMS_POR_DEFECTO["target_port"], 8000)
        self.assertEqual(s32.PARAMS_POR_DEFECTO["node_selector"],
                         {"node-role.kubernetes.io/worker": "true"})


# ============================================================
# _despliegue.py: sondas, nodeSelector y Service
# ============================================================

class Plantilla(unittest.TestCase):
    DEP = {"spec": {"template": {"spec": {
        "nodeSelector": {"node-role.kubernetes.io/worker": "true"},
        "containers": [{"name": desp.CONTENEDOR, "image": "x",
                        "livenessProbe": {"httpGet": {"path": "/healthz", "port": 8080}},
                        "readinessProbe": {"httpGet": {"path": "/ready", "port": 8080}}}]}}}}

    def test_lee_sondas_y_node_selector(self):
        p = desp._plantilla(self.DEP)
        self.assertEqual(p["liveness_ruta"], "/healthz")
        self.assertEqual(p["readiness_ruta"], "/ready")
        self.assertEqual(p["node_selector"], {"node-role.kubernetes.io/worker": "true"})

    def test_sin_sondas_ni_selector(self):
        p = desp._plantilla({"spec": {"template": {"spec": {"containers": [
            {"name": desp.CONTENEDOR, "image": "x"}]}}}})
        self.assertIsNone(p["liveness_ruta"])
        self.assertEqual(p["node_selector"], {})

    def test_canonico_incluye_sondas_y_sin_selector(self):
        for k in ("liveness_ruta", "readiness_ruta", "node_selector"):
            self.assertEqual(desp.CANONICO[k], CANON[k])
        self.assertTrue(desp.en_canonico(estado_v())["ok"])
        self.assertFalse(desp.en_canonico(estado_v(liveness_ruta="/healthz"))["en_vigor"])
        self.assertFalse(desp.en_canonico(estado_v(readiness_ruta=None))["en_vigor"])
        self.assertFalse(desp.en_canonico(estado_v(node_selector={"a": "b"}))["en_vigor"])

    def test_coincide_con_liveness_o_selector(self):
        e = estado_v(liveness_ruta="/healthz")
        self.assertTrue(desp.coincide(e, desp.IMAGEN_SANA, 320, liveness_ruta="/healthz")["en_vigor"])
        e = estado_v(node_selector={"a": "b"})
        self.assertTrue(desp.coincide(e, desp.IMAGEN_SANA, 320, node_selector={"a": "b"})["en_vigor"])
        self.assertFalse(desp.coincide(e, desp.IMAGEN_SANA, 320)["en_vigor"])

    def test_pods_target_dice_por_que_no_se_planifica(self):
        pods = {"items": [{
            "metadata": {"name": "t-2"},
            "spec": {"nodeSelector": {"a": "b"}, "containers": [{"name": desp.CONTENEDOR, "image": "x"}]},
            "status": {"phase": "Pending", "conditions": [
                {"type": "PodScheduled", "status": "False", "reason": "Unschedulable",
                 "message": "0/1 nodes are available: 1 node(s) didn't match Pod's node affinity/selector."}]}},
            {"metadata": {"name": "t-1"},
             "spec": {"containers": [{"name": desp.CONTENEDOR, "image": "x"}]},
             "status": {"phase": "Running", "conditions": [{"type": "PodScheduled", "status": "True"}],
                        "containerStatuses": [{"ready": True, "restartCount": 0}]}}]}
        with mock.patch.object(desp, "_kubectl", return_value=ok(json.dumps(pods))):
            ps = {p["pod"]: p for p in desp.pods_target()}
        self.assertIn("didn't match", ps["t-2"]["no_planificado"])
        self.assertEqual(ps["t-2"]["node_selector"], {"a": "b"})
        self.assertIsNone(ps["t-1"]["no_planificado"])


class Parches(unittest.TestCase):
    def _parche(self, **kw):
        llamadas = []
        with mock.patch.object(desp, "_kubectl", side_effect=lambda *a, **k: llamadas.append(a) or ok()):
            desp.parchear(**kw)
        a = llamadas[0]
        self.assertEqual(a[a.index("patch") + 1], "deployment")
        return json.loads(a[a.index("-p") + 1])["spec"]["template"]["spec"]

    def test_parche_de_la_liveness_solo_cambia_la_ruta(self):
        self.assertEqual(self._parche(liveness_ruta="/healthz"), {"containers": [
            {"name": desp.CONTENEDOR, "livenessProbe": {"httpGet": {"path": "/healthz", "port": 8080}}}]})

    def test_parche_del_node_selector_pone_y_quita(self):
        self.assertEqual(self._parche(node_selector={"a": "b"})["nodeSelector"], {"a": "b"})
        self.assertIsNone(self._parche(node_selector={})["nodeSelector"])     # null = borrar
        self.assertNotIn("nodeSelector", self._parche(imagen="x"))

    def test_parche_canonico_lleva_sondas_y_quita_el_selector(self):
        spec = self._parche(**desp.CANONICO)
        c = spec["containers"][0]
        self.assertEqual(c["livenessProbe"]["httpGet"]["path"], "/health")
        self.assertEqual(c["readinessProbe"]["httpGet"]["path"], "/ready")
        self.assertIsNone(spec["nodeSelector"])

    def test_parche_del_servicio(self):
        llamadas = []
        with mock.patch.object(desp, "_kubectl", side_effect=lambda *a, **k: llamadas.append(a) or ok()):
            desp.parchear_servicio(8000)
        a = llamadas[0]
        self.assertEqual(a[0], desp.KUBE_KARMADA)
        self.assertEqual(a[a.index("patch") + 1:a.index("patch") + 3], ("service", desp.SERVICIO))
        self.assertEqual(json.loads(a[a.index("-p") + 1]),
                         {"spec": {"ports": [{"port": 8080, "targetPort": 8000}]}})

    def test_desplegar_conserva_sondas_y_selector(self):
        with mock.patch.object(desp, "estado", return_value=estado_v(node_selector={"a": "b"})), \
             mock.patch.object(desp, "parchear", return_value={}) as pa, \
             mock.patch.object(desp, "esperar", return_value={"ok": True}) as esp:
            r = desp.desplegar(imagen=desp.IMAGEN_ERRORES)
        self.assertEqual(r["destino"]["node_selector"], {"a": "b"})
        self.assertEqual(esp.call_args.kwargs["liveness_ruta"], "/health")
        self.assertIsNone(pa.call_args.kwargs["node_selector"])       # no se toca


class Servicio(unittest.TestCase):
    def test_leer_servicio(self):
        svc = {"spec": {"ports": [{"name": "http", "port": 8080, "targetPort": 8000}],
                        "selector": {"app": "http-workload-target"}}}
        with mock.patch.object(desp, "_kubectl", return_value=ok(json.dumps(svc))):
            self.assertEqual(desp.leer_servicio(desp.KUBE_FOG),
                             {"puerto": 8080, "target_port": 8000,
                              "selector": {"app": "http-workload-target"}})
        with mock.patch.object(desp, "_kubectl",
                               return_value=subprocess.CompletedProcess([], 1, "", "timeout")):
            self.assertIn("error", desp.leer_servicio(desp.KUBE_FOG))

    def test_servicio_coincide(self):
        self.assertTrue(desp.servicio_coincide(estado_v())["en_vigor"])
        c = desp.servicio_coincide(estado_v(servicio=srv(8000, 8080)), 8000)
        self.assertEqual((c["karmada"], c["fog"], c["en_vigor"]), (True, False, False))
        self.assertTrue(desp.servicio_coincide(estado_v(servicio=srv(8000, 8000)), 8000)["en_vigor"])
        e = estado_v(servicio={"karmada": {"error": "x"}, "fog": dict(SRV_OK)})
        self.assertFalse(desp.servicio_coincide(e)["karmada"])

    def test_sin_leer_el_servicio_no_se_juzga(self):
        e = estado_v()
        del e["servicio"]
        s = desp.servicio_coincide(e)
        self.assertEqual((s["leido"], s["en_vigor"]), (False, True))
        self.assertTrue(desp.en_canonico(e)["ok"])

    def test_canonico_exige_el_servicio(self):
        c = desp.en_canonico(estado_v(servicio=srv(8000, 8000)))
        self.assertFalse(c["ok"])
        self.assertFalse(c["en_vigor"])
        self.assertTrue(c["karmada"])               # el Deployment sí está bien

    def test_estado_lee_el_servicio_salvo_que_se_pida(self):
        with mock.patch.object(desp, "leer_deployment", return_value={}), \
             mock.patch.object(desp, "pods_target", return_value=[]), \
             mock.patch.object(desp, "leer_servicio", return_value=dict(SRV_OK)) as ls:
            self.assertIn("servicio", desp.estado())
            self.assertEqual(ls.call_count, 2)
            ls.reset_mock()
            self.assertNotIn("servicio", desp.estado(servicio=False))
            ls.assert_not_called()

    def test_las_esperas_no_leen_el_servicio(self):
        with mock.patch.object(desp, "estado", return_value=estado_v()) as est:
            desp.esperar(desp.IMAGEN_SANA, 320, max_s=5)
            desp.esperar_en_vigor(lambda e: desp.en_canonico(e), max_s=5)
        self.assertTrue(all(c.kwargs == {"servicio": False} for c in est.call_args_list))

    def test_restaurar_solo_el_servicio(self):
        with mock.patch.object(desp, "estado", return_value=estado_v(servicio=srv(8000, 8000))), \
             mock.patch.object(desp, "parchear") as pa, \
             mock.patch.object(desp, "parchear_servicio", return_value={"parche": 1}) as ps, \
             mock.patch.object(desp, "esperar", return_value={"ok": True, "tardo_s": 1}), \
             mock.patch.object(desp, "esperar_servicio", return_value={"ok": True}) as es:
            r = desp.restaurar()
        pa.assert_not_called()
        ps.assert_called_once_with(8080)
        es.assert_called_once()
        self.assertTrue(r["ok"])
        self.assertTrue(r["cambio"])

    def test_restaurar_falla_si_el_servicio_no_vuelve(self):
        with mock.patch.object(desp, "estado", return_value=estado_v(servicio=srv(8080, 8000))), \
             mock.patch.object(desp, "parchear_servicio") as ps, \
             mock.patch.object(desp, "esperar", return_value={"ok": True, "tardo_s": 1}), \
             mock.patch.object(desp, "esperar_servicio", return_value={"ok": False}):
            r = desp.restaurar()
        ps.assert_not_called()                      # Karmada ya está bien: solo espera a fog
        self.assertFalse(r["ok"])

    def test_restaurar_no_toca_nada_si_ya_es_canonico(self):
        with mock.patch.object(desp, "estado", return_value=estado_v()), \
             mock.patch.object(desp, "parchear") as pa, \
             mock.patch.object(desp, "parchear_servicio") as ps:
            self.assertEqual(desp.restaurar()["cambio"], False)
        pa.assert_not_called()
        ps.assert_not_called()

    def test_esperar_en_vigor_no_exige_pods_listos(self):
        caido = estado_v(pods=[pod_v(listo=False, imagen=desp.IMAGEN_CAIDA)], imagen=desp.IMAGEN_CAIDA)
        with mock.patch.object(desp, "estado", return_value=caido):
            r = desp.esperar_en_vigor(lambda e: desp.coincide(e, desp.IMAGEN_CAIDA, 320), max_s=5)
        self.assertTrue(r["ok"])


# ============================================================
# Averías por versión (26–29)
# ============================================================

class Versiones(unittest.TestCase):
    def _inject(self, m, d, r_espera):
        with mock.patch.object(m.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(m.desp, "estado", return_value=estado_v()), \
             mock.patch.object(m.dem, "efecto_en_target", return_value={}), \
             mock.patch.object(m.ctl, "metricas_clients", return_value={}), \
             mock.patch.object(m.ctl, "target_store", return_value=[]), \
             mock.patch.object(m.desp, "parchear", return_value={"t": 1}) as pa, \
             mock.patch.object(m.desp, "esperar_en_vigor", return_value=r_espera) as ev, \
             mock.patch.object(m.desp, "desplegar", return_value=r_espera) as de:
            reg = m.inject("r1", None, d)
        return reg, pa, ev, de

    def test_26_parchea_la_034_y_no_exige_que_este_lista(self):
        with tempfile.TemporaryDirectory() as td:
            reg, pa, ev, de = self._inject(s26, Path(td), {"ok": True, "tardo_s": 9, "estado": estado_v()})
            self.assertEqual(json.loads((Path(td) / "params_activos.json").read_text())["imagen"],
                             desp.IMAGEN_CAIDA)
        pa.assert_called_once_with(imagen=desp.IMAGEN_CAIDA)
        ev.assert_called_once()
        de.assert_not_called()
        self.assertEqual(reg["despliegue"]["ok"], True)

    def test_27_28_29_despliegan_su_version(self):
        for m, img in ((s27, desp.IMAGEN_ESCRITOR), (s28, desp.IMAGEN_ERRORES),
                       (s29, desp.IMAGEN_CUELGUE)):
            with tempfile.TemporaryDirectory() as td:
                _, pa, ev, de = self._inject(m, Path(td), {"ok": True, "tardo_s": 12, "estado": estado_v()})
            de.assert_called_once_with(imagen=img)
            pa.assert_not_called()

    def test_inject_falla_si_no_queda_en_vigor(self):
        for m in (s26, s27, s28, s29):
            with tempfile.TemporaryDirectory() as td, self.assertRaises(RuntimeError):
                self._inject(m, Path(td), {"ok": False, "tardo_s": 240, "coincide": {}, "estado": {}})

    def test_inject_exige_canonico_y_fondo(self):
        for m in (s26, s27, s28, s29, s30, s31, s32):
            with tempfile.TemporaryDirectory() as td:
                with mock.patch.object(m.ram, "exigir_fondo", side_effect=RuntimeError("sin fondo")), \
                     self.assertRaises(RuntimeError):
                    m.inject("r1", None, Path(td))
                with mock.patch.object(m.ram, "exigir_fondo", return_value=FONDO_SI), \
                     mock.patch.object(m.desp, "estado", return_value=estado_v(servicio=srv(8000, 8000))), \
                     self.assertRaisesRegex(RuntimeError, "canónico"):
                    m.inject("r1", None, Path(td))

    def test_activa_exige_version_en_vigor_y_fondo(self):
        for m, img in ((s26, desp.IMAGEN_CAIDA), (s27, desp.IMAGEN_ESCRITOR),
                       (s28, desp.IMAGEN_ERRORES), (s29, desp.IMAGEN_CUELGUE)):
            e = estado_v(imagen=img, pods=[pod_v(imagen=img, listo=False, reinicios=3)])
            with tempfile.TemporaryDirectory() as td, \
                 mock.patch.object(m.dem, "efecto_en_target", return_value={}), \
                 mock.patch.object(m.ctl, "metricas_clients", return_value={}), \
                 mock.patch.object(m.ctl, "target_store", return_value=[]):
                for est, fondo, esperado in ((e, FONDO_SI, True), (e, FONDO_NO, False),
                                             (estado_v(), FONDO_SI, False)):
                    with mock.patch.object(m.desp, "estado", return_value=est), \
                         mock.patch.object(m.dem.FONDO, "presencia", return_value=fondo):
                        self.assertEqual(m.verificar_activa(Path(td))["ok"], esperado, (m.NOMBRE, esperado))

    def test_revert_restaura_aunque_falle_el_fondo(self):
        for m in MODULOS.values():
            with mock.patch.object(m.dem.FONDO, "parar", side_effect=RuntimeError("x")), \
                 mock.patch.object(m.desp, "restaurar", return_value={"ok": True, "cambio": True}) as r:
                with self.assertRaises(RuntimeError):
                    m.revert()
            r.assert_called_once()

    def test_retirada_exige_canonico_con_servicio(self):
        for m in MODULOS.values():
            for est, esperado in ((estado_v(), True), (estado_v(servicio=srv(8000, 8000)), False),
                                  (estado_v(imagen=desp.IMAGEN_CAIDA), False)):
                with mock.patch.object(m.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
                     mock.patch.object(m.desp, "estado", return_value=est), \
                     mock.patch.object(m.dem, "efecto_en_target", return_value={}):
                    self.assertEqual(m.verificar_retirada()["ok"], esperado, m.NOMBRE)

    def test_registro_del_escritor_y_del_candado(self):
        store = [{"pod": "t-1", "version": "0.3.5",
                  "writer": {"state": "starting", "restarts": 6, "last_exit_code": 1},
                  "ordering": {"sources": 0, "lock_waiting": 470, "lock_timeouts": 857}}]
        with mock.patch.object(s27.ctl, "target_store", return_value=store):
            self.assertEqual(s27.escritor()[0]["restarts"], 6)
            self.assertEqual(s29.candado()[0]["lock_waiting"], 470)
        with mock.patch.object(s27.ctl, "target_store", side_effect=OSError("x")):
            self.assertIn("error", s27.escritor()[0])
            self.assertIn("error", s29.candado()[0])


# ============================================================
# 30 (liveness), 31 (Service) y 32 (nodeSelector)
# ============================================================

class Configuracion(unittest.TestCase):
    def test_30_parchea_la_liveness(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s30.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s30.desp, "estado", return_value=estado_v()), \
             mock.patch.object(s30.dem, "efecto_en_target", return_value={}), \
             mock.patch.object(s30.desp, "parchear", return_value={}) as pa, \
             mock.patch.object(s30.desp, "esperar_en_vigor",
                               return_value={"ok": True, "tardo_s": 8, "estado": estado_v()}) as ev:
            s30.inject("r1", None, Path(td))
            comprobar = ev.call_args.args[0]
        pa.assert_called_once_with(liveness_ruta="/healthz")
        self.assertTrue(comprobar(estado_v(liveness_ruta="/healthz", pods=[
            pod_v(liveness_ruta="/healthz", listo=False, reinicios=2)]))["en_vigor"])
        self.assertFalse(comprobar(estado_v())["en_vigor"])

    def test_30_rechaza_la_ruta_canonica(self):
        with self.assertRaises(ValueError):
            s30.inject("r1", {"liveness_ruta": "/health"}, Path(tempfile.gettempdir()))

    def test_31_parchea_el_servicio_y_espera_a_fog(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s31.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s31.desp, "estado", return_value=estado_v()), \
             mock.patch.object(s31.dem, "efecto_en_target", return_value={}), \
             mock.patch.object(s31.desp, "parchear_servicio", return_value={}) as ps, \
             mock.patch.object(s31.desp, "esperar_servicio", return_value={"ok": True}) as es, \
             mock.patch.object(s31.desp, "parchear") as pa:
            s31.inject("r1", None, Path(td))
        ps.assert_called_once_with(8000)
        self.assertEqual(es.call_args.args[0], 8000)
        pa.assert_not_called()

    def test_31_presencia_por_el_servicio(self):
        with tempfile.TemporaryDirectory() as td:
            s31.ctl.guardar_params(Path(td), s31.PARAMS_POR_DEFECTO)
            for est, fondo, esperado in ((estado_v(servicio=srv(8000, 8000)), FONDO_SI, True),
                                         (estado_v(servicio=srv(8000, 8080)), FONDO_SI, False),
                                         (estado_v(servicio=srv(8000, 8000)), FONDO_NO, False)):
                with mock.patch.object(s31.desp, "estado", return_value=est), \
                     mock.patch.object(s31.dem.FONDO, "presencia", return_value=fondo), \
                     mock.patch.object(s31.ctl, "metricas_clients", return_value={}), \
                     mock.patch.object(s31.dem, "efecto_en_target", return_value={}):
                    self.assertEqual(s31.verificar_activa(Path(td))["ok"], esperado)

    def test_31_rechaza_el_puerto_canonico(self):
        with self.assertRaises(ValueError):
            s31.inject("r1", {"target_port": 8080}, Path(tempfile.gettempdir()))

    def test_32_pendiente(self):
        p = s32.PARAMS_POR_DEFECTO
        sel = p["node_selector"]
        nuevo = pod_v("t-2", fase="Pending", node_selector=sel,
                      no_planificado="0/1 nodes are available: 1 node(s) didn't match Pod's node affinity/selector.")
        viejo = pod_v("t-1")
        c = s32.pendiente(estado_v(node_selector=sel, pods=[viejo, nuevo]), p)
        self.assertTrue(c["en_vigor"])
        self.assertEqual((c["pendientes"], c["sirviendo"]), (1, 1))
        # sin pod nuevo todavía, o con la plantilla aún sin llegar a fog: no
        self.assertFalse(s32.pendiente(estado_v(node_selector=sel, pods=[viejo]), p)["en_vigor"])
        e = estado_v(node_selector=sel, pods=[viejo, nuevo])
        e["fog"] = {**e["fog"], "node_selector": {}}
        self.assertFalse(s32.pendiente(e, p)["en_vigor"])
        # si el pod nuevo llegara a correr, ya no es la avería
        corre = pod_v("t-2", node_selector=sel)
        self.assertFalse(s32.pendiente(estado_v(node_selector=sel, pods=[viejo, corre]), p)["en_vigor"])

    def test_32_parchea_el_selector(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s32.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s32.desp, "estado", return_value=estado_v()), \
             mock.patch.object(s32.dem, "efecto_en_target", return_value={}), \
             mock.patch.object(s32.desp, "parchear", return_value={}) as pa, \
             mock.patch.object(s32.desp, "esperar_en_vigor",
                               return_value={"ok": True, "tardo_s": 6, "estado": estado_v()}):
            s32.inject("r1", None, Path(td))
            guardado = json.loads((Path(td) / "params_activos.json").read_text())
        pa.assert_called_once_with(node_selector={"node-role.kubernetes.io/worker": "true"})
        self.assertEqual(guardado["node_selector"], {"node-role.kubernetes.io/worker": "true"})


# ============================================================
# Imágenes 0.3.4–0.3.7 (código; ningún README entra en la imagen)
# ============================================================

def _main(v):
    return (WORKLOADS / f"http-workload-target-{v}" / "app" / "main.py").read_text()


def _nuevo(v):
    """Líneas que añade una versión a la 0.3.0, sin el docstring del módulo."""
    viejas = set(_main("0.3.0").splitlines())
    return [l for l in _main(v).split('"""', 2)[2].splitlines() if l not in viejas]


class Imagenes(unittest.TestCase):
    def test_version_registro_y_dockerfile(self):
        base = (WORKLOADS / "http-workload-target-0.3.0" / "app" / "journal.py").read_bytes()
        for v in VERSIONES:
            d = WORKLOADS / f"http-workload-target-{v}"
            self.assertIn(f'VERSION = "{v}"', _main(v))
            self.assertEqual((d / "app" / "journal.py").read_bytes(), base, v)
            self.assertTrue((d / "README.md").exists(), v)
            copias = [l.split()[1] for l in (d / "Dockerfile").read_text().splitlines()
                      if l.startswith("COPY")]
            self.assertEqual(copias, ["requirements.txt", "app"], v)
            self.assertEqual((d / "requirements.txt").read_bytes(),
                             (WORKLOADS / "http-workload-target-0.3.0" / "requirements.txt").read_bytes())
            self.assertFalse(list((d / "app").glob("__pycache__")), v)

    def test_sin_palabras_delatoras(self):
        for v in VERSIONES:
            texto = "\n".join(_nuevo(v)).lower()
            self.assertTrue(texto, v)
            for p in PROHIBIDO:
                self.assertIsNone(re.search(rf"\b{re.escape(p)}\b", texto), (v, p))
        escritor = (WORKLOADS / "http-workload-target-0.3.5" / "app" / "store_writer.py").read_text().lower()
        for p in PROHIBIDO:
            self.assertIsNone(re.search(rf"\b{re.escape(p)}\b", escritor), p)

    def test_034_sale_si_falla_el_checkpoint_y_nadie_crea_su_carpeta(self):
        m = _main("0.3.4")
        self.assertIn('CHECKPOINT_DIR = os.path.join(DATA_DIR, "journal", "checkpoints")', m)
        self.assertNotIn("makedirs(CHECKPOINT_DIR", m)
        self.assertIn("os._exit(1)", m)
        self.assertIn('_critical_task(_checkpointer(), "journal-checkpoint")', m)

    def test_035_el_padre_y_el_hijo_no_usan_la_misma_variable(self):
        m = _main("0.3.5")
        self.assertIn('"STORE_BATCH": str(STORE_BATCH)', m)
        self.assertNotIn("STORE_WRITER_BATCH", m)
        self.assertIn('raise HTTPException(status_code=503, detail="store unavailable")', m)

    def test_035_escritor_muere_con_el_entorno_del_padre_y_funciona_con_el_suyo(self):
        app = WORKLOADS / "http-workload-target-0.3.5"
        with tempfile.TemporaryDirectory() as td:
            base = {"PATH": os.environ.get("PATH", "/usr/bin"), "STORE_DIR": f"{td}/store",
                    "STORE_OWNER": "t-1"}
            r = subprocess.run([sys.executable, "-B", "-m", "app.store_writer"], cwd=app,
                               input=b'{"a":1}\n', capture_output=True, timeout=30,
                               env={**base, "STORE_BATCH": "64"})
            self.assertEqual(r.returncode, 1)
            self.assertIn(b"KeyError: 'STORE_WRITER_BATCH'", r.stderr)
            r = subprocess.run([sys.executable, "-B", "-m", "app.store_writer"], cwd=app,
                               input=b'{"a":1}\n{"b":2}\n{"c":3}\n', capture_output=True,
                               timeout=30, env={**base, "STORE_WRITER_BATCH": "2"})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, b"ready\nok\nok\nok\n")
            self.assertEqual(len(Path(td, "store", "events-t-1.log").read_text().splitlines()), 3)
        self.assertFalse(list((app / "app").glob("__pycache__")))

    def test_036_el_inicio_del_span_no_se_puede_serializar(self):
        m = _main("0.3.6")
        self.assertIn('"start": datetime.now(timezone.utc)}', m)
        self.assertIn('_spans.debug("span start %s", json.dumps(span))', m)
        self.assertIn("app.add_middleware(_SampledSpans)", m)
        self.assertIn('scope["path"].startswith("/admin/")', m)      # el motor lee bien

    def test_037_el_candado_se_pide_dos_veces(self):
        m = _main("0.3.7")
        registrar = m[m.index("async def _register_source"):m.index("async def _track_order")]
        seguir = m[m.index("async def _track_order"):m.index("class _HideAdmin")]
        self.assertIn("async with _ordering():", registrar)
        self.assertIn("async with _ordering():", seguir)
        self.assertIn("await _register_source(source_id)", seguir)
        self.assertIn("_order_lock = asyncio.Lock()", m)
        self.assertIn("ORDER_LOCK_TIMEOUT_S", m)

    def test_manifiesto_canonico_coincide_con_despliegue(self):
        y = (DIR.parent / "manifests" / "http-workload-target.yaml").read_text()
        self.assertRegex(y, r"livenessProbe:\s*\n\s*httpGet:\s*\n\s*path: /health\b")
        self.assertRegex(y, r"readinessProbe:\s*\n\s*httpGet:\s*\n\s*path: /ready\b")
        self.assertNotIn("nodeSelector", y)
        self.assertRegex(y, r"port: 8080\s*\n\s*targetPort: 8080")


if __name__ == "__main__":
    unittest.main()
