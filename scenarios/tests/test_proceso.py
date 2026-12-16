"""Pruebas sin testbed de las averías 34, 37, 38 y 39 (grupo «Proceso bloqueado o caído»), de
`_proceso.py`, de `_nodo.sudo()` / `procesos_contenedor()` y de las imágenes 0.4.x del target.

    cd scenarios && python3 -m unittest tests.test_proceso
"""

import base64
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIR))
sys.path.append(str(DIR.parent))          # para `motor.run_libre` (contrato de las transitorias)

import _despliegue as desp  # noqa: E402
import _nodo as nodo  # noqa: E402
import _proceso as proc  # noqa: E402
from motor import run_libre  # noqa: E402

WORKLOADS = DIR.parent / "workloads"
PROHIBIDO = ("p3", "averia", "avería", "fault", "bug", "defect", "leak", "fuga", "inject",
             "deadlock", "reentrant", "crash", "hang", "freeze", "s34", "s37", "s38", "s39")


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s34, s37, s38, s39 = (cargar(f"s{i}") for i in (34, 37, 38, 39))
MODULOS = {34: s34, 37: s37, 38: s38, 39: s39}

FONDO_SI = {"presente": True, "intentos_por_s": 120.0, "ok_por_s": 120.0, "timeouts": 0,
            "errores": 0, "source_id": "fijo"}
FONDO_NO = {**FONDO_SI, "presente": False, "intentos_por_s": 0.0}
CID = "containerd://" + "ab12" * 16


def canon_ok():
    return {"ok": True, "en_vigor": True, "pods_viejos_borrandose": 0}


def pod(nombre="t-1", listo=True, reinicios=0, contenedor=CID, **kw):
    return {"pod": nombre, "fase": "Running", "listo": listo, "borrandose": False,
            "reinicios": reinicios, "contenedor": contenedor, "ultimo_fin": None,
            "ultimo_codigo": None, **kw}


def adm(scope=None, pod_="t-1", **kw):
    return {"pod": pod_, "version": "0.4.0", "scope": scope, "held_slots": 0, "waiting": 0, **kw}


def procs_de(*estados, pod_="t-1", ok=True):
    return [{"pod": pod_, "listo": True, "reinicios": 0, "ok": ok, "intentos": 1,
             "procesos": [{"pid": 1000 + i, "estado": e, "pid_ns": i + 1} for i, e in enumerate(estados)]}]


# ============================================================
# Interfaz
# ============================================================

class Interfaz(unittest.TestCase):
    EXCEL = {34: "RESTART_WORKLOAD", 37: "RESTART_WORKLOAD (target)",
             38: "corto: WAIT_NATIVE; largo: a medir", 39: "WAIT_NATIVE"}

    def test_atributos_del_motor(self):
        for i, m in MODULOS.items():
            self.assertEqual(m.AVERIA_ID, i)
            self.assertEqual(m.GRUPO, "Proceso bloqueado o caído")
            self.assertEqual(m.ACCION_HIPOTESIS, self.EXCEL[i])
            self.assertEqual((m.CLUSTER, m.NAMESPACE, m.WORKLOAD), ("fog", "p0-app", "http-workload-target"))
            for f in ("preparar", "inject", "verificar_activa", "revert", "verificar_retirada"):
                self.assertTrue(callable(getattr(m, f)), (i, f))
        self.assertEqual(s34.PERSISTENCIA, "hasta_retirada")
        self.assertEqual(s37.PERSISTENCIA, "hasta_retirada")
        self.assertEqual(s38.PERSISTENCIA, "transitoria")
        self.assertEqual(s39.PERSISTENCIA, "transitoria")
        self.assertEqual(s38.PILAR, ["QoS", "Latencia"])

    def test_ambitos(self):
        self.assertEqual(s34.PARAMS_POR_DEFECTO["scope"], "data")
        self.assertEqual(s37.PARAMS_POR_DEFECTO["scope"], "store")
        for m in (s34, s37):
            self.assertEqual(m.PARAMS_POR_DEFECTO["ttl_s"], m.T_MAX_SEGURIDAD_S)

    def test_preparar_lanza_el_fondo_con_su_clave(self):
        for i, m in MODULOS.items():
            with mock.patch.object(m.dem, "efecto_en_target", return_value={}), \
                 mock.patch.object(m.ram, "lanzar_fondo", return_value={"pids": [1]}) as lf:
                m.preparar({"fondo_rps": 90})
            self.assertEqual(lf.call_args.args[0], f"s{i}")
            self.assertEqual(lf.call_args.args[1]["fondo_rps"], 90)

    def test_duraciones(self):
        self.assertEqual(s38.duracion_s(), 25.0)
        self.assertEqual(s38.DURACIONES_BARRIDO, (25, 90))
        self.assertEqual(s38.duracion_s({"duracion_s": 90}), 90.0)
        for mal in (0, 0.5, 900, -3):
            with self.assertRaises(ValueError):
                s38.duracion_s({"duracion_s": mal})
        self.assertEqual(s39.duracion_s(), 0.0)


