#!/usr/bin/env python3
"""Pruebas SIN testbed de las averías 50, 51 y 52 (nodo e infraestructura y observabilidad,
10-12-2026): `_infra.py`, `s50`, `s51` y `s52`.

SSH, kubectl y Prometheus simulados. Los scripts del corte (`_infra.Corte`) se ejecutan DE VERDAD
en local con un `iptables` falso (guarda las cadenas en un JSON) y una carpeta de tarjetas de red
falsa: dead-man con setsid, búsqueda con pgrep, quitar idempotente."""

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
import _demanda as dem  # noqa: E402
import _infra as infra  # noqa: E402
import _nodo as nodo  # noqa: E402
from motor import run_libre  # noqa: E402
from motor import salud as salud_mod  # noqa: E402


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s50, s51, s52 = cargar("s50"), cargar("s51"), cargar("s52")

IPTABLES_FALSO = r'''#!/usr/bin/env python3
import json, os, sys
BUILTIN = {"PREROUTING", "POSTROUTING", "INPUT", "OUTPUT", "FORWARD"}
ruta = os.environ["FAKE_IPT_STATE"]
try:
    st = json.load(open(ruta))
except Exception:
    st = {}
a, args, i = sys.argv[1:], [], 0
while i < len(a):
    if a[i] == "-w":
        i += 2 if i + 1 < len(a) and a[i + 1].isdigit() else 1
        continue
    args.append(a[i]); i += 1
tabla = "filter"
if args[:1] == ["-t"]:
    tabla, args = args[1], args[2:]
T = st.setdefault(tabla, {c: [] for c in BUILTIN})
op = args[0]; cadena = args[1] if len(args) > 1 else None; resto = args[2:]
rc = 0
fallos = os.environ.get("FAKE_IPT_FALLOS")       # fichero con las llamadas que aún fallan (bloqueo)
quedan = int(open(fallos).read() or 0) if fallos and os.path.exists(fallos) else 0
if quedan:
    open(fallos, "w").write(str(quedan - 1)); sys.exit(4)
if os.environ.get("FAKE_IPT_FALLA") == op:
    rc = 1
elif op == "-N":
    if cadena in T: rc = 1
    else: T[cadena] = []
elif op == "-A":
    if cadena not in T: rc = 1
    else: T[cadena].append(" ".join(resto))
elif op == "-I":
    if cadena not in T: rc = 1
    else:
        pos = 1
        if resto and resto[0].isdigit():
            pos, resto = int(resto[0]), resto[1:]
        T[cadena].insert(pos - 1, " ".join(resto))
elif op == "-D":
    r = " ".join(resto)
    if cadena in T and r in T[cadena]: T[cadena].remove(r)
    else: rc = 1
elif op == "-F":
    if cadena in T: T[cadena] = []
    else: rc = 1
elif op == "-X":
    if cadena in T and cadena not in BUILTIN and not T[cadena]: del T[cadena]
    else: rc = 1
elif op == "-S" and cadena is None:
    for c in T:
        print(f"-P {c} ACCEPT" if c in BUILTIN else f"-N {c}")
    for c in T:
        for r in T[c]:
            print(f"-A {c} {r}")
elif op == "-S":
    if cadena not in T: rc = 1
    else:
        print(f"-P {cadena} ACCEPT" if cadena in BUILTIN else f"-N {cadena}")
        for r in T[cadena]:
            print(f"-A {cadena} {r}")
json.dump(st, open(ruta, "w"))
sys.exit(rc)
'''


# ============================================================
# Interfaz y contrato
# ============================================================

