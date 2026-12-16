#!/usr/bin/env python3
"""Pruebas SIN testbed de las averías 43–49 (grupo «Red», 11-12-2026): `_red.py` y s43–s49.

SSH, kubectl y Prometheus simulados. La cola (`_red.Cola`) y el corte en cualquier nodo
(`_red.CorteNodo`) se ejecutan DE VERDAD en local, con un `tc` y un `iptables` falsos (guardan su
estado en un JSON) y una carpeta de tarjetas de red falsa: dead-man con setsid, búsqueda con
pgrep, quitar idempotente, solo la cola propia."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

DIR = Path(__file__).resolve().parent.parent
RAIZ = DIR.parent
sys.path.insert(0, str(DIR))
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(DIR / "tests"))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _infra as infra  # noqa: E402
import _nodo as nodo  # noqa: E402
import _red as red  # noqa: E402
from motor import run_libre  # noqa: E402
from test_infra import IPTABLES_FALSO  # noqa: E402


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s43, s44, s45, s46, s47, s48, s49 = (cargar(f"s{i}") for i in range(43, 50))
TODAS = (s43, s44, s45, s46, s47, s48, s49)

TC_FALSO = r'''#!/usr/bin/env python3
import json, os, sys
ruta = os.environ["FAKE_TC_STATE"]
try:
    st = json.load(open(ruta))
except Exception:
    st = {}
a = sys.argv[1:]
fallos = os.environ.get("FAKE_TC_FALLOS")        # fichero con las llamadas que aún fallan
quedan = int(open(fallos).read() or 0) if fallos and os.path.exists(fallos) else 0
if quedan:
    open(fallos, "w").write(str(quedan - 1)); sys.exit(2)
falla = os.environ.get("FAKE_TC_FALLA")
if falla and falla in " ".join(a):
    sys.exit(2)
obj, op = a[0], a[1]
dev = a[a.index("dev") + 1]
d = st.setdefault(dev, {"root": {"tipo": "pfifo_fast", "handle": "0", "resto": "bands 3"},
                        "hijos": [], "clases": [], "filtros": []})
if obj == "qdisc" and op == "show":
    r = d["root"]
    print(f"qdisc {r['tipo']} {r['handle']}: root refcnt 2 {r['resto']}")
    for h in d["hijos"]:
        print(f"qdisc {h}")
elif obj == "qdisc" and op == "replace" and "root" in a:
    if "handle" in a:
        i = a.index("handle")
        h, tipo, resto = a[i + 1].rstrip(":"), a[i + 2], " ".join(a[i + 3:])
    else:
        i = a.index("root")
        h, tipo, resto = "8001", a[i + 1], " ".join(a[i + 2:])
    d.update(root={"tipo": tipo, "handle": h, "resto": resto}, hijos=[], clases=[], filtros=[])
elif obj == "qdisc" and op == "add":
    if d["root"]["tipo"] != "htb":
        sys.exit(2)
    d["hijos"].append(" ".join(a[a.index("handle") + 1:]))
elif obj == "class":
    d["clases"].append(" ".join(a[2:]))
elif obj == "filter":
    d["filtros"].append(" ".join(a[2:]))
else:
    sys.exit(1)
json.dump(st, open(ruta, "w"))
'''


class Reloj:
    """Reloj falso: `sleep` avanza el tiempo y cada lectura avanza 10 ms (ningún bucle con plazo
    se queda girando en tiempo real)."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        self.t += 0.01
        return self.t

    def sleep(self, s):
        self.t += max(float(s), 0.001)

    def parches(self):
        return [mock.patch("time.sleep", side_effect=self.sleep),
                mock.patch("time.monotonic", side_effect=self.monotonic)]


# ============================================================
# Interfaz y contrato
# ============================================================

class Interfaz(unittest.TestCase):
    def test_constantes_del_excel(self):
        esperado = {
            s43: (43, "Red del nodo del target degradada", ["Latencia"], "MOVE_WORKLOAD",
                  "hasta_retirada"),
            s44: (44, "Degradación de red transitoria", ["Latencia"], "NO_ACTION", "transitoria"),
            s45: (45, "Túnel cortado entre client y target, con sitio común posible", ["QoS"],
                  "MOVE_WORKLOAD", "hasta_retirada"),
            s46: (46, "Túnel cortado sin sitio común posible", ["QoS"], "ALERT_ONLY",
                  "hasta_retirada"),
            s47: (47, "Descubrimiento de servicios roto", ["QoS"], "ALERT_ONLY", "hasta_retirada"),
            s48: (48, "Un movimiento anterior llevó el servicio a un sitio peor", ["Latencia"],
                  "ROLLBACK_PLACEMENT", "hasta_retirada"),
            s49: (49, "Un workload no crítico satura el enlace entre sitios", ["Latencia"],
                  "ISOLATE_WORKLOAD (culpable)", "hasta_retirada"),
        }
        for m, (i, nombre, pilar, accion, pers) in esperado.items():
            self.assertEqual((m.AVERIA_ID, m.NOMBRE, m.GRUPO, m.PILAR, m.ACCION_HIPOTESIS,
                              m.PERSISTENCIA), (i, nombre, "Red", pilar, accion, pers))
            for f in ("inject", "verificar_activa", "revert", "verificar_retirada", "lectura"):
                self.assertTrue(callable(getattr(m, f)), (i, f))
            self.assertEqual(m.SONDA, dem.SONDA)
            self.assertEqual(m.CLUSTER, "fog")
            self.assertEqual(m.T_MAX_SEGURIDAD_S, 900)
            self.assertFalse(hasattr(m, "SCRAPES_CORTADOS"), i)
            self.assertFalse(hasattr(m, "HUECO_METRICAS_TOLERADO_S"), i)

    def test_sin_fondo_salvo_48_opcional(self):
        for m in (s43, s44, s45, s46, s47, s49):
            self.assertNotIn("fondo_rps", m.PARAMS_POR_DEFECTO)
        self.assertEqual(s48.PARAMS_POR_DEFECTO["fondo_rps"], 0)
        # solo 48 (fondo opcional) y 49 (enlace y almacén) tienen condición previa
        self.assertEqual({m.AVERIA_ID for m in TODAS if hasattr(m, "preparar")}, {48, 49})

    def test_el_motor_las_carga(self):
        from motor import piezas
        for m in TODAS:
            clave, x = piezas.cargar_escenario(f"s{m.AVERIA_ID}")
            self.assertEqual(x.AVERIA_ID, m.AVERIA_ID)

    def test_parametros(self):
        self.assertEqual(s43._params(None), {"retardo_ms": 150, "variacion_ms": 20,
                                             "perdida_pct": 0})
        for mal in ({"retardo_ms": 0}, {"retardo_ms": 5000}, {"variacion_ms": 200},
                    {"perdida_pct": 60}, {"fondo_rps": 100}):
            with self.assertRaises(ValueError, msg=mal):
                s43._params(mal)
        self.assertEqual(s44.duracion_s(), 90.0)
        self.assertEqual(s44.DURACIONES_BARRIDO, (30, 90, 240))
        for d in s44.DURACIONES_BARRIDO:
            self.assertEqual(s44.duracion_s({"duracion_s": d}), float(d))
        for mal in (10, 29, 900, 2000):
            with self.assertRaises(ValueError):
                s44.duracion_s({"duracion_s": mal})
        for m in (s45, s46, s47):
            with self.assertRaises(ValueError):
                m._params({"x": 1})
        self.assertEqual(s48._params(None), {"destino": "cloud", "retardo_ms": 100.0,
                                             "fondo_rps": 0.0})
        self.assertEqual(s48._params({"destino": "edge", "retardo_ms": 0})["retardo_ms"], 0.0)
        for mal in ({"destino": "fog"}, {"destino": "management"}, {"fondo_rps": 500},
                    {"retardo_ms": 5000}, {"retardo_ms": -1}, {"variacion_ms": 10}):
            with self.assertRaises(ValueError, msg=mal):
                s48._params(mal)
        self.assertEqual(s49._params(None), {"enlace_mbit": 30.0, "cola_ms": 300.0})
        for mal in ({"enlace_mbit": 0}, {"cola_ms": 5000}, {"tasa": 3}):
            with self.assertRaises(ValueError, msg=mal):
                s49._params(mal)

    def test_deadman_mas_largo_que_el_run(self):
        for m in (s43, s45, s46, s48):
            self.assertGreater(m.PLAZO_DEADMAN_S, m.T_MAX_SEGURIDAD_S)
        # 49: la cola se pone en preparar(), antes del portón y de la línea base
        self.assertGreaterEqual(s49.PLAZO_DEADMAN_S, 2 * s49.T_MAX_SEGURIDAD_S)

    def test_handles_distintos(self):
        self.assertEqual(len({s43.HANDLE, s48.HANDLE, s49.HANDLE}), 3)

    def test_43_y_44_comparten_cola_y_45_y_46_corte(self):
        self.assertEqual((s44.duracion_s(), s43.HANDLE, s43.MARCA), (90.0, "4b3",
                                                                    "p3-restaurar-cola-fog"))
        c45, c46 = s45.corte(s45.CORTADOS), s45.corte(s46.CORTADOS)
        self.assertEqual((c45.nombre, c45.marca, c45.nodo), (c46.nombre, c46.marca, c46.nodo))
        self.assertEqual(c45.nodo, "edge")

    def test_marcas_distintas_sin_prefijos_comunes(self):
        marcas = [s43.MARCA, s45.MARCA, s48.MARCA, s49.MARCA, "p3-restaurar-red",
                  "p3-recoger-metricas"]
        for a in marcas:
            for b in marcas:
                if a != b:
                    self.assertFalse(b.startswith(a), (a, b))