class Contrato(unittest.TestCase):
    """Lo que el motor exigirá en t030, t120 y t300 (`run_libre.estado_esperado`)."""

    def esperado(self, m, t, params=None, inj=5.0):
        op = SimpleNamespace(margen_transitoria_s=run_libre.MARGEN_TRANSITORIA_S)
        return run_libre.estado_esperado(m, op, t, m.duracion_s(params), inj)

    def test_38_corta_ya_retirada_en_los_tres_instantes(self):
        for d in (8, 25):
            self.assertEqual([self.esperado(s38, t, {"duracion_s": d}) for t in (30.5, 120, 300)],
                             [False, False, False], d)

    def test_38_larga_activa_en_t030(self):
        self.assertEqual([self.esperado(s38, t, {"duracion_s": 90}) for t in (30.5, 120, 300)],
                         [True, False, False])

    def test_39_retirada_en_los_tres_instantes(self):
        self.assertEqual([self.esperado(s39, t, inj=40) for t in (30.5, 120, 300)],
                         [False, False, False])

    def test_34_y_37_activas_siempre(self):
        for m in (s34, s37):
            self.assertTrue(run_libre.estado_esperado(m, None, 300, None))


# ============================================================
# 34 y 37: admisión de workers
# ============================================================

class Admision(unittest.TestCase):
    def test_retenida_exige_todos_los_pods_y_ninguno_con_error(self):
        self.assertTrue(proc.retenida([adm("data")], "data")["ok"])
        self.assertTrue(proc.retenida([adm("data"), adm("data", "t-2")], "data")["ok"])
        self.assertFalse(proc.retenida([adm("data"), adm(None, "t-2")], "data")["ok"])
        self.assertFalse(proc.retenida([adm("data"), {"pod": "t-2", "error": "timeout"}], "data")["ok"])
        self.assertFalse(proc.retenida([adm("store")], "data")["ok"])
        self.assertFalse(proc.retenida([], "data")["ok"])
        self.assertFalse(proc.retenida([{"pod": None, "error": "kubectl"}], "data")["ok"])

    def test_suelta(self):
        self.assertTrue(proc.suelta([adm(None)])["ok"])
        self.assertFalse(proc.suelta([adm("data")])["ok"])
        self.assertFalse(proc.suelta([adm(None), {"pod": "t-2", "error": "x"}])["ok"])
        self.assertFalse(proc.suelta([])["ok"])

    def test_retener_valida_el_ambito(self):
        with self.assertRaises(ValueError):
            proc.retener("todo", 60)

    def test_target_workers_exige_ttl_al_retener(self):
        with mock.patch.object(proc.ctl, "_a_todos", return_value=[]) as a:
            with self.assertRaises(ValueError):
                proc.ctl.target_workers("data")
            proc.ctl.target_workers("data", 900)
            proc.ctl.target_workers(None)
            proc.ctl.target_workers()
        self.assertEqual(a.call_args_list[0].args[1:], ("PUT", "/admin/workers",
                                                         {"scope": "data", "ttl_seconds": 900}))
        self.assertEqual(a.call_args_list[1].args[1:], ("PUT", "/admin/workers", {"scope": None}))
        self.assertEqual(a.call_args_list[2].args[1:], ("GET", "/admin/workers"))