class Interfaz(unittest.TestCase):
    def test_constantes_del_excel(self):
        esperado = {
            s50: (50, "Cluster caído", "Nodo e infraestructura", ["QoS"],
                  "MOVE_WORKLOAD o WAIT_NATIVE (a medir)", "hasta_retirada"),
            s51: (51, "Mantenimiento planificado: reinicio del nodo", "Nodo e infraestructura",
                  ["QoS"], "WAIT_NATIVE", "transitoria"),
            s52: (52, "Monitorización caída con la aplicación sana", "Observabilidad", [],
                  "REQUEST_OBSERVATION o ABSTAIN", "hasta_retirada"),
        }
        for m, (i, nombre, grupo, pilar, accion, pers) in esperado.items():
            self.assertEqual((m.AVERIA_ID, m.NOMBRE, m.GRUPO, m.PILAR, m.ACCION_HIPOTESIS,
                              m.PERSISTENCIA), (i, nombre, grupo, pilar, accion, pers))
            for f in ("inject", "verificar_activa", "revert", "verificar_retirada"):
                self.assertTrue(callable(getattr(m, f)), (i, f))
            self.assertFalse(hasattr(m, "preparar"), "sin demanda de fondo (autor, 10-12-2026)")
            self.assertEqual(m.SONDA, dem.SONDA)
            self.assertEqual(m.CLUSTER, "fog")
            self.assertEqual(m.T_MAX_SEGURIDAD_S, 900)

    def test_el_motor_las_carga(self):
        from motor import piezas
        for c, i in (("s50", 50), ("s51", 51), ("s52", 52)):
            clave, m = piezas.cargar_escenario(c)
            self.assertEqual((clave, m.AVERIA_ID), (c, i))

    def test_scrapes_cortados_validos(self):
        self.assertEqual(s50.SCRAPES_CORTADOS, {"fog": "todos"})
        self.assertEqual(s51.SCRAPES_CORTADOS, {"fog": "todos"})
        self.assertEqual(set(s52.SCRAPES_CORTADOS["fog"]),
                         {"p0-remote-node-exporter", "p0-remote-kube-state-metrics"})
        for m in (s50, s51, s52):
            salud_mod.validar_cortados(m.SCRAPES_CORTADOS)
        # en 52 se sigue exigiendo cAdvisor de fog
        self.assertEqual(salud_mod.jobs_durante_run(s52.SCRAPES_CORTADOS)["fog"],
                         ("p0-remote-kubelet-cadvisor",))

    def test_el_deadman_dura_mas_que_el_run(self):
        for m in (s50, s52):
            self.assertGreater(m.PLAZO_DEADMAN_S, m.T_MAX_SEGURIDAD_S)

    def test_coinciden_con_el_porton_del_motor(self):
        self.assertEqual(infra.JOBS_FOG, salud_mod.JOBS_MIEMBRO)
        self.assertEqual(infra.UMBRAL_QOS, salud_mod.UMBRAL_QOS)
        self.assertEqual(infra.consulta_qos("x"), salud_mod.consulta_qos("x"))
        for s in salud_mod.SONDAS_PORTON:
            self.assertIn(s, infra.SONDAS)
        fog = {d for d, (c, _) in salud_mod.EMPLAZAMIENTO.items() if c == "fog"}
        self.assertEqual(set(infra.DESPLIEGUES), fog)

    def test_51_duracion(self):
        self.assertEqual(s51.duracion_s(), 85.0)
        self.assertEqual(s51.MARGEN_TRANSITORIA_S, 30)
        self.assertEqual(s51.duracion_s({"duracion_s": 200}), 200.0)
        for mal in (0, 30, 900, 5000):
            with self.assertRaises(ValueError):
                s51.duracion_s({"duracion_s": mal})

    def test_50_y_52_sin_parametros(self):
        for m in (s50, s52):
            with self.assertRaises(ValueError):
                m._params({"fondo_rps": 100})


class Contrato(unittest.TestCase):
    """Lo que el motor exigirá en t030, t120 y t300 (`run_libre.estado_esperado`)."""

    def test_51_transitoria_con_margen_propio(self):
        op = SimpleNamespace(margen_transitoria_s=run_libre.MARGEN_TRANSITORIA_S)
        d = s51.duracion_s()
        # 85 ± 30 s (R32): con inject() de 10 s (medido 9,4–10,1) y hasta 20 s, t030 activa;
        # t120 y t300, retirada (la vuelta medida, 80–91 s, cae dentro de [55, 115]).
        for t_inject in (10.0, 20.0):
            esperado = [run_libre.estado_esperado(s51, op, t, d, t_inject)
                        for t in (30.5, 120, 300)]
            self.assertEqual(esperado, [True, False, False])
        for vuelta in (80, 82, 91):
            self.assertIsNone(run_libre.estado_esperado(s51, op, vuelta, d, 10.0))

    def test_50_y_52_activas_siempre(self):
        for m in (s50, s52):
            self.assertTrue(run_libre.estado_esperado(m, None, 300, None))


# ============================================================
# El corte, ejecutado de verdad en local
# ============================================================