class Contrato(unittest.TestCase):
    """Lo que el motor exigirá en t030, t120 y t300 (`run_libre.estado_esperado`)."""

    def test_44_transitoria(self):
        op = SimpleNamespace(margen_transitoria_s=run_libre.MARGEN_TRANSITORIA_S)
        casos = {30: [None, False, False], 90: [True, False, False], 240: [True, True, False]}
        for d, esperado in casos.items():
            got = [run_libre.estado_esperado(s44, op, t, float(d), 3.0) for t in (30.5, 120, 300)]
            self.assertEqual(got, esperado, d)

    def test_las_demas_activas_siempre(self):
        for m in (s43, s45, s46, s47, s48, s49):
            self.assertTrue(run_libre.estado_esperado(m, None, 300, None))


# ============================================================
# La cola, ejecutada de verdad en local
# ============================================================

class _Local(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        t = Path(self.td.name)
        (t / "bin").mkdir()
        for nombre, texto in (("tc", TC_FALSO), ("iptables", IPTABLES_FALSO)):
            f = t / "bin" / nombre
            f.write_text(texto)
            f.chmod(0o755)
        self.tc = str(t / "bin" / "tc")
        self.estado_tc = t / "tc.json"
        self.net = t / "net"
        for nombre, fisica in (("eth9", True), ("eth8", True), ("lo", False), ("cni0", False)):
            (self.net / nombre).mkdir(parents=True)
            if fisica:
                (self.net / nombre / "device").write_text("")
        self.env = {**os.environ, "PATH": f"{t / 'bin'}:{os.environ['PATH']}",
                    "FAKE_TC_STATE": str(self.estado_tc),
                    "FAKE_IPT_STATE": str(t / "ipt.json")}
        self.marca = f"p3-prueba-cola-{os.getpid()}"
        self.nodos = []
        self.p = [mock.patch.object(nodo, "sudo", side_effect=self._sudo_local),
                  mock.patch.object(nodo, "leer", side_effect=self._leer_local)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        # el grupo entero (sh del dead-man + su sleep), como hace `quitar` en el nodo
        for pid in self.deadman(f"[{self.marca[0]}]{self.marca[1:]}"):
            try:
                os.killpg(pid, 15)
            except ProcessLookupError:
                pass
        self.td.cleanup()

    def _sudo_local(self, n, script, timeout=30):
        self.nodos.append(("sudo", n))
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True,
                              timeout=timeout, env=self.env)

    def _leer_local(self, n, orden, timeout=30, codigos_ok=(0,), intentos=3):
        self.nodos.append(("leer", n))
        return subprocess.run(["sh", "-c", orden], capture_output=True, text=True,
                              timeout=timeout, env=self.env), 1

    def leer_tc(self):
        return json.loads(self.estado_tc.read_text()) if self.estado_tc.exists() else {}

    def deadman(self, patron):
        out = subprocess.run(["pgrep", "-f", patron], capture_output=True, text=True).stdout
        return [int(x) for x in out.split()]

    @staticmethod
    def vivo(pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().split(") ")[1][0] != "Z"
        except (FileNotFoundError, IndexError):
            return False

    def esperar_sin_deadman(self, patron, n=100):
        for _ in range(n):
            if not self.deadman(patron):
                return
            time.sleep(0.1)


class Cola(_Local):
    def cola(self, **kw):
        c = red.netem("fog", "4b3", self.marca, 150, 20, **kw)
        c.tc, c.dir_net = self.tc, str(self.net)
        return c

    def test_poner_estado_quitar(self):
        c = self.cola()
        r = c.poner(60)
        self.assertEqual(r["codigo"], 0, r)
        self.assertEqual(sorted(r["tarjetas"]), ["eth8", "eth9"])
        self.assertEqual(self.deadman(c.patron()), [r["deadman"]])
        st = self.leer_tc()
        self.assertEqual(set(st), {"eth8", "eth9"})          # ni lo ni cni0
        for t in ("eth8", "eth9"):
            self.assertEqual((st[t]["root"]["tipo"], st[t]["root"]["handle"]), ("netem", "4b3"))
            self.assertIn("delay 150ms 20ms", st[t]["root"]["resto"])
        e = c.estado()
        self.assertTrue(e["ok"] and e["activo"])
        self.assertFalse(e["ausente"] or e["canonica"])
        self.assertEqual(e["tarjetas"]["eth9"]["tipo"], "netem")
        hijos = subprocess.run(["pgrep", "-P", str(r["deadman"])], capture_output=True,
                               text=True).stdout.split()
        self.assertTrue(hijos)                                      # su sleep
        self.assertEqual(c.quitar(), {"ok": True, "intentos": 1})
        self.esperar_sin_deadman(c.patron())
        for _ in range(50):
            if not any(self.vivo(h) for h in hijos):
                break
            time.sleep(0.1)
        self.assertFalse(any(self.vivo(h) for h in hijos))         # quitar mata el grupo entero
        st = self.leer_tc()
        for t in ("eth8", "eth9"):
            self.assertEqual(st[t]["root"]["tipo"], "pfifo_fast")   # no el fq_codel del kernel
        e = c.estado()
        self.assertTrue(e["ausente"] and e["canonica"])
        self.assertFalse(e["activo"])
        self.assertTrue(c.quitar()["ok"])                          # idempotente
        # el estado no necesita root: va por leer(), y en el nodo de la cola
        self.assertIn(("leer", "fog"), self.nodos)
        self.assertTrue(all(n == "fog" for _, n in self.nodos))

    def test_quitar_no_toca_una_cola_ajena(self):
        c = self.cola()
        subprocess.run([self.tc, "qdisc", "replace", "dev", "eth9", "root", "handle", "77:",
                        "netem", "delay", "5ms"], env=self.env, check=True)
        c.quitar()
        st = self.leer_tc()
        self.assertEqual((st["eth9"]["root"]["tipo"], st["eth9"]["root"]["handle"]),
                         ("netem", "77"))
        e = c.estado()
        self.assertTrue(e["ausente"])
        self.assertFalse(e["canonica"])

    def test_el_deadman_quita_la_cola_solo(self):
        c = self.cola()
        r = self._sudo_local("fog", c.script_poner(30).replace("sleep 30;", "sleep 2;"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.leer_tc()["eth8"]["root"]["tipo"], "netem")
        self.esperar_sin_deadman(c.patron())
        st = self.leer_tc()
        self.assertEqual({st[t]["root"]["tipo"] for t in ("eth8", "eth9")}, {"pfifo_fast"})

    def test_el_deadman_insiste_si_tc_falla(self):
        c = self.cola()
        fallos = Path(self.td.name) / "fallos"
        self.env["FAKE_TC_FALLOS"] = str(fallos)
        r = self._sudo_local("fog", c.script_poner(30).replace("sleep 30;", "sleep 2;")
                             .replace(f"sleep {infra.REINTENTO_DEADMAN_S};", "sleep 1;"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        fallos.write_text("5")                  # la primera pasada entera falla
        self.esperar_sin_deadman(c.patron(), 200)
        self.assertEqual(self.deadman(c.patron()), [])
        self.assertEqual({v["root"]["tipo"] for v in self.leer_tc().values()}, {"pfifo_fast"})

    def test_quitar_no_mata_el_deadman_si_la_cola_sigue(self):
        c = self.cola()
        r = c.poner(60)
        self.env["FAKE_TC_FALLA"] = f"root {red.QDISC_CANONICA}"
        with mock.patch.object(infra.time, "sleep"):
            q = c.quitar()
        self.assertFalse(q["ok"])
        self.assertEqual(q["codigo"], 7)
        self.assertEqual(self.deadman(c.patron()), [r["deadman"]])
        self.env.pop("FAKE_TC_FALLA")
        self.assertTrue(c.quitar()["ok"])

    def test_poner_dos_veces_un_solo_deadman(self):
        c = self.cola()
        c.poner(60)
        r = c.poner(60)
        self.assertEqual(self.deadman(c.patron()), [r["deadman"]])

    def test_si_tc_falla_deshace_todo(self):
        self.env["FAKE_TC_FALLA"] = "dev eth9 root handle"
        c = self.cola()
        with self.assertRaises(RuntimeError):
            c.poner(60)
        self.env.pop("FAKE_TC_FALLA")
        self.esperar_sin_deadman(c.patron(), 20)
        self.assertEqual(self.deadman(c.patron()), [])
        self.assertEqual({v["root"]["tipo"] for v in self.leer_tc().values()}, {"pfifo_fast"})

    def test_sin_tarjetas_fisicas_no_pone(self):
        c = self.cola()
        vacio = Path(self.td.name) / "vacio"
        vacio.mkdir()
        c.dir_net = str(vacio)
        with self.assertRaises(RuntimeError):
            c.poner(60)
        self.assertEqual(self.deadman(c.patron()), [])

    def test_matar_grupos_sin_doble_guion(self):
        # dash (el sh de los nodos) no admite `kill --`: «Illegal number: -»
        for x in (self.cola().script_quitar(),
                  red.CorteNodo("edge", "P3-X", ["-i IF -j DROP"], None, "p3-x-y").script_quitar()):
            self.assertIn("kill -TERM -$p", x)
            self.assertNotIn("kill -TERM --", x)

    def test_la_marca_entera_no_va_en_los_scripts(self):
        c = self.cola()
        for s in (c.script_poner(60), c.script_quitar(), c.script_estado()):
            self.assertNotIn(self.marca, s)

    def test_htb_del_enlace(self):
        c = red.enlace_limitado("cloud", "4b9", self.marca, ("192.168.0.67", "192.168.1.12"),
                                30, 300)
        c.tc, c.dir_net = self.tc, str(self.net)
        c.poner(60)
        st = self.leer_tc()["eth9"]
        self.assertEqual((st["root"]["tipo"], st["root"]["handle"]), ("htb", "4b9"))
        self.assertIn("default 30", st["root"]["resto"])
        self.assertEqual(len(st["clases"]), 2)
        self.assertIn("rate 30mbit ceil 30mbit", st["clases"][0])
        self.assertEqual(st["hijos"], ["4ba: bfifo limit 1125000"])   # 300 ms a 30 Mbit/s
        self.assertEqual(st["filtros"], [
            "dev eth9 parent 4b9: protocol ip prio 1 u32 match ip dst 192.168.0.67/32 flowid 4b9:10",
            "dev eth9 parent 4b9: protocol ip prio 1 u32 match ip dst 192.168.1.12/32 flowid 4b9:10"])
        self.assertTrue(c.estado()["activo"])
        c.quitar()
        self.assertEqual(self.leer_tc()["eth9"]["root"]["tipo"], "pfifo_fast")

    def test_validaciones(self):
        for mal in (dict(handle="0"), dict(handle="xyz"), dict(tipo="pfifo_fast"),
                    dict(marca="X"), dict(ordenes=[]),
                    dict(ordenes=["qdisc replace dev eth0 root handle 4b3: netem"]),
                    dict(ordenes=["qdisc replace dev IF root handle 4b3: netem; rm -rf /"]),
                    dict(ordenes=["qdisc replace dev IF root handle 99: netem delay 1ms"])):
            kw = {"nodo_": "fog", "handle": "4b3", "tipo": "netem",
                  "ordenes": ["qdisc replace dev IF root handle 4b3: netem delay 1ms"],
                  "marca": "p3-x-y", **mal}
            with self.assertRaises(ValueError, msg=mal):
                red.Cola(**kw)
        with self.assertRaises(ValueError):
            red.Cola("management", "4b3", "netem",
                     ["qdisc replace dev IF root handle 4b3: netem delay 1ms"], "p3-x-y")
        with self.assertRaises(ValueError):
            self.cola().script_poner(10)
        for mal in ((0, 0, 0), (100, 200, 0), (100, 0, 80)):
            with self.assertRaises(ValueError, msg=mal):
                red.netem("fog", "4b3", "p3-x-y", *mal)
        for mal in ((0, 300), (30, 5), (30, 5000)):
            with self.assertRaises(ValueError, msg=mal):
                red.enlace_limitado("cloud", "4b9", "p3-x-y", ("1.2.3.4",), *mal)
        with self.assertRaises(ValueError):
            red.enlace_limitado("cloud", "4b9", "p3-x-y", ("1.2.3.4; x",), 30, 300)

    def test_netem_con_perdida(self):
        c = red.netem("fog", "4b3", "p3-x-y", 50, 0, 2)
        self.assertEqual(c.ordenes, ["qdisc replace dev IF root handle 4b3: netem limit 10000 "
                                     "delay 50ms loss 2%"])

    def test_estado_ilegible(self):
        c = self.cola()
        with mock.patch.object(nodo, "leer", return_value=(
                subprocess.CompletedProcess([], 255, "", "ssh caído"), 3)):
            e = c.estado()
        self.assertFalse(e["ok"] or e["activo"] or e["ausente"] or e["canonica"])


class CorteNodo(_Local):
    def test_corta_en_su_nodo(self):
        ent, sal = red.reglas_aislar(["192.168.0.67", "192.168.1.12"])
        c = red.CorteNodo("edge", "P3-PRUEBA", ent, sal, self.marca, dir_net=str(self.net))
        r = c.cortar(60)
        self.assertEqual(r["nodo"], "edge")
        st = json.loads(Path(self.env["FAKE_IPT_STATE"]).read_text())
        e = st["raw"]["P3-PRUEBA-E"]
        self.assertIn("-i eth9 -s 192.168.0.67 -j DROP", e)
        self.assertIn("-i eth8 -s 192.168.1.12 -j DROP", e)
        self.assertIn("-o eth9 -d 192.168.1.12 -j DROP", st["mangle"]["P3-PRUEBA-S"])
        self.assertTrue(c.estado()["activo"])
        hijos = subprocess.run(["pgrep", "-P", str(r["deadman"])], capture_output=True,
                               text=True).stdout.split()
        self.assertTrue(hijos)
        self.assertTrue(c.quitar()["ok"])
        self.esperar_sin_deadman(c.patron())
        for _ in range(50):
            if not any(self.vivo(h) for h in hijos):
                break
            time.sleep(0.1)
        self.assertFalse(any(self.vivo(h) for h in hijos))
        self.assertTrue(c.estado()["ausente"])
        self.assertEqual({n for _, n in self.nodos}, {"edge"})

    def test_reglas_de_45_y_46(self):
        self.assertEqual(s45.corte(s45.CORTADOS).entrada,
                         ["-i IF -s 192.168.0.67 -j DROP", "-i IF -s 192.168.1.12 -j DROP"])
        e46 = s45.corte(s46.CORTADOS).entrada
        self.assertEqual(len(e46), 4)
        self.assertIn("-i IF -s 192.168.0.66 -j DROP", e46)
        # solo entrada (R36): una regla de salida hace fallar el envío en el propio nodo (EPERM)
        # y el chequeo de salud de Submariner no lo cuenta como pérdida
        for c in (s45.CORTADOS, s46.CORTADOS):
            self.assertEqual(s45.corte(c).salida, [])
            self.assertEqual([t for t, _, _ in s45.corte(c).enganches()], ["raw"])
        # nunca management: las sondas, Prometheus, Karmada y el SSH siguen llegando
        for c in (s45.CORTADOS, s46.CORTADOS):
            reglas = " ".join(s45.corte(c).entrada + s45.corte(c).salida)
            self.assertNotIn(infra.IP_MANAGEMENT, reglas)

    def test_validaciones(self):
        with self.assertRaises(ValueError):
            red.reglas_aislar(["192.168.0.67 -j ACCEPT"])
        with self.assertRaises(ValueError):
            red.CorteNodo("management", "P3-X", ["-i IF -j DROP"], None, "p3-x-y")


# ============================================================
# Lecturas
# ============================================================

def _cp(stdout="", rc=0, stderr=""):
    return subprocess.CompletedProcess([], rc, stdout, stderr)


class Lecturas(unittest.TestCase):
    def setUp(self):
        self.p = Reloj().parches()
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_tuneles(self):
        d = {"items": [{"status": {"connections": [
            {"endpoint": {"cluster_id": "fog"}, "status": "connected",
             "latencyRTT": {"average": "152.607768ms"}},
            {"endpoint": {"cluster_id": "cloud"}, "status": "error", "statusMessage": "x",
             "latencyRTT": {"average": "900µs"}}]}}]}
        with mock.patch.object(red, "kubectl", return_value=_cp(json.dumps(d))) as k:
            t = red.tuneles("edge")
        self.assertEqual(t["fog"], {"estado": "connected", "rtt_ms": 152.61, "mensaje": ""})
        self.assertEqual(t["cloud"]["rtt_ms"], 0.9)
        self.assertEqual(k.call_args[0][0], "edge")
        with mock.patch.object(red, "kubectl", return_value=_cp("", 1, "boom")):
            self.assertIn("error", red.tuneles("edge"))

    def test_publicado_y_clusterset(self):
        broker = {"items": [
            {"metadata": {"labels": {"multicluster.kubernetes.io/service-name": "http-workload-target",
                                     "lighthouse.submariner.io/sourceNamespace": "p0-app",
                                     "multicluster.kubernetes.io/source-cluster": "fog"}},
             "spec": {"ips": ["10.45.182.238"]}},
            {"metadata": {"name": "http-workload-target-p0-app", "labels": {}}, "spec": {}},
            {"metadata": {"labels": {"multicluster.kubernetes.io/service-name": "tls-gateway",
                                     "lighthouse.submariner.io/sourceNamespace": "p0-app",
                                     "multicluster.kubernetes.io/source-cluster": "fog"}},
             "spec": {"ips": ["10.45.162.228"]}}]}

        def kc(cluster, *args, **kw):
            if cluster == "management":
                return _cp(json.dumps(broker))
            return _cp(json.dumps({"spec": {"clusterIP": "10.45.182.238"}}))

        with mock.patch.object(red, "kubectl", side_effect=kc):
            self.assertEqual(red.publicado("http-workload-target"), {"fog": ["10.45.182.238"]})
            self.assertTrue(red.clusterset_sano("fog", "http-workload-target")["ok"])
            self.assertEqual(red.publicado("otro"), {})
        # IP rancia: el broker publica otra
        with mock.patch.object(red, "kubectl", side_effect=lambda c, *a, **k: _cp(json.dumps(
                broker if c == "management" else {"spec": {"clusterIP": "10.45.1.1"}}))):
            self.assertFalse(red.clusterset_sano("fog", "http-workload-target")["ok"])

    def test_nombres_y_no_encontrado(self):
        with mock.patch.object(red, "kubectl", return_value=_cp(json.dumps(
                {"items": [{"metadata": {"name": "b"}}, {"metadata": {"name": "a"}}]}))):
            self.assertEqual(red.service_exports("fog"), ["a", "b"])
        with mock.patch.object(red, "kubectl", return_value=_cp("", 1, "Error: NotFound")):
            self.assertEqual(red.service_exports("fog"), [])
            self.assertIsNone(red.cluster_ip("fog", "x"))
        with mock.patch.object(red, "kubectl", return_value=_cp("", 1, "timeout")) as k:
            self.assertIsNone(red.service_exports("fog"))
        self.assertEqual(k.call_count, red.LECTURA_INTENTOS)

    def test_service_export_por_la_entrada_estandar(self):
        with mock.patch.object(red, "kubectl", return_value=_cp("creado")) as k:
            self.assertTrue(red.aplicar_service_export("edge", "http-workload-target")["ok"])
        self.assertEqual(k.call_args[0][:4], ("edge", "apply", "-f", "-"))
        self.assertIn("kind: ServiceExport", k.call_args[1]["entrada"])
        self.assertIn("namespace: p0-app", k.call_args[1]["entrada"])

    def test_esperar(self):
        vals = iter([{"ok": False}, {"ok": False}, {"ok": True, "x": 1}])
        v = red.esperar(lambda: next(vals), 100, cada_s=1)
        self.assertTrue(v["ok"])
        self.assertEqual(v["ultima"]["x"], 1)
        v = red.esperar(lambda: {"ok": False}, 0)
        self.assertFalse(v["ok"])


# ============================================================
# Las averías, con el testbed simulado
# ============================================================

class _Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.d = Path(self.td.name)
        self.p = [mock.patch.object(red, "registro_efecto", return_value={"sondas": {}}),
                  mock.patch.object(red, "tuneles", return_value={}),
                  *Reloj().parches()]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.td.cleanup()

    def registro(self):
        return [json.loads(x) for x in (self.d / "inyecciones.jsonl").read_text().splitlines()]


AUSENTE = {"ok": True, "activo": False, "ausente": True, "canonica": True}
ACTIVO = {"ok": True, "activo": True, "ausente": False, "canonica": False}


class Averia43y44(_Base):
    def test_inject_43(self):
        with mock.patch.object(red.Cola, "estado", side_effect=[AUSENTE, ACTIVO]), \
             mock.patch.object(red.Cola, "poner", return_value={"codigo": 0}) as p:
            reg = s43.inject("r1", None, self.d)
        p.assert_called_once_with(s43.PLAZO_DEADMAN_S)
        self.assertEqual(reg["params"]["retardo_ms"], 150)
        self.assertEqual(self.registro()[0]["averia_id"], 43)
        self.assertEqual(ctl.leer_params(self.d, {}), reg["params"])

    def test_inject_44_el_deadman_es_la_duracion(self):
        with mock.patch.object(red.Cola, "estado", side_effect=[AUSENTE, ACTIVO]), \
             mock.patch.object(red.Cola, "poner", return_value={"codigo": 0}) as p:
            reg = s44.inject("r1", {"duracion_s": 30}, self.d)
        p.assert_called_once_with(30.0)
        self.assertEqual(self.registro()[0]["averia_id"], 44)
        self.assertEqual(reg["params"]["duracion_s"], 30.0)

    def test_no_pone_con_restos(self):
        for m in (s43, s44):
            with mock.patch.object(red.Cola, "estado", return_value=ACTIVO), \
                 mock.patch.object(red.Cola, "poner") as p:
                with self.assertRaises(RuntimeError):
                    m.inject("r1", None, self.d)
            p.assert_not_called()

    def test_si_no_queda_puesta_deshace(self):
        with mock.patch.object(red.Cola, "estado", side_effect=[AUSENTE, AUSENTE]), \
             mock.patch.object(red.Cola, "poner", return_value={"codigo": 0}), \
             mock.patch.object(red.Cola, "quitar", return_value={"ok": True, "intentos": 1}) as q:
            with self.assertRaises(RuntimeError):
                s43.inject("r1", None, self.d)
        q.assert_called_once()
        self.assertIn("deshacer", self.registro()[0])

    def test_presencia_y_retirada(self):
        with mock.patch.object(red.Cola, "estado", return_value=ACTIVO):
            self.assertTrue(s43.verificar_activa(self.d)["ok"])
            self.assertTrue(s44.verificar_activa(self.d)["ok"])
            self.assertFalse(s43.verificar_retirada()["ok"])
        with mock.patch.object(red.Cola, "estado", return_value=AUSENTE):
            self.assertFalse(s44.verificar_activa(self.d)["ok"])
            self.assertTrue(s44.verificar_retirada()["ok"])
        # sin nuestra cola pero sin pfifo_fast: no está retirada (la canónica es pfifo_fast)
        with mock.patch.object(red.Cola, "estado", return_value={**AUSENTE, "canonica": False}):
            self.assertFalse(s43.verificar_retirada()["ok"])

    def test_revert(self):
        with mock.patch.object(red.Cola, "quitar", return_value={"ok": True, "intentos": 1}):
            self.assertIn("quitada", s43.revert())
        with mock.patch.object(red.Cola, "quitar", return_value={"ok": False, "intentos": 3}):
            with self.assertRaises(RuntimeError):
                s44.revert()


CONECTADOS = {c: {"estado": "connected"} for c in ("fog", "cloud", "management")}


class Averia45y46(_Base):
    def test_inject_espera_a_que_submariner_de_el_tunel_por_caido(self):
        caidos = {**CONECTADOS, "fog": {"estado": "error"}}
        with mock.patch.object(red.CorteNodo, "estado", return_value=AUSENTE), \
             mock.patch.object(red.CorteNodo, "cortar", return_value={"codigo": 0}) as c, \
             mock.patch.object(red, "tuneles", side_effect=[CONECTADOS, CONECTADOS, caidos,
                                                            caidos]):
            reg = s45.inject("r1", None, self.d)
        c.assert_called_once_with(s45.PLAZO_DEADMAN_S)
        self.assertTrue(reg["efecto"]["ok"])
        self.assertEqual(self.registro()[0]["cortados"], ["fog"])

    def test_46_exige_los_dos_tuneles_caidos(self):
        solo_fog = {**CONECTADOS, "fog": {"estado": "error"}}
        ambos = {**solo_fog, "cloud": {"estado": "connecting"}}
        with mock.patch.object(red.CorteNodo, "estado", return_value=AUSENTE), \
             mock.patch.object(red.CorteNodo, "cortar", return_value={"codigo": 0}), \
             mock.patch.object(red, "tuneles",
                               side_effect=[CONECTADOS, solo_fog, solo_fog, ambos, ambos]):
            reg = s46.inject("r1", None, self.d)
        self.assertEqual(reg["efecto"]["tuneles"]["cloud"]["estado"], "connecting")
        self.assertEqual(self.registro()[0]["cortados"], ["fog", "cloud"])

    def test_inject_no_corta_si_el_tunel_ya_esta_mal_o_hay_restos(self):
        with mock.patch.object(red.CorteNodo, "estado", return_value=AUSENTE), \
             mock.patch.object(red, "tuneles", return_value={"fog": {"estado": "error"}}), \
             mock.patch.object(red.CorteNodo, "cortar") as c:
            with self.assertRaises(RuntimeError):
                s45.inject("r1", None, self.d)
        c.assert_not_called()
        with mock.patch.object(red.CorteNodo, "estado", return_value=ACTIVO), \
             mock.patch.object(red.CorteNodo, "cortar") as c:
            with self.assertRaises(RuntimeError):
                s46.inject("r1", None, self.d)
        c.assert_not_called()

    def test_inject_deshace_si_el_tunel_no_cae(self):
        with mock.patch.object(red.CorteNodo, "estado", return_value=AUSENTE), \
             mock.patch.object(red.CorteNodo, "cortar", return_value={"codigo": 0}), \
             mock.patch.object(red.CorteNodo, "quitar", return_value={"ok": True}) as q, \
             mock.patch.object(red, "tuneles", return_value=CONECTADOS), \
             mock.patch.object(s45, "PLAZO_EFECTO_S", 0.05):
            with self.assertRaises(RuntimeError):
                s45.inject("r1", None, self.d)
        q.assert_called_once()

    def test_presencia(self):
        caidos = {**CONECTADOS, "fog": {"estado": "error"}}
        with mock.patch.object(red.CorteNodo, "estado", return_value=ACTIVO):
            with mock.patch.object(red, "tuneles", return_value=caidos):
                self.assertTrue(s45.verificar_activa()["ok"])
                self.assertFalse(s46.verificar_activa()["ok"])        # cloud sigue conectado
            with mock.patch.object(red, "tuneles", return_value={"error": "x"}):
                self.assertTrue(s45.verificar_activa()["ok"])         # ilegible: cuenta el corte
            with mock.patch.object(red, "tuneles", return_value=CONECTADOS):
                self.assertFalse(s45.verificar_activa()["ok"])
        with mock.patch.object(red.CorteNodo, "estado", return_value=AUSENTE), \
             mock.patch.object(red, "tuneles", return_value=caidos):
            self.assertFalse(s45.verificar_activa()["ok"])

    def test_revert_quita_y_espera_la_vuelta(self):
        sanas = {"ok": True, "sondas": {}}
        with mock.patch.object(red.CorteNodo, "quitar", return_value={"ok": True, "intentos": 1}), \
             mock.patch.object(red, "tuneles", return_value=CONECTADOS), \
             mock.patch.object(red, "sondas_sanas", return_value=sanas), \
             mock.patch.object(ctl, "metricas_client", return_value={"ok_por_s": 0.2}):
            self.assertIn("de vuelta", s46.revert(self.d))
        self.assertTrue((self.d / "vuelta.json").exists())
        with mock.patch.object(red.CorteNodo, "quitar", return_value={"ok": False}):
            with self.assertRaises(RuntimeError):
                s45.revert()

    def test_retirada(self):
        sanas = {"ok": True, "sondas": {}}
        with mock.patch.object(red.CorteNodo, "estado", return_value=AUSENTE), \
             mock.patch.object(red, "tuneles", return_value=CONECTADOS), \
             mock.patch.object(red, "sondas_sanas", return_value=sanas), \
             mock.patch.object(ctl, "metricas_client", return_value={"ok_por_s": 0.2}):
            self.assertTrue(s45.verificar_retirada()["ok"])
            with mock.patch.object(ctl, "metricas_client", return_value={"ok_por_s": 0}), \
                 mock.patch.object(red, "esperar", side_effect=lambda f, *a, **k:
                                   {**f(), "t_s": 0, "ultima": f()}):
                self.assertFalse(s46.verificar_retirada()["ok"])


class Averia47(_Base):
    def _lecturas(self, se, pub):
        return [mock.patch.object(red, "service_exports", return_value=se),
                mock.patch.object(red, "publicado", return_value=pub),
                mock.patch.object(red, "cluster_ip", return_value="10.45.182.238"),
                mock.patch.object(red, "resuelve", return_value=[])]

    def test_inject_borra_y_espera(self):
        sano = {"ok": True, "real": "10.45.182.238", "publicado": {"fog": ["10.45.182.238"]}}
        se = mock.patch.object(red, "service_exports",
                               side_effect=[["http-workload-target", "tls-gateway"],
                                            ["tls-gateway"]])
        with se, mock.patch.object(red, "publicado", side_effect=[sano["publicado"], {}]), \
             mock.patch.object(red, "cluster_ip", return_value="10.45.182.238"), \
             mock.patch.object(red, "resuelve", return_value=[]), \
             mock.patch.object(red, "clusterset_sano", return_value=sano), \
             mock.patch.object(red, "borrar_service_export",
                               return_value={"ok": True}) as b:
            reg = s47.inject("r1", None, self.d)
        b.assert_called_once_with("fog", "http-workload-target")
        self.assertTrue(reg["efecto"]["ok"])

    def test_no_toca_la_pasarela_y_deshace_si_sigue_publicado(self):
        sano = {"ok": True, "real": "10.45.182.238", "publicado": {"fog": ["10.45.182.238"]}}
        ps = self._lecturas(["http-workload-target", "tls-gateway"], sano["publicado"])
        for x in ps:
            x.start()
        try:
            with mock.patch.object(red, "clusterset_sano", return_value=sano), \
                 mock.patch.object(red, "borrar_service_export", return_value={"ok": True}), \
                 mock.patch.object(red, "aplicar_service_export",
                                   return_value={"ok": True, "salida": ""}) as a, \
                 mock.patch.object(s47, "PLAZO_EFECTO_S", 0.05):
                with self.assertRaises(RuntimeError):
                    s47.inject("r1", None, self.d)
            a.assert_called_once_with("fog", "http-workload-target")
        finally:
            for x in ps:
                x.stop()

    def test_no_inyecta_si_ya_esta_roto(self):
        with mock.patch.object(red, "clusterset_sano", return_value={"ok": False}), \
             mock.patch.object(red, "service_exports", return_value=["tls-gateway"]), \
             mock.patch.object(red, "publicado", return_value={}), \
             mock.patch.object(red, "cluster_ip", return_value="10.45.182.238"), \
             mock.patch.object(red, "resuelve", return_value=[]), \
             mock.patch.object(red, "borrar_service_export") as b:
            with self.assertRaises(RuntimeError):
                s47.inject("r1", None, self.d)
        b.assert_not_called()

    def test_presencia(self):
        for se, pub, esperado in ((["tls-gateway"], {}, True), (["tls-gateway"], None, False),
                                  (["http-workload-target"], {}, False),
                                  (None, {}, False),
                                  (["tls-gateway"], {"fog": ["10.45.182.238"]}, False)):
            ps = self._lecturas(se, pub)
            for x in ps:
                x.start()
            try:
                self.assertEqual(s47.verificar_activa()["ok"], esperado, (se, pub))
            finally:
                for x in ps:
                    x.stop()

    def test_revert_y_vuelta(self):
        sano = {"ok": True, "real": "10.45.182.238", "publicado": {"fog": ["10.45.182.238"]}}
        with mock.patch.object(red, "aplicar_service_export",
                               return_value={"ok": True, "salida": "creado"}) as a, \
             mock.patch.object(red, "clusterset_sano", return_value=sano), \
             mock.patch.object(red, "resuelve", return_value=["10.45.182.238"]), \
             mock.patch.object(red, "service_exports", return_value=["http-workload-target"]), \
             mock.patch.object(red, "sondas_sanas", return_value={"ok": True, "sondas": {}}):
            self.assertIn("de vuelta", s47.revert(self.d))
            self.assertTrue(s47.verificar_retirada()["ok"])
            # el DNS aún con la IP vieja: no ha vuelto
            with mock.patch.object(red, "resuelve", return_value=["10.45.1.1"]), \
                 mock.patch.object(red, "esperar", side_effect=lambda f, *a, **k:
                                   {"ok": f()["ok"], "t_s": 0, "ultima": {}}):
                self.assertFalse(s47.verificar_retirada()["ok"])
        a.assert_called_once_with("fog", "http-workload-target")


class Averia48(_Base):
    def test_la_cola_es_distancia_fija_en_el_destino(self):
        c = s48.cola("cloud")
        self.assertEqual((c.nodo, c.tipo, c.handle, c.marca),
                         ("cloud", "netem", "4b8", "p3-restaurar-cola-sitio"))
        self.assertEqual(c.ordenes, ["qdisc replace dev IF root handle 4b8: netem limit 10000 "
                                     "delay 100ms"])                 # sin variación ni pérdida
        self.assertEqual(s48.cola("edge", 50).nodo, "edge")

    def test_mover_en_orden(self):
        orden = []
        with mock.patch.object(s48, "_patch", side_effect=lambda d: orden.append(("patch", d))
                               or {"ok": True}), \
             mock.patch.object(s48, "_llegado", side_effect=lambda d: orden.append(("llegado", d))
                               or {"ok": True}), \
             mock.patch.object(red, "aplicar_service_export",
                               side_effect=lambda c, s: orden.append(("aplicar", c)) or {"ok": True}), \
             mock.patch.object(red, "borrar_service_export",
                               side_effect=lambda c, s: orden.append(("borrar", c)) or {"ok": True}), \
             mock.patch.object(red, "clusterset_sano",
                               side_effect=lambda c, s: orden.append(("publicado", c)) or {"ok": True}):
            p = s48.mover("edge")
        self.assertEqual(orden, [("patch", "edge"), ("llegado", "edge"), ("aplicar", "edge"),
                                 ("borrar", "fog"), ("borrar", "cloud"), ("publicado", "edge")])
        self.assertIn("t_s", p)

    def test_mover_no_borra_exports_si_el_destino_no_llega(self):
        with mock.patch.object(s48, "_patch", return_value={"ok": True}), \
             mock.patch.object(s48, "_llegado", return_value={"ok": False}), \
             mock.patch.object(s48, "PLAZO_MOVER_S", 0), \
             mock.patch.object(red, "borrar_service_export") as b, \
             mock.patch.object(red, "aplicar_service_export") as a:
            with self.assertRaises(RuntimeError):
                s48.mover("edge")
        a.assert_not_called()
        b.assert_not_called()

    def test_parche_de_la_politica(self):
        with mock.patch.object(red, "kubectl", return_value=_cp("patched")) as k:
            self.assertTrue(s48._patch("edge")["ok"])
        args = k.call_args[0]
        self.assertEqual(args[:6], ("karmada", "-n", "p0-app", "patch", "propagationpolicy",
                                    "http-workload-target-policy"))
        self.assertEqual(json.loads(args[-1]),
                         {"spec": {"placement": {"clusterAffinity": {"clusterNames": ["edge"]}}}})

    def test_llegado(self):
        def dep(c):
            return {"edge": {"existe": True, "disponibles": 1}}.get(c, {"existe": False,
                                                                        "disponibles": 0})
        with mock.patch.object(s48, "desplegado", side_effect=dep), \
             mock.patch.object(red, "cluster_ip", return_value="10.47.0.9"):
            self.assertTrue(s48._llegado("edge")["ok"])
        with mock.patch.object(s48, "desplegado", side_effect=lambda c: {"existe": True,
                                                                          "disponibles": 1}), \
             mock.patch.object(red, "cluster_ip", return_value="10.47.0.9"):
            self.assertFalse(s48._llegado("edge")["ok"])          # aún queda en fog
        with mock.patch.object(s48, "desplegado", side_effect=lambda c: {"error": "x"}), \
             mock.patch.object(red, "cluster_ip", return_value="10.47.0.9"):
            self.assertFalse(s48._llegado("edge")["ok"])

    def _canonico(self):
        return [mock.patch.object(s48, "emplazamiento", return_value=["fog"]),
                mock.patch.object(s48, "_exports_solo_en", return_value={"ok": True}),
                mock.patch.object(red, "clusterset_sano", return_value={"ok": True})]

    def test_inject(self):
        ps = self._canonico()
        for x in ps:
            x.start()
        try:
            orden = []
            with mock.patch.object(s48, "mover", side_effect=lambda d: orden.append(("mover", d))
                                   or {"t_s": 40}), \
                 mock.patch.object(red.Cola, "estado", side_effect=[AUSENTE, ACTIVO]), \
                 mock.patch.object(red.Cola, "poner", side_effect=lambda plazo: orden.append(
                     ("cola", plazo)) or {"codigo": 0}), \
                 mock.patch.object(s48, "lectura", return_value={}):
                reg = s48.inject("r1", None, self.d)
            # primero el MOVE y después la distancia, con el dead-man de seguridad
            self.assertEqual(orden, [("mover", "cloud"), ("cola", s48.PLAZO_DEADMAN_S)])
            self.assertIsNone(reg["fondo"])
            self.assertEqual(reg["destino"], "cloud")
            self.assertTrue(reg["cola_despues"]["activo"])
            # sin retardo: el MOVE solo (como R39), sin tocar ninguna cola
            with mock.patch.object(s48, "mover", return_value={"t_s": 40}) as m, \
                 mock.patch.object(red.Cola, "estado") as e, \
                 mock.patch.object(red.Cola, "poner") as p, \
                 mock.patch.object(s48, "lectura", return_value={}):
                s48.inject("r1", {"destino": "edge", "retardo_ms": 0}, self.d)
            m.assert_called_once_with("edge")
            e.assert_not_called()
            p.assert_not_called()
            # con fondo pedido y sin fondo: no inyecta
            with mock.patch.object(dem.FONDO, "presencia", return_value={"presente": False}), \
                 mock.patch.object(s48, "mover") as m:
                with self.assertRaises(RuntimeError):
                    s48.inject("r1", {"fondo_rps": 100}, self.d)
            m.assert_not_called()
        finally:
            for x in ps:
                x.stop()

    def test_inject_fallido_vuelve_a_fog(self):
        ps = self._canonico()
        for x in ps:
            x.start()
        try:
            with mock.patch.object(s48, "mover", side_effect=[RuntimeError("no llega"),
                                                              {"t_s": 5}]) as m, \
                 mock.patch.object(red.Cola, "estado", return_value=AUSENTE), \
                 mock.patch.object(red.Cola, "poner") as p, \
                 mock.patch.object(red.Cola, "quitar", return_value={"ok": True}) as q, \
                 mock.patch.object(s48, "lectura", return_value={}):
                with self.assertRaises(RuntimeError):
                    s48.inject("r1", None, self.d)
            self.assertEqual([c.args[0] for c in m.call_args_list], ["cloud", "fog"])
            p.assert_not_called()
            q.assert_called_once()
            self.assertEqual(self.registro()[0]["deshacer"], {"t_s": 5})
            # la cola no queda puesta: se quita y el target vuelve a fog
            with mock.patch.object(s48, "mover", side_effect=[{"t_s": 40}, {"t_s": 6}]) as m, \
                 mock.patch.object(red.Cola, "estado", side_effect=[AUSENTE, AUSENTE]), \
                 mock.patch.object(red.Cola, "poner", return_value={"codigo": 0}), \
                 mock.patch.object(red.Cola, "quitar", return_value={"ok": True}) as q, \
                 mock.patch.object(s48, "lectura", return_value={}):
                with self.assertRaises(RuntimeError):
                    s48.inject("r1", None, self.d)
            self.assertEqual([c.args[0] for c in m.call_args_list], ["cloud", "fog"])
            q.assert_called_once()
            self.assertEqual(self.registro()[1]["deshacer_cola"], {"ok": True})
        finally:
            for x in ps:
                x.stop()

    def test_inject_exige_el_canonico(self):
        with mock.patch.object(s48, "emplazamiento", return_value=["edge"]), \
             mock.patch.object(s48, "mover") as m:
            with self.assertRaises(RuntimeError):
                s48.inject("r1", None, self.d)
        m.assert_not_called()

    def test_inject_no_pisa_restos_de_cola(self):
        ps = self._canonico()
        for x in ps:
            x.start()
        try:
            for leida in (ACTIVO, {"ok": False, "activo": False, "ausente": False,
                                   "canonica": False}):
                with mock.patch.object(red.Cola, "estado", return_value=leida), \
                     mock.patch.object(s48, "mover") as m:
                    with self.assertRaises(RuntimeError):
                        s48.inject("r1", None, self.d)
                m.assert_not_called()
        finally:
            for x in ps:
                x.stop()

    def test_presencia_con_el_destino_guardado(self):
        ctl.guardar_params(self.d, {"destino": "edge", "retardo_ms": 0, "fondo_rps": 0})
        with mock.patch.object(s48, "emplazamiento", return_value=["edge"]), \
             mock.patch.object(s48, "desplegado", return_value={"existe": True, "disponibles": 1}), \
             mock.patch.object(red, "clusterset_sano", return_value={"ok": True}) as c, \
             mock.patch.object(red.Cola, "estado") as e, \
             mock.patch.object(s48, "sitio", return_value={}):
            self.assertTrue(s48.verificar_activa(self.d)["ok"])
        c.assert_called_with("edge", "http-workload-target")
        e.assert_not_called()                                   # sin retardo no se mira la cola
        ctl.guardar_params(self.d, {"destino": "cloud", "retardo_ms": 100, "fondo_rps": 0})
        for cola_leida, ok in ((ACTIVO, True), (AUSENTE, False)):
            with mock.patch.object(s48, "emplazamiento", return_value=["cloud"]), \
                 mock.patch.object(s48, "desplegado",
                                   return_value={"existe": True, "disponibles": 1}), \
                 mock.patch.object(red, "clusterset_sano", return_value={"ok": True}), \
                 mock.patch.object(red.Cola, "estado", return_value=cola_leida), \
                 mock.patch.object(s48, "sitio", return_value={}):
                self.assertEqual(s48.verificar_activa(self.d)["ok"], ok, cola_leida)
        with mock.patch.object(s48, "emplazamiento", return_value=["fog"]), \
             mock.patch.object(s48, "desplegado", return_value={"existe": True, "disponibles": 1}), \
             mock.patch.object(red, "clusterset_sano", return_value={"ok": True}), \
             mock.patch.object(s48, "sitio", return_value={}):
            self.assertFalse(s48.verificar_activa(self.d)["ok"])

    def test_revert_para_el_fondo_aunque_el_move_falle(self):
        with mock.patch.object(s48, "mover", side_effect=RuntimeError("x")), \
             mock.patch.object(red.Cola, "quitar", return_value={"ok": True}), \
             mock.patch.object(dem.FONDO, "parar", return_value=[]) as p, \
             mock.patch.object(dem.FONDO, "copiar_registro", return_value=[]):
            with self.assertRaises(RuntimeError):
                s48.revert(self.d)
        p.assert_called_once()
        with mock.patch.object(s48, "mover", return_value={"t_s": 30}) as m, \
             mock.patch.object(red.Cola, "quitar", return_value={"ok": True}) as q, \
             mock.patch.object(dem.FONDO, "parar", return_value=[]), \
             mock.patch.object(red, "sondas_sanas", return_value={"ok": True, "sondas": {}}):
            self.assertIn("de vuelta en fog", s48.revert())
        m.assert_called_once_with("fog")
        self.assertEqual(q.call_count, len(s48.DESTINOS))       # en edge y en cloud

    def test_revert_mueve_y_para_aunque_la_cola_falle(self):
        for fallo in ({"side_effect": RuntimeError("ssh")},
                      {"return_value": {"ok": False, "intentos": 3}}):
            with mock.patch.object(red.Cola, "quitar", **fallo), \
                 mock.patch.object(s48, "mover", return_value={"t_s": 30}) as m, \
                 mock.patch.object(dem.FONDO, "parar", return_value=[]) as p:
                with self.assertRaises(RuntimeError):
                    s48.revert()
            m.assert_called_once_with("fog")
            p.assert_called_once()

    def test_retirada_exige_sin_cola_en_edge_ni_cloud(self):
        def comun():
            return [mock.patch.object(s48, "emplazamiento", return_value=["fog"]),
                    mock.patch.object(s48, "_llegado", return_value={"ok": True}),
                    mock.patch.object(s48, "_exports_solo_en", return_value={"ok": True}),
                    mock.patch.object(red, "clusterset_sano", return_value={"ok": True}),
                    mock.patch.object(dem.FONDO, "esperar_ausencia", return_value={"ok": True}),
                    mock.patch.object(desp, "estado", return_value={}),
                    mock.patch.object(desp, "en_canonico", return_value={"ok": True}),
                    mock.patch.object(red, "sondas_sanas",
                                      return_value={"ok": True, "sondas": {}})]
        for colas, ok in (([AUSENTE, AUSENTE], True), ([AUSENTE, ACTIVO], False),
                          ([AUSENTE, {**AUSENTE, "canonica": False}], False)):
            ps = comun()
            for x in ps:
                x.start()
            try:
                with mock.patch.object(red.Cola, "estado", side_effect=colas):
                    r = s48.verificar_retirada()
                self.assertEqual(r["ok"], ok, colas)
                self.assertEqual(set(r["evidencia"]["colas"]), {"edge", "cloud"})
            finally:
                for x in ps:
                    x.stop()


class Averia49(_Base):
    def test_manifiestos_sin_nada_que_delate(self):
        texto = json.dumps([s49.manifiesto_almacen(), s49.manifiesto_job()]).lower()
        for prohibido in ("p3", "averia", "avería", "fault", "satur", "s49", "inject", "chaos"):
            self.assertNotIn(prohibido, texto)
        job = s49.manifiesto_job()
        self.assertEqual(job["spec"]["activeDeadlineSeconds"], s49.T_MAX_SEGURIDAD_S)
        spec = job["spec"]["template"]["spec"]
        self.assertEqual(spec["priorityClassName"], "low-priority-batch")
        env = {e["name"]: e["value"] for e in spec["containers"][0]["env"]}
        self.assertEqual(env, {"TARGET": "snapshot-store.p0-demo.svc.clusterset.local:9000"})
        self.assertEqual(spec["containers"][0]["image"], "192.168.0.65:5000/replica-sync:1.0.0")
        self.assertEqual(job["metadata"]["namespace"], "p0-demo")

    def test_el_manifiesto_del_repo_es_el_generado(self):
        self.assertEqual((RAIZ / "manifests" / "replica-sync.yaml").read_text(),
                         s49.manifiestos_yaml())

    def test_la_cola_limita_hacia_fog(self):
        c = s49.cola()
        self.assertEqual((c.nodo, c.tipo, c.handle), ("cloud", "htb", "4b9"))
        filtros = [o for o in c.ordenes if o.startswith("filter")]
        self.assertEqual(len(filtros), 2)
        self.assertTrue(all("192.168.0.67" in f or "192.168.1.12" in f for f in filtros))

    def test_preparar_no_pisa_restos(self):
        with mock.patch.object(red.Cola, "estado", return_value=AUSENTE), \
             mock.patch.object(s49, "existe", side_effect=lambda c, r, n: r == "job"), \
             mock.patch.object(red.Cola, "poner") as p:
            with self.assertRaises(RuntimeError):
                s49.preparar(None)
        p.assert_not_called()
        with mock.patch.object(red.Cola, "estado", return_value=AUSENTE), \
             mock.patch.object(s49, "existe", return_value=None), \
             mock.patch.object(red.Cola, "poner") as p:
            with self.assertRaises(RuntimeError):         # lectura fallida: no se arriesga
                s49.preparar(None)
        p.assert_not_called()

    def test_preparar(self):
        with mock.patch.object(red.Cola, "estado", return_value=AUSENTE), \
             mock.patch.object(s49, "existe", return_value=False), \
             mock.patch.object(red.Cola, "poner", return_value={"codigo": 0}) as p, \
             mock.patch.object(red, "kubectl", return_value=_cp("creado")) as k, \
             mock.patch.object(red, "aplicar_service_export", return_value={"ok": True}) as a, \
             mock.patch.object(s49, "_almacen_listo", return_value={"ok": True}):
            out = s49.preparar(None)
        p.assert_called_once_with(s49.PLAZO_DEADMAN_S)
        self.assertEqual(k.call_args[0][0], "fog")
        a.assert_called_once_with("fog", "snapshot-store", "p0-demo")
        self.assertTrue(out["listo"]["ok"])

    def test_inject_espera_el_flujo(self):
        with mock.patch.object(red.Cola, "estado", return_value=ACTIVO), \
             mock.patch.object(s49, "_almacen_listo", return_value={"ok": True}), \
             mock.patch.object(s49, "existe", return_value=False), \
             mock.patch.object(s49, "lectura", return_value={}), \
             mock.patch.object(red, "kubectl", return_value=_cp("job created")) as k, \
             mock.patch.object(s49, "flujo_mbit", side_effect=[{"mbit": 0}, {"mbit": 20},
                                                               {"mbit": 28}]):
            reg = s49.inject("r1", None, self.d)
        self.assertEqual(k.call_args[0][0], "cloud")
        self.assertEqual(reg["flujo"]["mbit"], 28)
        self.assertEqual(reg["flujo"]["umbral_mbit"], 15.0)

    def test_inject_sin_flujo_borra_el_job(self):
        with mock.patch.object(red.Cola, "estado", return_value=ACTIVO), \
             mock.patch.object(s49, "_almacen_listo", return_value={"ok": True}), \
             mock.patch.object(s49, "existe", return_value=False), \
             mock.patch.object(s49, "lectura", return_value={}), \
             mock.patch.object(red, "kubectl", return_value=_cp("job created")), \
             mock.patch.object(s49, "flujo_mbit", return_value={"mbit": 3}), \
             mock.patch.object(s49, "PLAZO_FLUJO_S", 0.05), \
             mock.patch.object(s49, "borrar_job", return_value={"ok": True}) as b:
            with self.assertRaises(RuntimeError):
                s49.inject("r1", None, self.d)
        b.assert_called_once()

    def test_inject_sin_condicion_previa(self):
        with mock.patch.object(red.Cola, "estado", return_value=AUSENTE), \
             mock.patch.object(s49, "_almacen_listo", return_value={"ok": True}), \
             mock.patch.object(red, "kubectl") as k:
            with self.assertRaises(RuntimeError):
                s49.inject("r1", None, self.d)
        k.assert_not_called()

    def test_presencia(self):
        corriendo = [{"fase": "Running", "borrandose": False}]
        with mock.patch.object(red.Cola, "estado", return_value=ACTIVO), \
             mock.patch.object(s49, "pods_job", return_value=corriendo), \
             mock.patch.object(s49, "lectura", return_value={}):
            with mock.patch.object(s49, "flujo_mbit", return_value={"mbit": 27}):
                self.assertTrue(s49.verificar_activa(self.d)["ok"])
            with mock.patch.object(s49, "flujo_mbit", return_value={"mbit": 4}):
                self.assertFalse(s49.verificar_activa(self.d)["ok"])
            with mock.patch.object(s49, "flujo_mbit", return_value={"mbit": None}):
                self.assertFalse(s49.verificar_activa(self.d)["ok"])

    def test_flujo_por_el_almacen_o_por_cadvisor(self):
        with mock.patch.object(s49, "stats_almacen", return_value={"rate_bps_10s": 28_000_000}):
            self.assertEqual(s49.flujo_mbit()["mbit"], 28.0)
        with mock.patch.object(s49, "stats_almacen", return_value={"error": "x"}), \
             mock.patch.object(dem, "prom", return_value=26.4):
            f = s49.flujo_mbit()
        self.assertEqual((f["mbit"], f["fuente"]), (26.4, "cadvisor"))

    def test_revert_hace_todos_los_pasos_aunque_falle_uno(self):
        with mock.patch.object(s49, "borrar_job", return_value={"ok": False, "t_s": 90}), \
             mock.patch.object(s49, "borrar_almacen", return_value={"ok": True, "t_s": 3}) as a, \
             mock.patch.object(red.Cola, "quitar", return_value={"ok": True, "intentos": 1}) as q:
            with self.assertRaises(RuntimeError):
                s49.revert()
        a.assert_called_once()
        q.assert_called_once()
        with mock.patch.object(s49, "borrar_job", side_effect=OSError("x")), \
             mock.patch.object(s49, "borrar_almacen", return_value={"ok": True, "t_s": 3}) as a, \
             mock.patch.object(red.Cola, "quitar", return_value={"ok": True, "intentos": 1}) as q:
            with self.assertRaises(OSError):
                s49.revert()
        a.assert_called_once()
        q.assert_called_once()

    def test_retirada(self):
        base = dict(cola=AUSENTE)
        with mock.patch.object(red.Cola, "estado", return_value=base["cola"]), \
             mock.patch.object(s49, "existe", return_value=False), \
             mock.patch.object(s49, "pods_job", return_value=[]), \
             mock.patch.object(red, "service_exports", return_value=[]), \
             mock.patch.object(red, "publicado", return_value={}):
            self.assertTrue(s49.verificar_retirada()["ok"])
            with mock.patch.object(red, "publicado", return_value={"fog": ["10.45.9.9"]}), \
                 mock.patch.object(red, "esperar", side_effect=lambda f, *a, **k:
                                   {"ok": f()["ok"], "t_s": 0, "ultima": {}}):
                self.assertFalse(s49.verificar_retirada()["ok"])


class ImagenReplicaSync(unittest.TestCase):
    D = RAIZ / "workloads" / "replica-sync-1.0.0"

    def test_piezas(self):
        for f in ("Dockerfile", "README.md", ".dockerignore", "app/replica_sync.py",
                  "tests/test_replica_sync.py"):
            self.assertTrue((self.D / f).exists(), f)
        self.assertIn("README.md", (self.D / ".dockerignore").read_text())
        self.assertIn("COPY app ./app", (self.D / "Dockerfile").read_text())

    def test_sin_palabras_delatoras(self):
        texto = (self.D / "app" / "replica_sync.py").read_text().lower()
        for prohibido in ("p3", "averia", "avería", "fault", "satur", "inject", "chaos"):
            self.assertNotIn(prohibido, texto)

    def test_sin_limite_por_defecto(self):
        self.assertIn('_env_float("BANDWIDTH_LIMIT_MBIT", 0)',
                      (self.D / "app" / "replica_sync.py").read_text())


if __name__ == "__main__":
    unittest.main()