class Averia34y37(unittest.TestCase):
    def _inject(self, m, d, workers=None, canon=True, fondo=FONDO_SI):
        e = {"pods": []}
        lecturas = workers or {"leer": [adm(None)], "data": [adm("data")], "store": [adm("store")]}

        def tw(scope="leer", ttl_s=None):
            return lecturas["leer" if scope == "leer" else scope]
        exigir = (mock.patch.object(m.ram, "exigir_fondo", return_value=fondo) if fondo["presente"]
                  else mock.patch.object(m.ram, "exigir_fondo", side_effect=RuntimeError("sin fondo")))
        with exigir, \
             mock.patch.object(desp, "estado", return_value=e), \
             mock.patch.object(desp, "en_canonico", return_value={**canon_ok(), "ok": canon}), \
             mock.patch.object(proc.ctl, "target_workers", side_effect=tw) as t, \
             mock.patch.object(s34.dem, "efecto_en_target", return_value={}), \
             mock.patch.object(s34.ctl, "metricas_clients", return_value={}), \
             mock.patch.object(s37.ctl, "target_store", return_value=[{"pod": "t-1", "in_use": 8}]):
            reg = m.inject("r1", None, d)
        return reg, t

    def test_retiene_su_ambito_con_ttl(self):
        for m, scope in ((s34, "data"), (s37, "store")):
            with tempfile.TemporaryDirectory() as td:
                reg, t = self._inject(m, Path(td))
                self.assertTrue((Path(td) / "inyecciones.jsonl").exists())
                self.assertEqual(json.loads((Path(td) / "params_activos.json").read_text())["scope"], scope)
            self.assertEqual(t.call_args_list[-1].args, (scope, 900))
            self.assertTrue(reg["admision"]["ok"])
        self.assertIn("almacen", reg)

    def test_no_inyecta_sin_fondo_ni_fuera_de_canonico_ni_con_algo_retenido(self):
        for m in (s34, s37):
            with tempfile.TemporaryDirectory() as td:
                with self.assertRaises(RuntimeError):
                    self._inject(m, Path(td), fondo=FONDO_NO)
                with self.assertRaisesRegex(RuntimeError, "canónico"):
                    self._inject(m, Path(td), canon=False)
                with self.assertRaisesRegex(RuntimeError, "libre"):
                    self._inject(m, Path(td), workers={"leer": [adm("data")], "data": [], "store": []})

    def test_falla_si_el_target_no_retiene(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(RuntimeError, "no retuvo"):
            self._inject(s34, Path(td), workers={"leer": [adm(None)],
                                                 "data": [{"pod": "t-1", "error": "HTTP 404"}], "store": []})

    def _activa(self, m, lectura, fondo):
        with tempfile.TemporaryDirectory() as td:
            proc.ctl.guardar_params(Path(td), m.PARAMS_POR_DEFECTO)
            with mock.patch.object(proc.ctl, "target_workers", return_value=lectura), \
                 mock.patch.object(m.dem.FONDO, "presencia", return_value=fondo), \
                 mock.patch.object(s34.ctl, "metricas_clients", return_value={}), \
                 mock.patch.object(s34.dem, "efecto_en_target", return_value={}), \
                 mock.patch.object(s37.ctl, "target_store", return_value=[]):
                return m.verificar_activa(Path(td))["ok"]

    def test_presencia(self):
        self.assertTrue(self._activa(s34, [adm("data")], FONDO_SI))
        self.assertFalse(self._activa(s34, [adm("data")], FONDO_NO))
        self.assertFalse(self._activa(s34, [adm(None)], FONDO_SI))          # p. ej. tras un reinicio
        self.assertFalse(self._activa(s34, [adm("store")], FONDO_SI))
        self.assertTrue(self._activa(s37, [adm("store")], FONDO_SI))
        self.assertFalse(self._activa(s37, [adm("data")], FONDO_SI))

    def test_revert_suelta_y_restaura_aunque_falle_el_fondo(self):
        for m in (s34, s37):
            with mock.patch.object(m.dem.FONDO, "parar", side_effect=RuntimeError("x")), \
                 mock.patch.object(proc.ctl, "target_workers", return_value=[adm(None)]) as t, \
                 mock.patch.object(desp, "restaurar", return_value={"ok": True, "cambio": False}) as r, \
                 self.assertRaises(RuntimeError):
                m.revert()
            t.assert_called_once_with(None)
            r.assert_called_once()

    def test_retirada(self):
        for lectura, esperado in (([adm(None)], True), ([adm("data")], False),
                                  ([{"pod": None, "error": "kubectl"}], False)):
            with mock.patch.object(s34.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
                 mock.patch.object(proc.ctl, "target_workers", return_value=lectura), \
                 mock.patch.object(desp, "estado", return_value={"pods": []}), \
                 mock.patch.object(desp, "en_canonico", return_value=canon_ok()), \
                 mock.patch.object(s34.dem, "efecto_en_target", return_value={}):
                self.assertEqual(s34.verificar_retirada()["ok"], esperado)


# ============================================================
# _nodo: sudo y procesos de un contenedor
# ============================================================

class Nodo(unittest.TestCase):
    CRED = {"fog": ("u@10.0.0.1", "CLAVE-DE-PRUEBA")}

    def test_sudo_clave_por_la_entrada_y_script_en_base64(self):
        with mock.patch.object(nodo, "_credenciales", return_value=self.CRED), \
             mock.patch.object(nodo.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            nodo.sudo("fog", "kill -STOP 12\n")
        cmd = run.call_args.args[0]
        kw = run.call_args.kwargs
        self.assertNotIn("CLAVE-DE-PRUEBA", " ".join(cmd))
        self.assertEqual(kw["input"], "CLAVE-DE-PRUEBA\n")
        self.assertIn("sudo -S -p ''", cmd[-1])
        b64 = re.search(r"echo (\S+) \| base64 -d", cmd[-1]).group(1)
        self.assertEqual(base64.b64decode(b64).decode(), "kill -STOP 12\n")
        self.assertEqual(kw["env"]["SSHPASS"], "CLAVE-DE-PRUEBA")

    def test_sudo_timeout_no_lanza(self):
        with mock.patch.object(nodo, "_credenciales", return_value=self.CRED), \
             mock.patch.object(nodo.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            r = nodo.sudo("fog", "true", timeout=1)
        self.assertEqual(r.returncode, 124)
        self.assertNotIn("CLAVE-DE-PRUEBA", " ".join(r.args))

    def test_id_contenedor(self):
        self.assertEqual(nodo.id_contenedor(CID), "ab12" * 16)
        for mal in ("", None, "containerd://abc; rm -rf /", "docker://XYZ" * 3, "containerd://12"):
            with self.assertRaises(ValueError):
                nodo.id_contenedor(mal)

    def test_procesos_contenedor_interpreta_la_salida(self):
        r = subprocess.CompletedProcess([], 0, "4321 S 1\n4400 T 7\nbasura\n", "")
        with mock.patch.object(nodo, "leer", return_value=(r, 2)) as le:
            p = nodo.procesos_contenedor("fog", CID)
        self.assertTrue(p["ok"])
        self.assertEqual(p["intentos"], 2)
        self.assertEqual(p["procesos"], [{"pid": 4321, "estado": "S", "pid_ns": 1},
                                         {"pid": 4400, "estado": "T", "pid_ns": 7}])
        self.assertIn("ab12" * 16, le.call_args.args[1])

    def test_procesos_contenedor_no_lanza(self):
        self.assertFalse(nodo.procesos_contenedor("fog", "mal")["ok"])
        r = subprocess.CompletedProcess([], 255, "", "ssh caído")
        with mock.patch.object(nodo, "leer", return_value=(r, 3)):
            p = nodo.procesos_contenedor("fog", CID)
        self.assertEqual((p["ok"], p["procesos"], p["intentos"]), (False, [], 3))

    def test_script_procesos_ejecutado_de_verdad(self):
        """El script de lectura, sobre este mismo proceso (su cgroup no lleva el ID): sin salida."""
        r = subprocess.run(["sh", "-c", nodo._script_procesos("f" * 64)], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


# ============================================================
# _proceso: scripts de 38 y 39
# ============================================================

class Scripts(unittest.TestCase):
    def test_congelar(self):
        s = proc.script_congelar([1200, 1300], 25)
        self.assertTrue(s.startswith("kill -STOP 1200 1300 || exit 3\n"))
        self.assertIn("setsid sh -c 'sleep 25; kill -CONT 1200 1300 2>/dev/null' "
                      "reanudar-http-workload-target", s)
        self.assertIn("</dev/null &", s)
        for mal in ([], ["1; reboot"]):
            with self.assertRaises(ValueError):
                proc.script_congelar(mal, 25)
        with self.assertRaises(ValueError):
            proc.script_congelar([1], 0)

    def test_reanudar_no_se_encuentra_a_si_mismo(self):
        s = proc.script_reanudar([1200])
        self.assertIn("pgrep -f '[r]eanudar-http-workload-target'", s)
        self.assertIn("kill -CONT 1200", s)
        self.assertNotIn("reanudar-http-workload-target'", s.replace("[r]", ""))
        self.assertNotIn("kill -CONT", proc.script_reanudar([]))

    def test_congelar_y_reanudar_ejecutados_de_verdad(self):
        """Sobre un proceso propio (sin sudo): para, se reanuda solo y `reanudar()` corta la espera."""
        import time
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            def estado():
                return Path(f"/proc/{p.pid}/stat").read_text().rsplit(") ", 1)[1].split()[0]
            def rean():
                return subprocess.run(["sh", "-c", "pgrep -f '[r]eanudar-http-workload-target' || true"],
                                      capture_output=True, text=True).stdout.split()
            def esperar(cond):
                t0 = time.monotonic()
                while not cond() and time.monotonic() - t0 < 5:
                    time.sleep(0.05)
                return cond()
            subprocess.run(["sh", "-c", proc.script_congelar([p.pid], 1)], check=True)
            self.assertTrue(esperar(lambda: estado() == "T"))
            self.assertTrue(rean())
            self.assertTrue(esperar(lambda: estado() != "T" and not rean()))
            subprocess.run(["sh", "-c", proc.script_congelar([p.pid], 60)], check=True)
            self.assertTrue(esperar(lambda: estado() == "T"))
            subprocess.run(["sh", "-c", proc.script_reanudar([p.pid])], check=True)
            self.assertTrue(esperar(lambda: estado() != "T" and not rean()))
        finally:
            p.kill()
            p.wait()

    def test_segv(self):
        s = proc.script_segv(4321)
        self.assertIn('python3 -c "$(echo ', s)
        self.assertTrue(s.rstrip().endswith(" 4321"))
        b64 = re.search(r"echo (\S+) \| base64 -d", s).group(1)
        codigo = base64.b64decode(b64).decode()
        compile(codigo, "segv", "exec")
        self.assertIn("r.rip = 0", codigo)
        for mal in (0, 1, -5):
            with self.assertRaises(ValueError):
                proc.script_segv(mal)

    def test_parados_y_pids(self):
        ps = procs_de("S", "T") + procs_de("T", pod_="t-2")
        self.assertEqual(proc.parados(ps), [1001, 1000])
        self.assertEqual(proc.todos_los_pids(ps), [1000, 1001, 1000])


# ============================================================
# 38: proceso congelado
# ============================================================

class Averia38(unittest.TestCase):
    def _inject(self, d, lecturas, congelar=None, rean_pids=(), canon=True):
        with mock.patch.object(s38.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(desp, "estado", return_value={"pods": []}), \
             mock.patch.object(desp, "en_canonico", return_value={**canon_ok(), "ok": canon}), \
             mock.patch.object(proc, "pods_vivos", return_value=[pod()]), \
             mock.patch.object(proc, "procesos", side_effect=lecturas if not callable(lecturas)
                               else lambda *a: lecturas()) as pr, \
             mock.patch.object(proc, "reanudador", return_value={"ok": True, "pids": list(rean_pids)}), \
             mock.patch.object(proc, "congelar", return_value=congelar or {"codigo": 0, "salida": "reanudador 9"}) as c, \
             mock.patch.object(s38.dem, "efecto_en_target", return_value={}), \
             mock.patch.object(s38, "T_COMPROBAR_S", 0.5), \
             mock.patch.object(s38.time, "sleep"):
            reg = s38.inject("r1", {"duracion_s": 8}, d)
        return reg, c, pr

    def test_congela_todos_los_procesos_y_guarda_los_pids(self):
        with tempfile.TemporaryDirectory() as td:
            reg, c, _ = self._inject(Path(td), [procs_de("S", "S"), procs_de("T", "T")])
            self.assertEqual(json.loads((Path(td) / "congelados.json").read_text())["pids"], [1000, 1001])
        self.assertEqual(c.call_args.args, ([1000, 1001], 8.0))
        self.assertEqual(reg["params"]["duracion_s"], 8.0)

    def test_falla_si_no_quedan_parados(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(RuntimeError, "congelaron"):
            self._inject(Path(td), lambda: procs_de("S"))

    def test_falla_si_congelar_falla(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(RuntimeError, "congelaron"):
            self._inject(Path(td), [procs_de("S")], congelar={"codigo": 1, "error": "sudo"})

    def test_no_inyecta_si_ya_hay_parados_o_reanudador_o_sin_leer(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError, "antes de inyectar"):
                self._inject(Path(td), [procs_de("T")])
            with self.assertRaisesRegex(RuntimeError, "antes de inyectar"):
                self._inject(Path(td), [procs_de("S")], rean_pids=[77])
            with self.assertRaisesRegex(RuntimeError, "leer"):
                self._inject(Path(td), [procs_de("S", ok=False)])
            with self.assertRaisesRegex(RuntimeError, "canónico"):
                self._inject(Path(td), [procs_de("S")], canon=False)

    def _activa(self, lectura, fondo=FONDO_SI):
        with mock.patch.object(proc, "procesos", return_value=lectura), \
             mock.patch.object(proc, "reanudador", return_value={"ok": True, "pids": []}), \
             mock.patch.object(s38.dem.FONDO, "presencia", return_value=fondo), \
             mock.patch.object(s38.dem, "efecto_en_target", return_value={}):
            return s38.verificar_activa()["ok"]

    def test_presencia(self):
        self.assertTrue(self._activa(procs_de("T")))
        self.assertFalse(self._activa(procs_de("S")))
        self.assertFalse(self._activa(procs_de("T"), FONDO_NO))
        self.assertFalse(self._activa([]))

    def test_revert_reanuda_los_guardados_y_los_actuales(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "congelados.json").write_text(json.dumps({"pids": [1000, 55]}))
            with mock.patch.object(s38.dem.FONDO, "copiar_registro"), \
                 mock.patch.object(proc, "procesos", return_value=procs_de("S")), \
                 mock.patch.object(proc, "reanudar", return_value={"codigo": 0}) as re_, \
                 mock.patch.object(s38.dem.FONDO, "parar", return_value=[1]), \
                 mock.patch.object(desp, "restaurar", return_value={"ok": True, "cambio": False}):
                s38.revert(Path(td))
        self.assertEqual(re_.call_args.args[0], [55, 1000])

    def test_revert_reanuda_aunque_no_pueda_leer_y_para_el_fondo(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "congelados.json").write_text(json.dumps({"pids": [1000]}))
            with mock.patch.object(s38.dem.FONDO, "copiar_registro"), \
                 mock.patch.object(proc, "procesos", side_effect=RuntimeError("kubectl")), \
                 mock.patch.object(proc, "reanudar", return_value={"codigo": 0}) as re_, \
                 mock.patch.object(s38.dem.FONDO, "parar", return_value=[1]) as pa, \
                 mock.patch.object(desp, "restaurar", return_value={"ok": True, "cambio": False}):
                txt = s38.revert(Path(td))
        self.assertEqual(re_.call_args.args[0], [1000])
        pa.assert_called_once()
        self.assertIn("sin leer", txt)

    def test_retirada(self):
        casos = ((procs_de("S"), [], True), (procs_de("T"), [], False), (procs_de("S"), [9], False),
                 (procs_de("S", ok=False), [], False))
        for lectura, rean, esperado in casos:
            with mock.patch.object(s38.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
                 mock.patch.object(proc, "procesos", return_value=lectura), \
                 mock.patch.object(proc, "reanudador", return_value={"ok": True, "pids": rean}), \
                 mock.patch.object(desp, "estado", return_value={"pods": []}), \
                 mock.patch.object(desp, "en_canonico", return_value=canon_ok()), \
                 mock.patch.object(s38.dem, "efecto_en_target", return_value={}):
                self.assertEqual(s38.verificar_retirada()["ok"], esperado, (lectura, rean))


# ============================================================
# 39: el proceso muere una vez
# ============================================================

class Averia39(unittest.TestCase):
    def _inject(self, d, vivos=None, lectura=None, segv=None, reinicio=None):
        with mock.patch.object(s39.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(desp, "estado", return_value={"pods": []}), \
             mock.patch.object(desp, "en_canonico", return_value=canon_ok()), \
             mock.patch.object(proc, "pods_vivos", return_value=vivos if vivos is not None else [pod(reinicios=3)]), \
             mock.patch.object(proc, "procesos", return_value=lectura or procs_de("S")), \
             mock.patch.object(proc, "segv", return_value=segv or {"codigo": 0, "salida": "hecho"}) as sg, \
             mock.patch.object(proc, "esperar_reinicio",
                               return_value=reinicio or {"ok": True, "ultimo_codigo": 139}) as er, \
             mock.patch.object(s39.dem, "efecto_en_target", return_value={}):
            reg = s39.inject("r1", None, d)
        return reg, sg, er

    def test_segv_al_proceso_principal_y_espera_el_reinicio(self):
        with tempfile.TemporaryDirectory() as td:
            reg, sg, er = self._inject(Path(td), lectura=procs_de("S", "S"))
        sg.assert_called_once_with(1000)                     # pid_ns 1
        self.assertEqual(er.call_args.args, ("t-1", 3))
        self.assertEqual(reg["reinicio"]["ultimo_codigo"], 139)

    def test_falla_sin_un_unico_pod_o_sin_principal(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError, "1 pod"):
                self._inject(Path(td), vivos=[pod(), pod("t-2")])
            with self.assertRaisesRegex(RuntimeError, "principal"):
                self._inject(Path(td), lectura=[{"pod": "t-1", "ok": True,
                                                  "procesos": [{"pid": 5, "estado": "S", "pid_ns": 7}]}])

    def test_falla_si_no_muere_o_no_vuelve(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError, "no murió"):
                self._inject(Path(td), segv={"codigo": 1, "error": "ptrace"})
            with self.assertRaisesRegex(RuntimeError, "no murió"):
                self._inject(Path(td), reinicio={"ok": False})

    def test_presencia_es_el_target_sin_volver(self):
        for vivos, fondo, esperado in (([pod(listo=False)], FONDO_SI, True), ([pod()], FONDO_SI, False),
                                       ([], FONDO_SI, True), ([pod(listo=False)], FONDO_NO, False)):
            with mock.patch.object(proc, "pods_vivos", return_value=vivos), \
                 mock.patch.object(s39.dem.FONDO, "presencia", return_value=fondo), \
                 mock.patch.object(s39.dem, "efecto_en_target", return_value={}):
                self.assertEqual(s39.verificar_activa()["ok"], esperado)

    def test_revert_no_recrea_el_pod(self):
        with mock.patch.object(s39.dem.FONDO, "parar", return_value=[]), \
             mock.patch.object(desp, "restaurar", return_value={"ok": True, "cambio": False}) as r, \
             mock.patch.object(desp, "reiniciar_pods") as rp:
            s39.revert()
        r.assert_called_once()
        rp.assert_not_called()

    def test_esperar_reinicio(self):
        lecturas = [[pod(reinicios=3)], [pod(reinicios=4, ultimo_codigo=139, ultimo_fin="Error")]]
        with mock.patch.object(desp, "pods_target", side_effect=lecturas), \
             mock.patch.object(proc.time, "sleep"):
            r = proc.esperar_reinicio("t-1", 3, max_s=10)
        self.assertTrue(r["ok"])
        self.assertEqual((r["ultimo_codigo"], r["ultimo_fin"]), (139, "Error"))


# ============================================================
# _despliegue: canónica (0.5.0 desde el 10-12-2026) y pods con su contenedor
# ============================================================

class Despliegue(unittest.TestCase):
    def test_imagenes(self):
        # Desde el 10-12-2026 (averías 40–42): canónica 0.5.0 y las 0.4.x portadas a 0.5.x
        self.assertTrue(desp.IMAGEN_SANA.endswith(":0.5.0"))
        self.assertTrue(desp.IMAGEN_ANTERIOR.endswith(":0.4.0"))
        for img, v in ((desp.IMAGEN_TRAZA, "0.5.1"), (desp.IMAGEN_FUGA, "0.5.2"),
                       (desp.IMAGEN_DEFECTUOSA, "0.5.3"), (desp.IMAGEN_CAIDA, "0.5.4"),
                       (desp.IMAGEN_ESCRITOR, "0.5.5"), (desp.IMAGEN_ERRORES, "0.5.6"),
                       (desp.IMAGEN_CUELGUE, "0.5.7")):
            self.assertTrue(img.endswith(f":{v}"), img)

    def test_manifiesto_canonico(self):
        m = (DIR.parent / "manifests" / "http-workload-target.yaml").read_text()
        self.assertIn(f"image: {desp.IMAGEN_SANA}\n", m)

    def test_pods_target_lleva_contenedor_y_codigo(self):
        item = {"metadata": {"name": "t-1"},
                "spec": {"containers": [{"name": "http-workload-target", "image": desp.IMAGEN_SANA}]},
                "status": {"phase": "Running", "conditions": [],
                           "containerStatuses": [{"ready": True, "restartCount": 1, "containerID": CID,
                                                  "lastState": {"terminated": {"exitCode": 139,
                                                                               "reason": "Error"}}}]}}
        r = subprocess.CompletedProcess([], 0, json.dumps({"items": [item]}), "")
        with mock.patch.object(desp, "_kubectl", return_value=r):
            p = desp.pods_target()[0]
        self.assertEqual((p["contenedor"], p["ultimo_codigo"], p["ultimo_fin"]), (CID, 139, "Error"))


# ============================================================
# Imágenes 0.4.x (código; ningún README entra en la imagen)
# ============================================================

def _main(v):
    return (WORKLOADS / f"http-workload-target-{v}" / "app" / "main.py").read_text()


def _sin_version(texto):
    return re.sub(r"(?<![\d.])0\.[34]\.[0-7](?![\d.])", "X", texto)


def _codigo(texto):
    """Sin el docstring del módulo."""
    return texto.split('"""', 2)[2]


def _nuevas(vieja, nueva):
    viejas = set(_sin_version(_codigo(vieja)).splitlines())
    return [l for l in _sin_version(_codigo(nueva)).splitlines() if l not in viejas]


class Imagenes(unittest.TestCase):
    V3 = [f"0.3.{k}" for k in range(8)]
    V4 = [f"0.4.{k}" for k in range(8)]

    def test_cada_04k_es_su_03k_mas_el_mismo_enganche(self):
        """Lo que añade la 0.4.k a la 0.3.k (sin contar versiones) es lo que añade la 0.4.0."""
        base = _nuevas(_main("0.3.0"), _main("0.4.0"))
        self.assertTrue(any("await _workers.admit()" in l for l in base))
        for v3, v4 in zip(self.V3, self.V4):
            self.assertEqual(_nuevas(_main(v3), _main(v4)), base, v4)
            self.assertIn(f'VERSION = "{v4}"', _main(v4))
            self.assertEqual(len([l for l in _main(v4).splitlines() if "_workers.admit()" in l]), 1, v4)
            self.assertIn("0.3.0 + WORKER ADMISSION (`workers.py`)", _main(v4).split('"""', 2)[1], v4)

    def test_mismos_ficheros(self):
        wk = (WORKLOADS / "http-workload-target-0.4.0" / "app" / "workers.py").read_bytes()
        jr = (WORKLOADS / "http-workload-target-0.3.0" / "app" / "journal.py").read_bytes()
        for v3, v4 in zip(self.V3, self.V4):
            d3, d4 = (WORKLOADS / f"http-workload-target-{v}" for v in (v3, v4))
            self.assertEqual((d4 / "app" / "workers.py").read_bytes(), wk, v4)
            self.assertEqual((d4 / "app" / "journal.py").read_bytes(), jr, v4)
            for f in ("Dockerfile", "requirements.txt"):
                self.assertEqual((d4 / f).read_bytes(), (d3 / f).read_bytes(), (v4, f))
            self.assertEqual(sorted(x.name for x in (d4 / "app").glob("*.py")),
                             sorted({x.name for x in (d3 / "app").glob("*.py")} | {"workers.py"}), v4)
            self.assertTrue((d4 / "README.md").exists(), v4)
            self.assertFalse(list((d4 / "app").glob("__pycache__")), v4)
        escritor = WORKLOADS / "http-workload-target-0.3.5" / "app" / "store_writer.py"
        self.assertEqual((WORKLOADS / "http-workload-target-0.4.5" / "app" / "store_writer.py").read_bytes(),
                         escritor.read_bytes())

    def test_sin_palabras_delatoras(self):
        nuevo = "\n".join(_nuevas(_main("0.3.0"), _main("0.4.0"))).lower()
        codigo = (WORKLOADS / "http-workload-target-0.4.0" / "app" / "workers.py").read_text().lower()
        self.assertTrue(nuevo)
        for texto in (nuevo, codigo):
            for p in PROHIBIDO:
                self.assertIsNone(re.search(rf"\b{re.escape(p)}\b", texto), p)


if __name__ == "__main__":
    unittest.main()