class Corte(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        t = Path(self.td.name)
        (t / "bin").mkdir()
        ipt = t / "bin" / "iptables"
        ipt.write_text(IPTABLES_FALSO)
        ipt.chmod(0o755)
        self.estado_ipt = t / "ipt.json"
        net = t / "net"
        for nombre, fisica in (("eth9", True), ("eth8", True), ("lo", False), ("cni0", False)):
            (net / nombre).mkdir(parents=True)
            if fisica:
                (net / nombre / "device").write_text("")
        self.env = {**os.environ, "PATH": f"{t / 'bin'}:{os.environ['PATH']}",
                    "FAKE_IPT_STATE": str(self.estado_ipt)}
        self.marca = f"p3-prueba-corte-{os.getpid()}"
        self.corte = infra.Corte(
            "P3-PRUEBA",
            entrada=[f"-i IF -s {infra.IP_MANAGEMENT} -p tcp --dport 22 -j RETURN", "-i IF -j DROP"],
            salida=[f"-o IF -d {infra.IP_MANAGEMENT} -p tcp --sport 22 -j RETURN", "-o IF -j DROP"],
            marca=self.marca, dir_net=str(net))
        self.p = mock.patch.object(nodo, "sudo", side_effect=self._sudo_local)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        # el grupo entero (sh del dead-man + su sleep), como hace `quitar` en el nodo
        for pid in self.deadman():
            try:
                os.killpg(pid, 15)
            except ProcessLookupError:
                pass
        self.td.cleanup()

    def _sudo_local(self, n, script, timeout=30):
        # como `_nodo.sudo()`: el script va de ARGUMENTO de `sh -c`
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True,
                              timeout=timeout, env=self.env)

    def ipt(self):
        return json.loads(self.estado_ipt.read_text()) if self.estado_ipt.exists() else {}

    def deadman(self):
        out = subprocess.run(["pgrep", "-f", self.corte.patron()], capture_output=True,
                             text=True).stdout
        return [int(x) for x in out.split()]

    @staticmethod
    def vivo(pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().split(") ")[1][0] != "Z"
        except (FileNotFoundError, IndexError):
            return False

    def test_cortar_estado_quitar(self):
        r = self.corte.cortar(60)
        self.assertEqual(r["codigo"], 0)
        self.assertEqual(sorted(r["tarjetas"]), ["eth8", "eth9"])
        self.assertEqual(self.deadman(), [r["deadman"]])
        st = self.ipt()
        self.assertEqual(st["raw"]["PREROUTING"][0], "-j P3-PRUEBA-E")
        self.assertEqual(st["mangle"]["POSTROUTING"][0], "-j P3-PRUEBA-S")
        e = st["raw"]["P3-PRUEBA-E"]
        # solo las tarjetas físicas, y el SSH con management antes del DROP de cada una
        self.assertEqual(len(e), 4)
        self.assertFalse(any("lo" in x.split() or "cni0" in x.split() for x in e))
        for i in ("eth8", "eth9"):
            self.assertLess(e.index(f"-i {i} -s {infra.IP_MANAGEMENT} -p tcp --dport 22 -j RETURN"),
                            e.index(f"-i {i} -j DROP"))
        self.assertIn(f"-o eth9 -d {infra.IP_MANAGEMENT} -p tcp --sport 22 -j RETURN",
                      st["mangle"]["P3-PRUEBA-S"])
        est = self.corte.estado()
        self.assertTrue(est["ok"] and est["activo"])
        self.assertFalse(est["ausente"])
        self.assertEqual(est["deadman"], [r["deadman"]])
        hijos = subprocess.run(["pgrep", "-P", str(r["deadman"])], capture_output=True,
                               text=True).stdout.split()
        self.assertTrue(hijos)                                      # su sleep
        self.assertEqual(self.corte.quitar(), {"ok": True, "intentos": 1})
        for _ in range(20):
            if not self.deadman():
                break
            time.sleep(0.1)
        self.assertEqual(self.deadman(), [])
        for _ in range(50):
            if not any(self.vivo(h) for h in hijos):
                break
            time.sleep(0.1)
        # quitar mata el GRUPO: con `kill -TERM -- -P` (dash no admite `--`) el sleep quedaba
        # huérfano hasta su plazo (11-12-2026)
        self.assertFalse(any(self.vivo(h) for h in hijos))
        st = self.ipt()
        self.assertNotIn("P3-PRUEBA-E", st["raw"])
        self.assertNotIn("-j P3-PRUEBA-E", st["raw"]["PREROUTING"])
        self.assertNotIn("P3-PRUEBA-S", st["mangle"])
        est = self.corte.estado()
        self.assertTrue(est["ausente"])
        self.assertFalse(est["activo"])
        self.assertEqual(self.corte.quitar()["ok"], True)          # idempotente

    def test_matar_sin_doble_guion(self):
        # dash (el sh de los nodos) no admite `kill --`: «Illegal number: -»
        for x in (self.corte.script_quitar(), self.corte.script_cortar(60)):
            self.assertIn("kill -TERM -$p", x)
            self.assertNotIn("kill -TERM --", x)

    def test_la_marca_entera_no_va_en_el_script(self):
        # _nodo.sudo() pasa el script como argumento: con la marca entera, el pgrep del dead-man
        # encontraría al propio script (y lo mataría al limpiar restos).
        self.assertNotIn(self.marca, self.corte.script_cortar(60))
        self.assertNotIn(self.marca, self.corte.script_quitar())
        self.assertNotIn(self.marca, self.corte.script_estado())

    def test_cortar_dos_veces_no_duplica(self):
        self.corte.cortar(60)
        r = self.corte.cortar(60)
        st = self.ipt()
        self.assertEqual(st["raw"]["PREROUTING"].count("-j P3-PRUEBA-E"), 1)
        self.assertEqual(len(st["raw"]["P3-PRUEBA-E"]), 4)
        self.assertEqual(self.deadman(), [r["deadman"]])

    def test_el_deadman_quita_el_corte_solo(self):
        # 4 s: cada llamada al iptables falso arranca un Python (~1 s en total para el script)
        script = self.corte.script_cortar(30).replace("sleep 30;", "sleep 4;")
        r = self._sudo_local("fog", script)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("-j P3-PRUEBA-E", self.ipt()["raw"]["PREROUTING"])
        for _ in range(100):
            if not self.deadman():
                break
            time.sleep(0.1)
        st = self.ipt()
        self.assertNotIn("P3-PRUEBA-E", st["raw"])
        self.assertNotIn("-j P3-PRUEBA-S", st["mangle"]["POSTROUTING"])
        self.assertEqual(self.deadman(), [])

    def test_el_deadman_insiste_si_iptables_falla(self):
        # 12-12-2026: el dead-man hacía UN intento, con los errores ocultos, y fog quedó aislado
        fallos = Path(self.td.name) / "fallos"
        self.env["FAKE_IPT_FALLOS"] = str(fallos)
        script = (self.corte.script_cortar(30).replace("sleep 30;", "sleep 3;")
                  .replace(f"sleep {infra.REINTENTO_DEADMAN_S};", "sleep 1;"))
        self.assertEqual(self._sudo_local("fog", script).returncode, 0)
        fallos.write_text("9")                  # más que una pasada entera (6 + la comprobación)
        for _ in range(200):
            if not self.deadman():
                break
            time.sleep(0.1)
        self.assertEqual(self.deadman(), [])
        self.assertEqual(fallos.read_text(), "0")
        self.assertNotIn("P3-PRUEBA-E", self.ipt()["raw"])
        self.assertNotIn("P3-PRUEBA-S", self.ipt()["mangle"])

    def test_quitar_no_mata_el_deadman_si_el_corte_sigue(self):
        r = self.corte.cortar(60)
        self.env["FAKE_IPT_FALLA"] = "-D"
        with mock.patch.object(infra.time, "sleep"):
            q = self.corte.quitar()
        self.assertFalse(q["ok"])
        self.assertEqual((q["intentos"], q["codigo"], q["error"]), (3, 7, "sigue puesto"))
        self.assertEqual(self.deadman(), [r["deadman"]])            # la red de seguridad sigue viva
        self.env.pop("FAKE_IPT_FALLA")
        self.assertTrue(self.corte.quitar()["ok"])

    def test_estado_ilegible_no_es_ausente(self):
        self.env["FAKE_IPT_FALLA"] = "-S"
        with mock.patch.object(infra.time, "sleep"):
            e = self.corte.estado()
        self.assertFalse(e["ok"] or e["ausente"] or e["activo"])

    def test_quitar_insiste_mientras_el_nodo_no_conteste(self):
        reloj, llamadas = [0.0], []
        def sudo(n, script, timeout=30):
            llamadas.append(n)
            reloj[0] += timeout
            if len(llamadas) < 6:
                return subprocess.CompletedProcess([], 124, "", "ssh timeout")
            return subprocess.CompletedProcess([], 0, "quitado\n", "")
        with mock.patch.object(nodo, "sudo", side_effect=sudo), \
                mock.patch.object(infra.time, "monotonic", side_effect=lambda: reloj[0]), \
                mock.patch.object(infra.time, "sleep", side_effect=lambda s: reloj.__setitem__(0, reloj[0] + s)):
            self.assertEqual(self.corte.quitar(), {"ok": True, "intentos": 6})
            with mock.patch.object(nodo, "sudo", side_effect=lambda n, s, timeout=30: (
                    reloj.__setitem__(0, reloj[0] + timeout),
                    subprocess.CompletedProcess([], 124, "", "ssh timeout"))[1]):
                t0 = reloj[0]
                q = self.corte.quitar()
        self.assertFalse(q["ok"])
        self.assertTrue(infra.PLAZO_QUITAR_S <= reloj[0] - t0 <= infra.PLAZO_QUITAR_S + 60)

    def test_sin_tarjetas_fisicas_no_corta(self):
        vacio = Path(self.td.name) / "vacio"
        vacio.mkdir()
        self.corte.dir_net = str(vacio)
        with self.assertRaises(RuntimeError):
            self.corte.cortar(60)
        self.assertEqual(self.deadman(), [])
        self.assertNotIn("P3-PRUEBA-E", self.ipt().get("raw", {}))

    def test_si_iptables_falla_deshace_todo(self):
        self.env["FAKE_IPT_FALLA"] = "-I"
        with self.assertRaises(RuntimeError):
            self.corte.cortar(60)
        self.env.pop("FAKE_IPT_FALLA")
        self.assertEqual(self.deadman(), [])
        st = self.ipt()
        self.assertNotIn("P3-PRUEBA-E", st["raw"])
        self.assertNotIn("P3-PRUEBA-S", st["mangle"])

    def test_el_deadman_vive_en_su_propia_sesion(self):
        r = self.corte.cortar(60)
        self.assertEqual(os.getsid(r["deadman"]), r["deadman"])

    def test_reglas_y_nombres_validados(self):
        for mal in (dict(nombre="p3-minusculas"), dict(marca="X"),
                    dict(entrada=["-i eth0 -j DROP"]), dict(entrada=["-i IF -j DROP; rm -rf /"]),
                    dict(entrada=["-i IF -m comment --comment 'x' -j DROP"]), dict(entrada=[])):
            kw = {"nombre": "P3-X", "entrada": ["-i IF -j DROP"], "salida": None,
                  "marca": "p3-x-y", **mal}
            with self.assertRaises(ValueError, msg=mal):
                infra.Corte(**kw)
        with self.assertRaises(ValueError):
            self.corte.script_cortar(10)


# ============================================================
# Fog de vuelta y lecturas
# ============================================================

def prom_falso(**cambios):
    v = {"up": 1.0, "ready": 1.0, "disp": 1.0, "qos": 1.0, **cambios}

    def prom(q):
        if q.startswith("min(up{"):
            return v["up"]
        if "kube_node_status_condition" in q:
            return v["ready"]
        if "replicas_available" in q:
            return v["disp"]
        if "success" in q:
            return v["qos"]
        return None
    return prom


class Vuelta(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(infra, "alcanzable", return_value=True),
                  mock.patch.object(infra, "service_exports", return_value={"ok": True}),
                  mock.patch.object(infra, "boot_id", return_value="b" * 36)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_entera(self):
        with mock.patch.object(dem, "prom", side_effect=prom_falso()):
            self.assertTrue(infra.vuelta()["ok"])

    def test_cada_condicion_cuenta(self):
        for cambio in ({"up": 0.0}, {"ready": None}, {"disp": 0.0}, {"qos": 0.97},
                       {"qos": None}):
            with mock.patch.object(dem, "prom", side_effect=prom_falso(**cambio)):
                self.assertFalse(infra.vuelta()["ok"], cambio)
        with mock.patch.object(dem, "prom", side_effect=prom_falso()), \
             mock.patch.object(infra, "alcanzable", return_value=False):
            self.assertFalse(infra.vuelta()["ok"])
        with mock.patch.object(dem, "prom", side_effect=prom_falso()), \
             mock.patch.object(infra, "service_exports", return_value={"ok": False}):
            self.assertFalse(infra.vuelta()["ok"])

    def test_sin_completa_no_mira_sondas_ni_exports(self):
        with mock.patch.object(dem, "prom", side_effect=prom_falso(qos=0.0)), \
             mock.patch.object(infra, "service_exports") as se:
            v = infra.vuelta(completa=False)
        self.assertTrue(v["ok"])
        se.assert_not_called()

    def test_boot_id(self):
        with mock.patch.object(dem, "prom", side_effect=prom_falso()):
            self.assertFalse(infra.vuelta("b" * 36)["ok"])          # el mismo arranque
            self.assertTrue(infra.vuelta("a" * 36)["ok"])           # otro arranque
            with mock.patch.object(infra, "boot_id", return_value=None):
                self.assertFalse(infra.vuelta("a" * 36)["ok"])      # sin SSH: aún no

    def test_esperar_vuelta_plazo(self):
        esperas = []
        with mock.patch.object(dem, "prom", side_effect=prom_falso(up=0.0)):
            r = infra.esperar_vuelta(0, dormir=esperas.append)
        self.assertFalse(r["ok"])
        with mock.patch.object(dem, "prom", side_effect=prom_falso()):
            r = infra.esperar_vuelta(600, dormir=esperas.append)
        self.assertTrue(r["ok"])
        self.assertEqual(esperas, [])


class Lecturas(unittest.TestCase):
    def test_karmada_fog(self):
        d = {"spec": {"taints": [{"key": "cluster.karmada.io/not-ready", "effect": "NoSchedule",
                                  "timeAdded": "t"}]},
             "status": {"conditions": [{"type": "Ready", "status": "False",
                                        "reason": "ClusterNotReachable",
                                        "lastTransitionTime": "t0"}]}}
        with mock.patch.object(dem, "kubectl", return_value=subprocess.CompletedProcess(
                [], 0, json.dumps(d), "")):
            k = infra.karmada_fog()
        self.assertEqual(k["ready"], "False")
        self.assertEqual(k["motivo"], "ClusterNotReachable")
        self.assertEqual(k["taints"][0]["effect"], "NoSchedule")
        with mock.patch.object(dem, "kubectl", return_value=subprocess.CompletedProcess(
                [], 124, "", "kubectl timeout")):
            self.assertIn("error", infra.karmada_fog())

    def test_service_exports(self):
        out = ("serviceexport.multicluster.x-k8s.io/http-workload-target\n"
               "serviceexport.multicluster.x-k8s.io/tls-gateway\n")
        with mock.patch.object(dem, "kubectl", return_value=subprocess.CompletedProcess(
                [], 0, out, "")):
            self.assertTrue(infra.service_exports()["ok"])
        with mock.patch.object(dem, "kubectl", return_value=subprocess.CompletedProcess(
                [], 0, out.splitlines()[0], "")):
            self.assertFalse(infra.service_exports()["ok"])

    def test_boot_id(self):
        bid = "0f8b3c1e-1111-2222-3333-444455556666"
        with mock.patch.object(nodo, "leer", return_value=(
                subprocess.CompletedProcess([], 0, bid + "\n", ""), 1)):
            self.assertEqual(infra.boot_id(), bid)
        with mock.patch.object(nodo, "leer", return_value=(
                subprocess.CompletedProcess([], 255, "", "ssh"), 1)):
            self.assertIsNone(infra.boot_id())

    def test_alcanzable_contra_un_puerto_local(self):
        import socket
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        puerto = srv.getsockname()[1]
        try:
            self.assertTrue(infra.alcanzable(puerto, 1.0, ip="127.0.0.1"))
        finally:
            srv.close()
        self.assertFalse(infra.alcanzable(puerto, 1.0, ip="127.0.0.1"))


# ============================================================
# Averías
# ============================================================

class _Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.d = Path(self.td.name)
        self.p = [mock.patch.object(infra, "registro_efecto", return_value={}),
                  mock.patch.object(s52, "registro_efecto", return_value={
                      "scrapes": {"cortados_caidos": True}}),
                  mock.patch("time.sleep")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.td.cleanup()

    def registro(self):
        return [json.loads(x) for x in (self.d / "inyecciones.jsonl").read_text().splitlines()]


AUSENTE = {"ok": True, "activo": False, "ausente": True}
ACTIVO = {"ok": True, "activo": True, "ausente": False}


class Averia50(_Base):
    def test_inject(self):
        with mock.patch.object(s50.CORTE, "estado", return_value=AUSENTE), \
             mock.patch.object(s50.CORTE, "cortar", return_value={"codigo": 0}) as c, \
             mock.patch.object(infra, "alcanzable", side_effect=[True, False, False]):
            reg = s50.inject("r1", None, self.d)
        c.assert_called_once_with(s50.PLAZO_DEADMAN_S)
        self.assertTrue(reg["efecto"]["ok"])
        self.assertEqual(self.registro()[0]["run_id"], "r1")

    def test_inject_no_corta_con_restos_o_fog_caido(self):
        with mock.patch.object(s50.CORTE, "estado", return_value=ACTIVO), \
             mock.patch.object(s50.CORTE, "cortar") as c:
            with self.assertRaises(RuntimeError):
                s50.inject("r1", None, self.d)
        c.assert_not_called()
        with mock.patch.object(s50.CORTE, "estado", return_value=AUSENTE), \
             mock.patch.object(infra, "alcanzable", return_value=False), \
             mock.patch.object(s50.CORTE, "cortar") as c:
            with self.assertRaises(RuntimeError):
                s50.inject("r1", None, self.d)
        c.assert_not_called()

    def test_inject_si_fog_sigue_contestando_deshace(self):
        with mock.patch.object(s50.CORTE, "estado", return_value=AUSENTE), \
             mock.patch.object(s50.CORTE, "cortar", return_value={"codigo": 0}), \
             mock.patch.object(s50.CORTE, "quitar", return_value={"ok": True}) as q, \
             mock.patch.object(infra, "alcanzable", return_value=True), \
             mock.patch.object(s50, "PLAZO_EFECTO_S", 0.05):
            with self.assertRaises(RuntimeError):
                s50.inject("r1", None, self.d)
        q.assert_called_once()
        self.assertIn("deshacer", self.registro()[0])

    def test_presencia(self):
        casos = ((ACTIVO, False, True), (ACTIVO, True, False), (AUSENTE, False, False),
                 ({"ok": False, "activo": False, "ausente": False}, False, False))
        for est, api, ok in casos:
            with mock.patch.object(s50.CORTE, "estado", return_value=est), \
                 mock.patch.object(infra, "alcanzable", return_value=api):
                self.assertEqual(s50.verificar_activa(self.d)["ok"], ok, (est, api))

    def test_revert_quita_y_espera(self):
        with mock.patch.object(s50.CORTE, "quitar", return_value={"ok": True, "intentos": 1}), \
             mock.patch.object(infra, "esperar_vuelta",
                               return_value={"ok": True, "t_s": 74.0, "ultima": {}}) as ev:
            msg = s50.revert(self.d)
        ev.assert_called_once_with(s50.PLAZO_VUELTA_S)
        self.assertIn("74.0 s", msg)
        self.assertTrue(json.loads((self.d / "vuelta.json").read_text())["ok"])

    def test_revert_lanza_si_no_puede_quitar(self):
        with mock.patch.object(s50.CORTE, "quitar", return_value={"ok": False, "intentos": 3}), \
             mock.patch.object(infra, "esperar_vuelta") as ev:
            with self.assertRaises(RuntimeError):
                s50.revert(self.d)
        ev.assert_not_called()

    def test_retirada(self):
        for est, vuelta, ok in ((AUSENTE, True, True), (ACTIVO, True, False),
                                (AUSENTE, False, False)):
            with mock.patch.object(s50.CORTE, "estado", return_value=est), \
                 mock.patch.object(infra, "esperar_vuelta", return_value={"ok": vuelta}):
                self.assertEqual(s50.verificar_retirada(self.d)["ok"], ok)

    def test_corte_de_50(self):
        e, s = s50.CORTE.entrada, s50.CORTE.salida
        self.assertEqual(e[0], f"-i IF -s {infra.IP_MANAGEMENT} -p tcp --dport 22 -j RETURN")
        self.assertEqual(e[-1], "-i IF -j DROP")
        self.assertEqual(s[0], f"-o IF -d {infra.IP_MANAGEMENT} -p tcp --sport 22 -j RETURN")
        self.assertEqual(s[-1], "-o IF -j DROP")


class Averia51(_Base):
    BID = "0f8b3c1e-1111-2222-3333-444455556666"

    def test_inject(self):
        with mock.patch.object(infra, "vuelta", return_value={"ok": True}), \
             mock.patch.object(infra, "boot_id", return_value=self.BID), \
             mock.patch.object(nodo, "sudo", return_value=subprocess.CompletedProcess(
                 [], 0, "reinicio en 2 s", "")) as su, \
             mock.patch.object(infra, "alcanzable", side_effect=[True, False, False]):
            reg = s51.inject("r1", None, self.d)
        self.assertEqual(su.call_args.args[1], s51.SCRIPT_REINICIO)
        self.assertTrue(reg["caida"]["ok"])
        self.assertEqual(json.loads((self.d / "reinicio.json").read_text())["boot_id_antes"],
                         self.BID)

    def test_reinicio_ordenado(self):
        self.assertIn("systemctl reboot", s51.SCRIPT_REINICIO)
        self.assertIn("setsid", s51.SCRIPT_REINICIO)
        self.assertNotIn("-f", s51.SCRIPT_REINICIO.split())

    def test_inject_no_reinicia_si_fog_no_esta_entero_o_sin_boot_id(self):
        for vuelta, bid in (({"ok": False}, self.BID), ({"ok": True}, None)):
            with mock.patch.object(infra, "vuelta", return_value=vuelta), \
                 mock.patch.object(infra, "boot_id", return_value=bid), \
                 mock.patch.object(nodo, "sudo") as su:
                with self.assertRaises(RuntimeError):
                    s51.inject("r1", None, self.d)
            su.assert_not_called()

    def test_inject_lanza_si_no_cae(self):
        with mock.patch.object(infra, "vuelta", return_value={"ok": True}), \
             mock.patch.object(infra, "boot_id", return_value=self.BID), \
             mock.patch.object(nodo, "sudo", return_value=subprocess.CompletedProcess(
                 [], 0, "", "")), \
             mock.patch.object(infra, "alcanzable", return_value=True), \
             mock.patch.object(s51, "PLAZO_CAIDA_S", 0.05):
            with self.assertRaises(RuntimeError):
                s51.inject("r1", None, self.d)
        self.assertFalse(self.registro()[0]["caida"]["ok"])

    def test_presencia_es_que_fog_no_ha_vuelto(self):
        (self.d / "reinicio.json").write_text(json.dumps({"boot_id_antes": self.BID}))
        for vuelta_ok, activa in ((False, True), (True, False)):
            with mock.patch.object(infra, "vuelta", return_value={"ok": vuelta_ok}) as v:
                self.assertEqual(s51.verificar_activa(self.d)["ok"], activa)
            v.assert_called_once_with(self.BID, completa=False)

    def test_revert_espera_con_el_boot_id(self):
        (self.d / "reinicio.json").write_text(json.dumps({"boot_id_antes": self.BID}))
        with mock.patch.object(infra, "esperar_vuelta",
                               return_value={"ok": True, "t_s": 0.5, "ultima": {}}) as ev:
            msg = s51.revert(self.d)
        ev.assert_called_once_with(s51.PLAZO_VUELTA_S, self.BID)
        self.assertIn("de vuelta", msg)
        with mock.patch.object(infra, "esperar_vuelta",
                               return_value={"ok": True, "t_s": 0.5, "ultima": {}}) as ev:
            s51.revert(None)                                  # higiene: sin boot_id
        ev.assert_called_once_with(s51.PLAZO_VUELTA_S, None)

    def test_retirada(self):
        (self.d / "reinicio.json").write_text(json.dumps({"boot_id_antes": self.BID}))
        for ok in (True, False):
            with mock.patch.object(infra, "esperar_vuelta", return_value={"ok": ok}) as ev:
                self.assertEqual(s51.verificar_retirada(self.d)["ok"], ok)
            ev.assert_called_once_with(60, self.BID)


class Averia52(_Base):
    def test_scrapes(self):
        casos = (({"p0-remote-node-exporter": 0.0, "p0-remote-kube-state-metrics": 0.0,
                   "p0-remote-kubelet-cadvisor": 1.0, "p0-kepler": 0.0}, True, False),
                 ({"p0-remote-node-exporter": 1.0, "p0-remote-kube-state-metrics": 1.0,
                   "p0-remote-kubelet-cadvisor": 1.0, "p0-kepler": 0.0}, False, True),
                 ({"p0-remote-node-exporter": 0.0, "p0-remote-kube-state-metrics": 1.0,
                   "p0-remote-kubelet-cadvisor": 1.0}, False, False),
                 ({"error": "x"}, False, False))
        for up, caidos, arriba in casos:
            with mock.patch.object(infra, "up_por_job", return_value=up):
                s = s52.scrapes()
            self.assertEqual((s["cortados_caidos"], s["todos_arriba"]), (caidos, arriba), up)

    def test_corte_de_52(self):
        self.assertEqual(s52.CORTE.entrada, ["-i IF -p tcp --dport 31090 -j DROP",
                                             "-i IF -p tcp --dport 31091 -j DROP",
                                             "-i IF -p tcp --dport 31002 -j DROP"])
        self.assertEqual(s52.CORTE.salida, [])
        self.assertEqual([t for t, _, _ in s52.CORTE.enganches()], ["raw"])
        self.assertNotIn(6443, s52.PUERTOS.values())               # cAdvisor y kubectl siguen
        for j in s52.JOBS_EXIGIDOS:
            self.assertIn(j, s52.PUERTOS)

    def test_inject(self):
        with mock.patch.object(s52.CORTE, "estado", return_value=AUSENTE), \
             mock.patch.object(s52.CORTE, "cortar", return_value={"codigo": 0}), \
             mock.patch.object(s52, "scrapes", return_value={"cortados_caidos": True,
                                                              "todos_arriba": False}):
            reg = s52.inject("r1", None, self.d)
        self.assertTrue(reg["efecto"]["ok"])

    def test_inject_deshace_si_los_scrapes_siguen(self):
        with mock.patch.object(s52.CORTE, "estado", return_value=AUSENTE), \
             mock.patch.object(s52.CORTE, "cortar", return_value={"codigo": 0}), \
             mock.patch.object(s52.CORTE, "quitar", return_value={"ok": True}) as q, \
             mock.patch.object(s52, "scrapes", return_value={"cortados_caidos": False,
                                                              "todos_arriba": True}), \
             mock.patch.object(s52, "PLAZO_EFECTO_S", 0):
            with self.assertRaises(RuntimeError):
                s52.inject("r1", None, self.d)
        q.assert_called_once()

    def test_presencia(self):
        for est, caidos, ok in ((ACTIVO, True, True), (ACTIVO, False, False),
                                (AUSENTE, True, False)):
            with mock.patch.object(s52.CORTE, "estado", return_value=est), \
                 mock.patch.object(s52, "registro_efecto",
                                   return_value={"scrapes": {"cortados_caidos": caidos}}):
                self.assertEqual(s52.verificar_activa(self.d)["ok"], ok)

    def test_revert_y_retirada(self):
        arriba = {"cortados_caidos": False, "todos_arriba": True}
        with mock.patch.object(s52.CORTE, "quitar", return_value={"ok": True, "intentos": 1}), \
             mock.patch.object(s52, "scrapes", return_value=arriba):
            self.assertIn("arriba", s52.revert(self.d))
        with mock.patch.object(s52.CORTE, "estado", return_value=AUSENTE), \
             mock.patch.object(s52, "scrapes", return_value=arriba):
            self.assertTrue(s52.verificar_retirada(self.d)["ok"])
        with mock.patch.object(s52.CORTE, "estado", return_value=AUSENTE), \
             mock.patch.object(s52, "scrapes", return_value={**arriba, "todos_arriba": False}), \
             mock.patch.object(s52, "_esperar", return_value={"ok": False}):
            self.assertFalse(s52.verificar_retirada(self.d)["ok"])
        with mock.patch.object(s52.CORTE, "quitar", return_value={"ok": False, "intentos": 3}):
            with self.assertRaises(RuntimeError):
                s52.revert(self.d)


if __name__ == "__main__":
    unittest.main()
