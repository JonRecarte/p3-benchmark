"""Pruebas de las averías de disco 21–25 SIN testbed (mocks y ficheros locales pequeños; 08-12-2026).

Ejecutar:  cd scenarios && /usr/bin/python3 -m unittest tests.test_disco

Las de s22 y s25 necesitan la API nueva de `_despliegue.py` (target 0.3.0 canónico, almacenamiento
temporal y pods expulsados): se saltan hasta que esté.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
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
import _disco as disco  # noqa: E402

WORKLOADS = DIR.parent / "workloads"
PROHIBIDO = ("p3", "averia", "avería", "fault", "bug", "defect", "leak", "fuga", "inject",
             "s21", "s22", "s23", "s24", "s25")

API_NUEVA = hasattr(desp, "IMAGEN_TRAZA") and hasattr(desp, "EFIMERO_PETICION_CANONICA_MI")
SIN_API_NUEVA = "necesita la API nueva de _despliegue.py (0.3.0 canónica y almacenamiento temporal)"


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s21, s23, s24, s25 = (cargar(f"s{i}") for i in (21, 23, 24, 25))
s22 = cargar("s22") if API_NUEVA else None

FONDO_SI = {"presente": True, "intentos_por_s": 120.0, "ok_por_s": 120.0, "timeouts": 0,
            "errores": 0, "source_id": "fijo"}
FONDO_NO = {**FONDO_SI, "presente": False, "intentos_por_s": 0.0}


def vol(libre_mi, dirs=None, pod="t-1", **extra):
    """Una fila de `_disco.journal_target()`."""
    return {"pod": pod, "version": "0.3.0", "volumen_mi": 256.0, "volumen_libre_mi": libre_mi,
            "dirs_mi": {"journal": 12.0, **(dirs or {})}, **extra}


def ok(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout, "")


# ============================================================
# Interfaz
# ============================================================

class Interfaz(unittest.TestCase):
    EXCEL = {21: "MOVE_WORKLOAD", 22: "ROLLBACK_RELEASE", 23: "MOVE_WORKLOAD",
             24: "ISOLATE_WORKLOAD", 25: "SET_POD_LIMITS"}

    def test_cumplen_la_interfaz_del_motor(self):
        sys.path.insert(0, str(DIR.parent))
        from motor import piezas
        ids = range(21, 26) if API_NUEVA else (21, 23, 24, 25)
        for i in ids:
            clave, m = piezas.cargar_escenario(f"s{i}")
            self.assertEqual(m.AVERIA_ID, i)
            self.assertEqual(m.GRUPO, "Disco")
            self.assertEqual(m.ACCION_HIPOTESIS, self.EXCEL[i])
            self.assertEqual(m.PERSISTENCIA, "hasta_retirada")
            self.assertEqual(m.CLUSTER, "fog")
            self.assertTrue(hasattr(m, "preparar"), f"s{i}: la demanda de fondo es su condición previa")
            self.assertEqual(m.PARAMS_POR_DEFECTO["fondo_rps"], dem.PARAMS_FONDO["tasa_rps"])

    def test_hueco_tolerado_solo_en_las_del_nodo(self):
        for m in (s23, s24):
            self.assertEqual(m.HUECO_METRICAS_TOLERADO_S, {"fog": 180})
        for m in (s21, s25) + ((s22,) if s22 else ()):
            self.assertFalse(hasattr(m, "HUECO_METRICAS_TOLERADO_S"))

    def test_preparar_lanza_el_fondo_con_la_clave_de_cada_una(self):
        for m, clave in ((s21, "s21"), (s23, "s23"), (s24, "s24"), (s25, "s25")):
            with mock.patch.object(disco, "efecto_disco", return_value={}), \
                 mock.patch.object(disco.ram, "lanzar_fondo", return_value={"pids": [1]}) as lf:
                m.preparar({"fondo_rps": 90})
            self.assertEqual(lf.call_args.args[0], clave)
            self.assertEqual(lf.call_args.args[1]["fondo_rps"], 90)


# ============================================================
# _disco.py
# ============================================================

class Disco(unittest.TestCase):
    JOURNAL = {
        "pod": "t-1", "version": "0.3.0", "data_dir": "/data",
        "volume": {"size_bytes": 256 * 2**20, "free_bytes": 3 * 2**19, "used_pct": 99.41},
        "dirs": {"journal": {"files": 3, "bytes": 10 * 2**20},
                 "snapshots": {"files": 7, "bytes": 230 * 2**20}},
        "cache_dir": {"files": 1, "bytes": 48 * 2**20},
        "journal": {"pending": 4, "broken": True, "error": "OSError: [Errno 28] No space left on device",
                    "batch_ms_p95": 12.5, "failed_records": 40, "written_records": 900},
        "cache": {"state": "ready", "bytes": 48 * 2**20, "error": None},
    }

    def test_resumen_journal(self):
        r = disco._resumen_journal(self.JOURNAL)
        self.assertEqual(r["volumen_mi"], 256.0)
        self.assertEqual(r["volumen_libre_mi"], 1.5)
        self.assertEqual(r["dirs_mi"], {"journal": 10.0, "snapshots": 230.0})
        self.assertTrue(r["registro_roto"])
        self.assertIn("No space left", r["registro_error"])
        self.assertEqual((r["registros_fallidos"], r["cache"], r["cache_mi"]), (40, "ready", 48.0))

    def test_resumen_journal_con_errores(self):
        self.assertEqual(disco._resumen_journal({"pod": "t-1", "error": "timeout"}),
                         {"pod": "t-1", "error": "timeout"})
        r = disco._resumen_journal({**self.JOURNAL, "volume": {"error": "x"},
                                    "dirs": {"error": "EIO"}})
        self.assertIsNone(r["volumen_libre_mi"])
        self.assertEqual(r["dirs_mi"], {})

    def test_journal_target_nunca_lanza(self):
        with mock.patch.object(disco.ctl, "_a_todos", side_effect=RuntimeError("sin pods")):
            self.assertIn("error", disco.journal_target()[0])

    def test_exec_target_ultima_linea_json(self):
        with mock.patch.object(disco, "pods_exec", return_value=["t-1"]), \
             mock.patch.object(disco.dem, "kubectl",
                               return_value=ok('aviso\n{"libre_mi": 0.5}\n\n')) as k:
            self.assertEqual(disco.exec_target("print(1)"), {"pod": "t-1", "libre_mi": 0.5})
        args = k.call_args.args
        self.assertEqual(args[args.index("exec") + 1], "t-1")
        self.assertEqual(args[-3:], ("python3", "-c", "print(1)"))
        self.assertEqual(args[args.index("-c") + 1], disco.CONTENEDOR)

    def test_exec_target_prueba_otro_pod_y_reintenta(self):
        malo = subprocess.CompletedProcess([], 1, "", "container not found")
        with mock.patch.object(disco, "pods_exec", return_value=["t-1", "t-2"]), \
             mock.patch.object(disco.dem, "kubectl", side_effect=[malo, ok('{"a": 1}')]):
            self.assertEqual(disco.exec_target("x"), {"pod": "t-2", "a": 1})
        with mock.patch.object(disco, "pods_exec", side_effect=[[], ["t-1"], ["t-1"]]), \
             mock.patch.object(disco.dem, "kubectl", side_effect=[ok("no json"), ok('{"b": 2}')]), \
             mock.patch.object(disco.time, "sleep"):
            self.assertEqual(disco.exec_target("x"), {"pod": "t-1", "b": 2})

    def test_exec_target_falla_tras_los_intentos(self):
        with mock.patch.object(disco, "pods_exec", return_value=[]), \
             mock.patch.object(disco.time, "sleep") as dormir:
            with self.assertRaises(RuntimeError):
                disco.exec_target("x")
        self.assertEqual(dormir.call_count, disco.EXEC_INTENTOS - 1)

    def test_consultas_de_disco_solo_de_fog(self):
        for clave, q in disco.Q_DISCO.items():
            self.assertIn('cluster="fog"', q, clave)
        self.assertEqual(disco.CLAVES_DISCO, tuple(disco.Q_DISCO))


# ============================================================
# s21 · volumen propio lleno
# ============================================================

class Averia21(unittest.TestCase):
    def test_lleno_sin_snapshots_con_sitio(self):
        self.assertTrue(s21.lleno([vol(0.4, {"snapshots": 230})]))
        self.assertFalse(s21.lleno([vol(0.4)]))                        # lleno, pero no por la avería
        self.assertFalse(s21.lleno([vol(30, {"snapshots": 200})]))
        self.assertFalse(s21.lleno([{"error": "x"}]))
        self.assertTrue(s21.sin_snapshots([vol(200)]))
        self.assertFalse(s21.sin_snapshots([vol(200, {"snapshots": 0.0})]))
        self.assertFalse(s21.sin_snapshots([{"error": "x"}]))
        self.assertFalse(s21.sin_snapshots([]))
        self.assertTrue(s21.con_sitio([vol(200), vol(64, pod="t-2")]))
        self.assertFalse(s21.con_sitio([vol(200), vol(10, pod="t-2")]))
        self.assertFalse(s21.con_sitio([{"error": "x"}]))

    def test_codigo_de_llenar_en_un_volumen_simulado(self):
        """Ejecuta CODIGO_LLENAR y CODIGO_VACIAR de verdad sobre una carpeta local, con `statvfs`
        simulado como un volumen de 40 MiB (no reserva más que eso)."""
        cap = 40 << 20
        falso = (f"import os, types\n_c = {cap}\n"
                 "def _uso(p):\n"
                 "    return sum(os.lstat(os.path.join(r, n)).st_blocks * 512\n"
                 "               for r, _, ns in os.walk(p) for n in ns)\n"
                 "os.statvfs = lambda p: types.SimpleNamespace(f_frsize=4096, f_blocks=_c // 4096,\n"
                 "                                             f_bavail=max(0, _c - _uso(p)) // 4096)\n")
        with tempfile.TemporaryDirectory() as td:
            snap = os.path.join(td, "snapshots")
            codigo = s21.CODIGO_LLENAR.format(dir=snap, data=td, libre=0)
            r = subprocess.run([sys.executable, "-I", "-c", falso + codigo], capture_output=True,
                               text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout.splitlines()[-1])
            self.assertLess(res["libre_mi"], s21.UMBRAL_LLENO_MI)
            self.assertGreaterEqual(res["ficheros"], 2)                  # 32 MiB + el resto
            nombres = sorted(os.listdir(snap))
            self.assertTrue(all(re.fullmatch(r"events-snapshot-\d{8}\.tar", n) for n in nombres))
            self.assertLess(max(os.stat(os.path.join(snap, n)).st_mtime for n in nombres),
                            time.time() - 86400)                         # de días anteriores
            r = subprocess.run([sys.executable, "-I", "-c",
                                falso + s21.CODIGO_VACIAR.format(dir=snap, data=td)],
                               capture_output=True, text=True, timeout=30)
            res = json.loads(r.stdout.splitlines()[-1])
            self.assertTrue(res["habia"])
            self.assertFalse(res["queda"])
            self.assertGreater(res["libre_mi"], 39)

    def test_inject_llena_y_comprueba(self):
        antes, despues = [vol(200)], [vol(0.3, {"snapshots": 210})]
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s21.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s21.desp, "estado", return_value={}), \
             mock.patch.object(s21.desp, "en_canonico", return_value={"ok": True}), \
             mock.patch.object(s21.disco, "journal_target", side_effect=[antes, despues]), \
             mock.patch.object(s21.disco, "efecto_disco", return_value={}), \
             mock.patch.object(s21.disco, "exec_target", return_value={"ficheros": 7}) as ex, \
             mock.patch.object(s21.time, "sleep"):
            reg = s21.inject("r", None, td)
            self.assertEqual(reg["volumen"], despues)
            self.assertIn("libre = 0;", ex.call_args.args[0])
            self.assertTrue((Path(td) / s21.FICHERO_REGISTRO).exists())

    def test_inject_no_rellena_si_ya_hay_snapshots(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s21.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s21.desp, "estado", return_value={}), \
             mock.patch.object(s21.desp, "en_canonico", return_value={"ok": True}), \
             mock.patch.object(s21.disco, "journal_target", return_value=[vol(20, {"snapshots": 9})]), \
             mock.patch.object(s21.disco, "exec_target") as ex:
            with self.assertRaises(RuntimeError):
                s21.inject("r", None, td)
        ex.assert_not_called()

    def test_activa_exige_lleno_y_fondo(self):
        for j, fondo, esperado in (([vol(0.3, {"snapshots": 210})], FONDO_SI, True),
                                   ([vol(0.3, {"snapshots": 210})], FONDO_NO, False),
                                   ([vol(120)], FONDO_SI, False)):
            with mock.patch.object(s21.disco, "journal_target", return_value=j), \
                 mock.patch.object(s21.dem.FONDO, "presencia", return_value=fondo), \
                 mock.patch.object(s21.disco, "metricas_disco", return_value={}), \
                 mock.patch.object(s21.dem, "efecto_en_target", return_value={}):
                self.assertEqual(s21.verificar_activa()["ok"], esperado)

    def test_revert_vacia_aunque_falle_parar_el_fondo(self):
        with mock.patch.object(s21.dem.FONDO, "parar", side_effect=RuntimeError("ssh")), \
             mock.patch.object(s21.disco, "exec_target",
                               return_value={"habia": True, "queda": False, "libre_mi": 240}) as ex:
            with self.assertRaises(RuntimeError):
                s21.revert()
        ex.assert_called_once()

    def test_revert_dice_si_no_pudo_vaciar(self):
        with mock.patch.object(s21.dem.FONDO, "parar", return_value=[]), \
             mock.patch.object(s21.disco, "exec_target", side_effect=RuntimeError("sin pods")):
            self.assertIn("NO SE PUDO VACIAR", s21.revert())

    def test_retirada_no_depende_del_registro(self):
        """El registro roto (lo arregla la siguiente escritura) no impide la retirada."""
        j = [vol(200, registro_roto=True)]
        with mock.patch.object(s21.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
             mock.patch.object(s21.disco, "journal_target", return_value=j), \
             mock.patch.object(s21.disco, "efecto_disco", return_value={}):
            self.assertTrue(s21.verificar_retirada()["ok"])


# ============================================================
# s22 · versión nueva que llena el volumen
# ============================================================

@unittest.skipUnless(API_NUEVA, SIN_API_NUEVA)
class Averia22(unittest.TestCase):
    def test_tmp_vacio(self):
        self.assertTrue(s22.tmp_vacio([vol(200)]))
        self.assertTrue(s22.tmp_vacio([vol(200, {"tmp": 0.0})]))
        self.assertFalse(s22.tmp_vacio([vol(20, {"tmp": 180})]))
        self.assertFalse(s22.tmp_vacio([{"error": "x"}]))
        self.assertFalse(s22.tmp_vacio([]))

    def test_inject_sube_a_la_031(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s22.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s22.desp, "estado", return_value={}), \
             mock.patch.object(s22.desp, "en_canonico", return_value={"ok": True}), \
             mock.patch.object(s22.disco, "journal_target", return_value=[vol(200)]), \
             mock.patch.object(s22.disco, "efecto_disco", return_value={}), \
             mock.patch.object(s22.desp, "desplegar",
                               return_value={"ok": True, "tardo_s": 20, "estado": {}}) as d:
            s22.inject("r", None, td)
        d.assert_called_once_with(imagen=desp.IMAGEN_TRAZA)


# ============================================================
# s23 · proceso ajeno que satura el disco
# ============================================================

class Averia23(unittest.TestCase):
    P = {"mb_s": 0, "hilos": 1, "tamano_mb": 1024, "t_max_s": 900, "fondo_rps": 120}

    def test_patrones_anclados(self):
        self.assertRegex(s23.args_proceso(self.P), s23.PATRON_PROC)
        self.assertRegex(s23.args_proceso({**self.P, "mb_s": 12.5}), s23.PATRON_PROC)
        orden_timeout = (f"timeout -k 10 900 bash -c exec -a backup-sync python3 - --target "
                         f"{s23.FICHERO} --size-mb 1024 --rate-mbs 0 --streams 1")
        self.assertRegex(orden_timeout, s23.PATRON_TIMEOUT)
        shell = f"bash -c pkill -TERM -f '{s23.PATRON_PROC}'"
        self.assertIsNone(re.search(s23.PATRON_PROC, shell))
        self.assertIsNone(re.search(s23.PATRON_TIMEOUT, shell))

    def test_lanzar_acota_el_proceso(self):
        llamadas = []
        with mock.patch.object(s23.nodo, "ssh", side_effect=lambda n, o, **k: llamadas.append(o) or ok("77\n")):
            r = s23.lanzar(self.P)
        orden = llamadas[0]
        self.assertTrue(orden.startswith("setsid nohup timeout -k 10 900 bash -c "))
        self.assertIn("exec -a backup-sync python3 - --target /var/tmp/backup-sync/stage.img", orden)
        self.assertIn("--size-mb 1024 --rate-mbs 0 --streams 1", orden)
        self.assertEqual(r["pid_lanzador"], "77")
        compile(s23.CODIGO, "backup-sync", "exec")

    def test_procesos_lee_ps_y_el_fichero(self):
        salida = (f"  4242 D    35 00:00:02  9800 {s23.args_proceso(self.P)}\n"
                  f"FICHERO {1024 << 20}\n")
        with mock.patch.object(s23.nodo, "ssh", return_value=ok(salida)):
            pr = s23.procesos()
        self.assertEqual(pr["fichero_bytes"], 1024 << 20)
        self.assertEqual(pr["procesos"][0]["pid"], 4242)
        self.assertTrue(s23.presente(pr, self.P))
        with mock.patch.object(s23.nodo, "ssh", return_value=ok("FICHERO -\n")):
            self.assertEqual(s23.procesos(), {"procesos": [], "fichero_bytes": None, "intentos": 1})
        with mock.patch.object(s23.nodo, "ssh",
                               return_value=subprocess.CompletedProcess([], 255, "", "timeout")) as ssh, \
                mock.patch.object(s23.nodo, "LECTURA_PAUSA_S", 0):
            pr = s23.procesos()
        self.assertEqual((pr["codigo"], pr["intentos"], ssh.call_count), (255, 3, 3))
        self.assertFalse(s23.presente(pr, self.P))

    def test_procesos_reintenta_y_lanzar_no(self):
        """09-12-2026: lecturas con reintentos (como s18); lanzar, matar y borrar, un intento."""
        caido = subprocess.CompletedProcess([], 255, "", "Connection timed out during banner exchange")
        salida = f"  4242 D    35 00:00:02  9800 {s23.args_proceso(self.P)}\nFICHERO 1048576\n"
        with mock.patch.object(s23.nodo, "ssh", side_effect=[caido, ok(salida)]), \
                mock.patch.object(s23.nodo, "LECTURA_PAUSA_S", 0):
            pr = s23.procesos()
        self.assertEqual(pr["intentos"], 2)
        self.assertTrue(s23.presente(pr, self.P))
        with mock.patch.object(s23.nodo, "ssh", return_value=caido) as ssh:
            with self.assertRaises(RuntimeError):
                s23.lanzar(self.P)
        self.assertEqual(ssh.call_count, 1)
        ordenes = []
        with mock.patch.object(s23.nodo, "ssh", side_effect=lambda n, o, **k: ordenes.append(o) or ok("FICHERO -\n")), \
                mock.patch.object(s23.dem.FONDO, "parar", return_value=[]):
            s23.revert()
        self.assertEqual(sum(o.startswith("pkill -TERM") for o in ordenes), 1)
        self.assertEqual(sum(f"rm -f {s23.FICHERO}" in o for o in ordenes), 1)

    def test_presente(self):
        pr = {"procesos": [{"pid": 1, "stat": "D", "args": s23.args_proceso(self.P)}]}
        self.assertTrue(s23.presente(pr, self.P))               # D = esperando al disco: vivo
        self.assertFalse(s23.presente(pr, {**self.P, "hilos": 2}))
        for st in ("T", "Z"):
            pr["procesos"][0]["stat"] = st
            self.assertFalse(s23.presente(pr, self.P))

    def test_codigo_en_local(self):
        """El agente de verdad, 2 flujos, 8 MiB, 4 MB/s, ~2 s, en una carpeta local (tmpfs no
        admite O_DIRECT: prueba la vuelta a la escritura normal)."""
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "x", "stage.img")
            p = subprocess.Popen(["nice", "-n", "19", sys.executable, "-I", "-", "--target", f,
                                  "--size-mb", "8", "--rate-mbs", "4", "--streams", "2"],
                                 stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            p.stdin.write(s23.CODIGO)
            p.stdin.close()
            time.sleep(2)
            vivo = p.poll() is None
            p.kill()
            err = p.stderr.read()
            p.stderr.close()
            p.wait(timeout=10)
            self.assertTrue(vivo, err)
            self.assertEqual(os.path.getsize(f), 8 << 20)
            self.assertEqual(err.strip(), "")

    def test_revert_mata_y_borra_y_para_el_fondo(self):
        ordenes = []
        with mock.patch.object(s23.nodo, "ssh", side_effect=lambda n, o, **k: ordenes.append(o) or ok("FICHERO -\n")), \
             mock.patch.object(s23.dem.FONDO, "parar", return_value=[3]) as parar:
            s23.revert()
        parar.assert_called_once()
        self.assertTrue(any(o.startswith("pkill -TERM") for o in ordenes))
        self.assertTrue(any(f"rm -f {s23.FICHERO}" in o for o in ordenes))

    def test_retirada_exige_sin_proceso_ni_fichero(self):
        for pr, esperado in (({"procesos": [], "fichero_bytes": None}, True),
                             ({"procesos": [], "fichero_bytes": 1 << 30}, False),
                             ({"procesos": [{"pid": 1, "stat": "S", "args": "x"}],
                               "fichero_bytes": None}, False),
                             ({"error": "ssh"}, False)):
            with mock.patch.object(s23.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
                 mock.patch.object(s23, "procesos", return_value=pr), \
                 mock.patch.object(s23.disco, "efecto_disco", return_value={}):
                self.assertEqual(s23.verificar_retirada()["ok"], esperado, pr)


# ============================================================
# s24 · batch que satura el disco
# ============================================================

class Averia24(unittest.TestCase):
    def test_manifiesto(self):
        m = s24.manifiesto(s24.PARAMS_POR_DEFECTO)
        spec = m["spec"]["template"]["spec"]
        c = spec["containers"][0]
        self.assertEqual(c["image"], "192.168.0.65:5000/telemetry-compactor:1.7.0")
        self.assertEqual(spec["volumes"], [{"name": "scratch", "emptyDir": {"sizeLimit": "2Gi"}}])
        self.assertEqual(c["volumeMounts"], [{"name": "scratch", "mountPath": "/scratch"}])
        env = {e["name"]: e["value"] for e in c["env"]}
        self.assertEqual((env["SPILL_DIR"], env["SPILL_MB"], env["ROLLUP_MB"], env["IO_LIMIT_MBS"],
                          env["SAMPLES"]), ("/scratch", "32", "768", "0", "24000"))
        self.assertEqual(env["WORKERS"], "2")
        self.assertEqual(c["resources"]["limits"]["cpu"], "1000m")
        self.assertEqual(spec["priorityClassName"], "low-priority-batch")
        self.assertEqual(m["metadata"]["name"], batch.JOB)
        texto = json.dumps(m).lower()
        for p in PROHIBIDO + ("disk", "satura", "spill-test"):
            self.assertNotIn(p, texto)

    def test_inject_crea_el_job(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s24.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s24.batch, "estado_job", return_value={"existe": False}), \
             mock.patch.object(s24.disco, "efecto_disco", return_value={}), \
             mock.patch.object(s24.batch, "kubectl", return_value=ok("created")) as k, \
             mock.patch.object(s24.batch, "esperar_job_corriendo", return_value={"ok": True}):
            s24.inject("r", None, td)
        enviado = json.loads(k.call_args.kwargs["entrada"])
        self.assertEqual(enviado["spec"]["template"]["spec"]["volumes"][0]["name"], "scratch")

    def test_revert_para_el_fondo_aunque_falle_el_borrado(self):
        with mock.patch.object(s24.batch, "borrar_job", side_effect=RuntimeError("timeout")), \
             mock.patch.object(s24.dem.FONDO, "parar", return_value=[3]) as parar:
            with self.assertRaises(RuntimeError):
                s24.revert()
        parar.assert_called_once()


# ============================================================
# s25 · límite de almacenamiento temporal bajo
# ============================================================

@unittest.skipUnless(API_NUEVA, SIN_API_NUEVA)
class Averia25(unittest.TestCase):
    def test_peticion_no_supera_el_limite(self):
        self.assertEqual(s25._efimero({"efimero_limite_mi": 32}),
                         {"efimero_limite_mi": 32, "efimero_peticion_mi": 32})
        self.assertEqual(s25._efimero({"efimero_limite_mi": 512}),
                         {"efimero_limite_mi": 512,
                          "efimero_peticion_mi": desp.EFIMERO_PETICION_CANONICA_MI})

    def test_revert_restaura_y_borra_expulsados_aunque_falle_el_fondo(self):
        with mock.patch.object(s25.dem.FONDO, "parar", side_effect=RuntimeError("x")), \
             mock.patch.object(s25.desp, "restaurar", return_value={"ok": True, "cambio": True}) as r, \
             mock.patch.object(s25.desp, "borrar_expulsados", return_value={"borrados": ["a"]}) as b:
            with self.assertRaises(RuntimeError):
                s25.revert()
        r.assert_called_once()
        b.assert_called_once()

    def test_retirada_exige_sin_expulsados(self):
        for ex, esperado in (([], True), ([{"pod": "t-9", "motivo": "Evicted"}], False)):
            with mock.patch.object(s25.dem.FONDO, "esperar_ausencia", return_value={"ok": True}), \
                 mock.patch.object(s25.desp, "estado", return_value={"pods": []}), \
                 mock.patch.object(s25.desp, "en_canonico",
                                   return_value={"ok": True, "pods_viejos_borrandose": 0}), \
                 mock.patch.object(s25.desp, "expulsados", return_value=ex), \
                 mock.patch.object(s25.disco, "efecto_disco", return_value={}):
                self.assertEqual(s25.verificar_retirada()["ok"], esperado)


# ============================================================
# _despliegue.py: plantilla canónica 0.3.0 (volumen propio y almacenamiento temporal)
# ============================================================

CANON = {"mem_limite_mi": 80, "mem_peticion_mi": 64, "efimero_limite_mi": 256,
         "efimero_peticion_mi": 64, "datos": True,
         "liveness_ruta": "/health", "readiness_ruta": "/ready", "node_selector": {}}     # sondas y sin nodeSelector (09-12-2026)


def pod_t(nombre="t-1", fase="Running", **kw):
    return {"pod": nombre, "fase": fase, "listo": fase == "Running", "borrandose": False,
            "reinicios": 0, "imagen": desp.IMAGEN_SANA, "cpu_limite_m": 320, **CANON, **kw}


def estado_t(pods=None, **k):
    base = {"imagen": desp.IMAGEN_SANA, "cpu_limite_m": 320, **CANON, "generation": 7,
            "observada": 7, "replicas": 1, "actualizadas": 1, "listas": 1, "disponibles": 1}
    return {"karmada": {**base, **k}, "fog": {**base, **k, "revision": "9"},
            "pods": [pod_t(**k)] if pods is None else pods}


@unittest.skipUnless(API_NUEVA, SIN_API_NUEVA)
class DespliegueDisco(unittest.TestCase):
    DEP = {"spec": {"template": {"spec": {
        "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": "http-workload-target-data"}}],
        "containers": [{"name": desp.CONTENEDOR, "image": "x",
                        "volumeMounts": [{"name": "data", "mountPath": "/data"}],
                        "livenessProbe": {"httpGet": {"path": "/health", "port": 8080}},
                        "readinessProbe": {"httpGet": {"path": "/ready", "port": 8080}},
                        "resources": {"limits": {"cpu": "320m", "memory": "80Mi",
                                                 "ephemeral-storage": "256Mi"},
                                      "requests": {"cpu": "50m", "memory": "64Mi",
                                                   "ephemeral-storage": "64Mi"}}}]}}}}

    def test_plantilla_lee_volumen_y_efimero(self):
        self.assertEqual(desp._plantilla(self.DEP), {"imagen": "x", "cpu_limite_m": 320, **CANON})

    def test_plantilla_sin_el_pvc_no_cuenta_como_datos(self):
        dep = json.loads(json.dumps(self.DEP))
        dep["spec"]["template"]["spec"]["volumes"][0] = {"name": "data", "emptyDir": {}}
        self.assertFalse(desp._plantilla(dep)["datos"])

    def test_canonico_exige_volumen_y_efimero(self):
        self.assertTrue(desp.en_canonico(estado_t())["ok"])
        self.assertFalse(desp.en_canonico(estado_t(datos=False))["en_vigor"])
        self.assertFalse(desp.en_canonico(estado_t(efimero_limite_mi=32))["en_vigor"])

    def test_expulsados_no_cuentan_como_vivos(self):
        viejo = pod_t("t-0", fase="Failed", motivo="Evicted", efimero_limite_mi=32,
                      mensaje="Pod ephemeral local storage usage exceeds the total limit")
        limpio = pod_t("t-2", fase="Succeeded", efimero_limite_mi=32)    # salió con código 0
        e = estado_t(pods=[viejo, pod_t("t-1"), limpio])
        c = desp.en_canonico(e)
        self.assertTrue(c["ok"])
        self.assertEqual(c["pods_terminados"], 2)
        self.assertEqual([x["pod"] for x in desp.expulsados(e)], ["t-0", "t-2"])
        self.assertEqual(desp.expulsados(estado_t()), [])

    def test_parche_del_volumen_y_del_efimero(self):
        llamadas = []
        with mock.patch.object(desp, "_kubectl", side_effect=lambda *a, **k: llamadas.append(a) or ok()):
            desp.parchear(efimero_limite_mi=32, efimero_peticion_mi=32)
            desp.parchear(datos=True)
        p1 = json.loads(llamadas[0][llamadas[0].index("-p") + 1])["spec"]["template"]["spec"]
        self.assertEqual(p1, {"containers": [{"name": desp.CONTENEDOR, "resources": {
            "limits": {"ephemeral-storage": "32Mi"}, "requests": {"ephemeral-storage": "32Mi"}}}]})
        p2 = json.loads(llamadas[1][llamadas[1].index("-p") + 1])["spec"]["template"]["spec"]
        self.assertEqual(p2["volumes"], [{"name": "data",
                                          "persistentVolumeClaim": {"claimName": "http-workload-target-data"}}])
        self.assertEqual(p2["containers"][0]["volumeMounts"], [{"name": "data", "mountPath": "/data"}])

    def test_restaurar_pone_la_plantilla_entera(self):
        with mock.patch.object(desp, "estado", return_value=estado_t(efimero_limite_mi=32)), \
             mock.patch.object(desp, "parchear", return_value={}) as parche, \
             mock.patch.object(desp, "esperar", return_value={"ok": True, "tardo_s": 1}):
            desp.restaurar()
        parche.assert_called_once_with(**desp.CANONICO)
        self.assertTrue(desp.CANONICO["datos"])

    def test_desplegar_conserva_volumen_y_efimero(self):
        with mock.patch.object(desp, "estado", return_value=estado_t()), \
             mock.patch.object(desp, "parchear", return_value={}), \
             mock.patch.object(desp, "esperar", return_value={"ok": True}) as esp:
            r = desp.desplegar(imagen=desp.IMAGEN_TRAZA)
        self.assertEqual(r["destino"], {"imagen": desp.IMAGEN_TRAZA, "cpu_limite_m": 320, **CANON})
        self.assertTrue(esp.call_args.kwargs["datos"])

    def test_historial_exige_la_024_con_la_plantilla_canonica(self):
        rev = lambda n, img, **k: {"revision": n, "imagen": img, "cpu_limite_m": 320, **CANON, **k}
        self.assertTrue(desp.historial_ok([rev(9, desp.IMAGEN_SANA),
                                           rev(8, desp.IMAGEN_ANTERIOR)])["ok"])
        self.assertFalse(desp.historial_ok([rev(9, desp.IMAGEN_SANA),
                                            rev(8, desp.IMAGEN_ANTERIOR, datos=False)])["ok"])

    def test_borrar_expulsados(self):
        pods = [pod_t("t-0", fase="Failed", motivo="Evicted"), pod_t("t-1"),
                pod_t("t-2", fase="Succeeded")]
        with mock.patch.object(desp, "pods_target", return_value=pods), \
             mock.patch.object(desp, "_kubectl", return_value=ok()) as k:
            self.assertEqual(desp.borrar_expulsados(), {"borrados": ["t-0", "t-2"]})
        self.assertIn("t-0", k.call_args.args)
        self.assertIn("t-2", k.call_args.args)
        self.assertNotIn("t-1", k.call_args.args)
        with mock.patch.object(desp, "pods_target", return_value=[pod_t()]), \
             mock.patch.object(desp, "_kubectl") as k:
            self.assertEqual(desp.borrar_expulsados(), {"borrados": []})
        k.assert_not_called()
        with mock.patch.object(desp, "pods_target", side_effect=RuntimeError("tls")):
            self.assertIn("error", desp.borrar_expulsados())

    def test_reiniciar_no_toca_los_expulsados(self):
        pods = [pod_t("t-0", fase="Failed"), pod_t("t-1")]
        fin = {"ok": True, "tardo_s": 5, "estado": {"pods": [pod_t("t-2")]}}
        with mock.patch.object(desp, "pods_target", return_value=pods), \
             mock.patch.object(desp, "_kubectl", return_value=ok()) as k, \
             mock.patch.object(desp, "esperar", return_value=fin), \
             mock.patch.object(desp.time, "sleep"):
            r = desp.reiniciar_pods()
        self.assertEqual(r["borrados"], ["t-1"])
        self.assertNotIn("t-0", k.call_args.args)


# ============================================================
# Imágenes nuevas (código; ningún README entra en la imagen)
# ============================================================

class Imagenes(unittest.TestCase):
    VERSIONES = ("0.3.0", "0.3.1", "0.3.2", "0.3.3")

    def _main(self, v):
        return (WORKLOADS / f"http-workload-target-{v}" / "app" / "main.py").read_text()

    def test_el_registro_es_el_mismo_en_las_cuatro(self):
        base = (WORKLOADS / "http-workload-target-0.3.0" / "app" / "journal.py").read_bytes()
        for v in self.VERSIONES[1:]:
            self.assertEqual((WORKLOADS / f"http-workload-target-{v}" / "app" / "journal.py").read_bytes(),
                             base, v)

    def test_version_declarada(self):
        for v in self.VERSIONES:
            self.assertIn(f'VERSION = "{v}"', self._main(v))

    def test_solo_copian_app(self):
        for d in ([f"http-workload-target-{v}" for v in self.VERSIONES]
                  + ["telemetry-compactor-1.6.0", "telemetry-compactor-1.7.0"]):
            df = (WORKLOADS / d / "Dockerfile").read_text()
            copias = [l.split()[1] for l in df.splitlines() if l.startswith("COPY")]
            self.assertTrue(all(c in ("app", "requirements.txt", "app/") for c in copias), (d, copias))

    def test_031_traza_sin_palabras_delatoras(self):
        nueva = self._main("0.3.1")
        self.assertIn("TRACE_WINDOW", nueva)
        _sin_palabras_delatoras(self, self._main("0.3.0"), nueva)

    def test_032_y_033_portan_los_defectos_de_la_025_y_026(self):
        fuga = self._main("0.3.2")
        self.assertIn('"expires_at": time.time() + IDEMPOTENCY_TTL_SECONDS', fuga)
        self.assertIn("now = time.monotonic()", fuga)
        self.assertIn("DEDUP_SWEEP_EVERY.microseconds", self._main("0.3.3"))
        for v in ("0.3.2", "0.3.3"):
            _sin_palabras_delatoras(self, self._main("0.3.0"), self._main(v))

    def test_spill_del_compactor(self):
        spec = importlib.util.spec_from_file_location(
            "compactor160", WORKLOADS / "telemetry-compactor-1.6.0" / "app" / "compactor.py")
        comp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(comp)
        with tempfile.TemporaryDirectory() as td:
            s = comp.Spill(td, 0, 2 << 20, 0)
            for _ in range(10):
                s.add(os.urandom(300_000) + b"x")                       # tamaños no alineados
            s.close()
            self.assertGreaterEqual(s.merges, 1)
            self.assertLessEqual(os.path.getsize(s.spill_path), (2 << 20) + comp.IO_CHUNK)
            self.assertGreater(os.path.getsize(s.rollup_path), 0)
            self.assertGreater(s.io_bytes, 3_000_000)                   # volcado + fusiones

    def test_compactor_170_reescribe_el_rollup(self):
        spec = importlib.util.spec_from_file_location(
            "compactor170", WORKLOADS / "telemetry-compactor-1.7.0" / "app" / "compactor.py")
        comp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(comp)
        self.assertEqual(comp.VERSION, "1.7.0")
        with tempfile.TemporaryDirectory() as td:
            s = comp.Spill(td, 0, 2 << 20, 0, 8 << 20)
            datos = 0
            for _ in range(60):
                raw = os.urandom(300_000) + b"x"                       # tamaños no alineados
                s.add(raw)
                datos += len(raw)
            s.close()
            self.assertGreaterEqual(s.merges, 5)
            self.assertGreaterEqual(s.sealed, 1)
            self.assertFalse(os.path.exists(s.rollup_path + ".next"))
            self.assertGreater(s.io_bytes, 5 * datos)                  # amplificación de la fusión
            ficheros = sum(os.path.getsize(os.path.join(td, f)) for f in os.listdir(td))
            self.assertLess(ficheros, 2 * ((8 << 20) + (2 << 20)))
        texto = (WORKLOADS / "telemetry-compactor-1.7.0" / "app" / "compactor.py").read_text().lower()
        for p in PROHIBIDO + ("satura", "fallo"):
            self.assertIsNone(re.search(rf"\b{re.escape(p)}\b", texto), p)


def _sin_palabras_delatoras(tc, sana: str, nueva: str):
    """El código que añade una versión (sin el docstring del módulo) no delata la avería."""
    viejas = set(sana.splitlines())
    nuevo = [l for l in nueva.split('"""', 2)[2].splitlines() if l not in viejas]
    tc.assertTrue(nuevo)
    texto = "\n".join(nuevo).lower()
    for p in PROHIBIDO:
        tc.assertIsNone(re.search(rf"\b{re.escape(p)}\b", texto), p)


if __name__ == "__main__":
    unittest.main()
