"""Pruebas de las reglas de P1 como herramienta (evaluar_reglas.py). Sin testbed y sin red."""
import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
for p in (RAIZ / "validation", RAIZ):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import json_schema_subset  # noqa: E402

from herramientas import evaluar_reglas as er  # noqa: E402

SANO = json.loads((Path(__file__).parent / "xk_sano.json").read_text(encoding="utf-8"))
ESQUEMA = json.loads(er.ESQUEMA.read_text(encoding="utf-8"))
T0 = datetime.fromisoformat(SANO["observed_at"])


def xk(n=0, sin_dato=(), **valores):
    """El X_k sano de la muestra, n ciclos de 10 s después, con los valores que se pidan."""
    x = copy.deepcopy(SANO)
    x["observed_at"] = (T0 + timedelta(seconds=10 * n)).isoformat()
    vistos = set()
    for o in x["prometheus"]["observations"]:
        if o["metric"] in valores:
            o.update(value=valores[o["metric"]], status="OK")
            vistos.add(o["metric"])
        if o["metric"] in sin_dato:
            o.update(value=None, status="NO_DATA", series=[])
    assert vistos == set(valores), set(valores) - vistos
    return x


def propuestas(c):
    return er._decision(c)["propuestas"]


def reglas(c):
    return [er._corta(r["regla"]) for r in c["reglas"]]


class Base(unittest.TestCase):
    def ev(self, version):
        e = er.Evaluador(version)
        self.addCleanup(e.cerrar)
        return e

    def valida(self, c, e):
        r = er.a_respuesta(c, e.config)
        self.assertEqual(json_schema_subset.validate(r, ESQUEMA), [])
        return r


class CopiaCongelada(Base):
    def test_no_ha_cambiado(self):
        lineas = (er.DIR_REGLAS / "SHA256SUMS").read_text().split("\n")
        huellas = {n: h for h, n in (x.split() for x in lineas if x)}
        self.assertEqual(set(huellas), set(er.FICHEROS))
        for n, h in huellas.items():
            self.assertEqual(hashlib.sha256((er.DIR_REGLAS / n).read_bytes()).hexdigest(), h, n)

    def test_siempre_en_sombra_y_sin_comandos_ni_red(self):
        self.assertIs(er.cargar_config()["execution"]["actuation_enabled"], False)
        p1 = er.cargar_p1()
        for modulo, nombre in (("actions_executor", "subprocess"), ("derived_metrics", "requests"),
                               ("derived_metrics", "socket"), ("prometheus_data", "requests")):
            with self.assertRaises(RuntimeError):
                getattr(p1[modulo], nombre).run

    def test_no_se_mezcla_con_el_colector(self):
        """El colector tiene otro prometheus_data.py: cada uno se queda con el suyo."""
        otro = object()
        with mock.patch.dict(sys.modules, {"prometheus_data": otro}), \
                mock.patch.object(er, "_p1", None):
            p1 = er.cargar_p1()
            self.assertIs(sys.modules["prometheus_data"], otro)
            self.assertEqual(Path(p1["prometheus_data"].__file__).parent, er.DIR_REGLAS)
        self.assertNotIn("controller_core", sys.modules)
        self.assertNotIn(str(er.DIR_REGLAS), sys.path)

    def test_si_falta_un_fichero_es_pieza_pendiente(self):
        with mock.patch.object(er, "_p1", None), \
                mock.patch.object(er, "DIR_REGLAS", Path("/no/existe")):
            with self.assertRaises(er.PiezaPendiente):
                er.cargar_p1()


class DosVersiones(Base):
    def test_solo_cambian_los_umbrales_de_latencia(self):
        antes, despues = er._yaml("rules.yaml"), er.adaptar_reglas(er._yaml("rules.yaml"))
        cambios = []

        def comparar(a, b):
            if isinstance(a, dict):
                self.assertEqual(set(a), set(b))
                for k in a:
                    if a[k] != b[k] and not isinstance(a[k], (dict, list)):
                        cambios.append((a.get("metric_ref"), k, a[k], b[k]))
                    comparar(a[k], b[k])
            elif isinstance(a, list):
                self.assertEqual(len(a), len(b))
                for x, y in zip(a, b):
                    comparar(x, y)

        comparar(antes, despues)
        self.assertEqual(set(cambios), {("latency_ms", "value", 100, 300)})
        self.assertEqual(len(cambios), 5)       # C01, D01, G01, H01 y H02

    def test_sistema_sano(self):
        e = self.ev("adaptada")
        c = e.ciclo(xk(target_latency_ms=150.0, client_latency_ms=150.0))
        self.assertEqual((c["reglas"], c["acciones"], c["alertas"]), ([], [], []))
        r = self.valida(c, e)
        self.assertFalse(r["hay_problema"])
        self.assertEqual(r["accion_propuesta"]["comandos"], [])
        self.assertIsNone(r["componente_afectado"])

    def test_latencia(self):
        for ms, tal_cual, adaptada in ((90.0, False, False), (200.0, True, False),
                                       (350.0, True, True)):
            for version, esperado in (("tal_cual", tal_cual), ("adaptada", adaptada)):
                c = self.ev(version).ciclo(xk(target_latency_ms=ms, client_latency_ms=50.0))
                self.assertEqual("G01" in reglas(c), esperado, (ms, version))

    def test_kepler_solo_cuenta_tal_cual(self):
        caido = dict(target_latency_ms=90.0, client_latency_ms=90.0, target_power_watts=15.0,
                     fog_kepler_up=0, fog_power_watts=500.0)
        c = self.ev("tal_cual").ciclo(xk(**caido))
        self.assertIn("B03", reglas(c))
        self.assertIn("A02", reglas(c))
        self.assertEqual(self.ev("adaptada").ciclo(xk(**caido))["reglas"], [])

    def test_el_client_es_el_de_edge(self):
        x = xk(client_success_rate=40.0)
        self.assertEqual(self.ev("tal_cual").ciclo(x)["workloads"]["client"]["cluster"], "cloud")
        self.assertEqual(self.ev("adaptada").ciclo(x)["workloads"]["client"]["cluster"], "edge")

    def test_sin_el_client_de_edge_no_se_toma_el_de_cloud(self):
        x = xk()
        for o in x["prometheus"]["observations"]:
            if o["metric"] in er.ETIQUETAS_CLIENT and o.get("series"):
                o["series"] = [s for s in o["series"] if s["labels"]["cluster"] == "cloud"]
        self.assertIsNone(self.ev("adaptada").ciclo(x)["workloads"]["client"]["cluster"])

    def test_adaptar_no_toca_el_original(self):
        x = xk(target_power_watts=15.0)
        antes = json.dumps(x)
        self.ev("adaptada").ciclo(x)
        self.assertEqual(json.dumps(x), antes)


class Decisiones(Base):
    def test_target_roto_propone_reiniciar_y_no_ejecuta(self):
        for version in er.VERSIONES:
            e = self.ev(version)
            c = e.ciclo(xk(target_success_rate=40.0))
            self.assertEqual(propuestas(c), ["RESTART_WORKLOAD:target"])
            r = self.valida(c, e)
            self.assertTrue(r["hay_problema"])
            self.assertEqual(r["gravedad"], "alta")
            self.assertEqual(r["componente_afectado"]["nombre"], "http-workload-target")
            self.assertEqual(r["componente_afectado"]["cluster"], "fog")
            self.assertEqual(len(r["accion_propuesta"]["comandos"]), 1)
            self.assertIn("rollout restart deployment/http-workload-target",
                          r["accion_propuesta"]["comandos"][0])

    def test_la_escalera_no_pasa_del_primer_peldano(self):
        """Nada se ejecuta, así que no hay reinicio reciente que abra C01, C02, D01 ni B04."""
        e = self.ev("adaptada")
        tipos = set()
        for n in range(60):
            c = e.ciclo(xk(n, target_success_rate=40.0, target_pod_cpu_usage_ratio=0.99))
            tipos |= {a["tipo"] for a in c["acciones"]}
        self.assertEqual(tipos, {"RESTART_WORKLOAD"})

    def test_si_algo_se_ejecutara_revienta(self):
        with self.assertRaises(RuntimeError):
            er.Evaluador._accion({"action_type": "RESTART_WORKLOAD", "executed": True}, {})

    def test_bloqueo_con_histeresis_y_hora_del_xk(self):
        """A01 bloquea desde la primera muestra, avisa al confirmarse (3 muestras y 20 s) y no se
        suelta con una muestra sana. Las horas son las del X_k: la prueba dura milisegundos."""
        e = self.ev("adaptada")
        mal = dict(fog_node_ready=0, target_success_rate=40.0)
        c = e.ciclo(xk(0, **mal))
        self.assertEqual(er._decision(c)["bloqueadas"], ["RESTART_WORKLOAD:target"])
        self.assertEqual(c["alertas"], [])
        r = self.valida(c, e)
        self.assertEqual(r["accion_propuesta"]["comandos"], [])
        self.assertIn("Blocked", r["alternativas_descartadas"][0]["motivo"])
        e.ciclo(xk(1, **mal))
        c = e.ciclo(xk(2, **mal))
        self.assertEqual([a["regla"][:3] for a in c["alertas"]], ["A01"])
        self.assertEqual(self.valida(c, e)["gravedad"], "critica")
        c = e.ciclo(xk(3, target_success_rate=40.0))
        self.assertEqual(propuestas(c), [])
        for n in range(4, 12):
            c = e.ciclo(xk(n, target_success_rate=40.0))
        self.assertEqual(propuestas(c), ["RESTART_WORKLOAD:target"])

    def test_solo_bloqueo_provisional_no_es_un_problema(self):
        e = self.ev("adaptada")
        r = self.valida(e.ciclo(xk(fog_node_ready=0)), e)
        self.assertFalse(r["hay_problema"])
        self.assertIn("provisional", r["resumen"])

    def test_alerta_de_cluster_sin_workload(self):
        e = self.ev("adaptada")
        for n in range(3):
            c = e.ciclo(xk(n, fog_node_ready=0))
        comp = self.valida(c, e)["componente_afectado"]
        self.assertEqual((comp["tipo"], comp["cluster"]), ("Cluster", "fog"))

    def test_e01_no_evaluable_solo_cuando_falta_para_decidir(self):
        e = self.ev("adaptada")
        self.assertEqual(e.ciclo(xk(0))["e01_no_evaluable"], [])
        self.assertEqual(e.ciclo(xk(1, target_success_rate=60.0))["e01_no_evaluable"], [])
        c = e.ciclo(xk(2, target_success_rate=10.0))
        self.assertEqual(c["e01_no_evaluable"], ["target"])
        self.assertIn("E01", self.valida(c, e)["informacion_que_faltaria"][0])
        self.assertNotIn("E01", reglas(c))

    def test_metricas_perdidas(self):
        e = self.ev("adaptada")
        perdidas = [o["metric"] for o in SANO["prometheus"]["observations"]]
        for n in range(3):
            c = e.ciclo(xk(n, sin_dato=perdidas))
        self.assertEqual(c["errores_reglas"], [])
        self.valida(c, e)

    def test_un_run_no_hereda_nada_del_anterior(self):
        a, b = self.ev("adaptada"), self.ev("adaptada")
        for n in range(3):
            a.ciclo(xk(n, fog_node_ready=0))
        self.assertEqual(b.ciclo(xk(3))["reglas"], [])


class Contrato(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.run_dir = self.base / "campanas" / "s2" / "run_001"
        (self.run_dir / "xk").mkdir(parents=True)

    def grabar(self, n, **valores):
        nombre = f"{(T0 + timedelta(seconds=10 * n)):%Y%m%dT%H%M%S}.000Z_{n:08x}.json"
        (self.run_dir / "xk" / nombre).write_text(json.dumps(xk(n, **valores)), encoding="utf-8")
        return nombre

    def invocar(self, h, instante):
        d = self.run_dir / h.nombre / instante
        d.mkdir(parents=True)
        return d, h.invocar(instante=instante, hora_utc="", inicio_guardia_utc="", dir_instante=d,
                            limite_s=300, cancelar=threading.Event())

    def test_en_vivo(self):
        h = er.ReglasP1()
        h.preparar(self.run_dir / h.nombre)
        ficha = json.loads((self.run_dir / h.nombre / "herramienta.json").read_text())
        self.assertEqual((ficha["modo"], ficha["actua"]), ("en_vivo", False))
        _, r = self.invocar(h, "sin_xk")
        self.assertEqual((r["estado"], r["respuesta"]), ("ERROR", None))
        for n in range(3):
            self.grabar(n, target_latency_ms=90.0, client_latency_ms=90.0)
        d, r = self.invocar(h, "base")
        self.assertEqual((r["estado"], r["ciclos_nuevos"]), ("COMPLETADA", 3))
        self.assertFalse(r["respuesta"]["hay_problema"])
        self.assertEqual(len((d / "transcripcion.jsonl").read_text().splitlines()), 6)
        self.assertTrue((d / "respuesta_tal_cual.json").is_file())
        self.grabar(3, target_success_rate=40.0)
        (self.run_dir / "xk" / "99999999T000000.000Z_roto.json").write_text("{")
        _, r = self.invocar(h, "t030")
        self.assertEqual(r["ciclos_nuevos"], 1)
        self.assertEqual(r["decision"]["adaptada"]["propuestas"], ["RESTART_WORKLOAD:target"])
        self.assertTrue(r["validacion_tal_cual"]["ok"])
        fin = h.cerrar()
        self.assertEqual((fin["ciclos"], len(fin["ilegibles"])), (4, 1))
        self.assertEqual(h.cerrar(), {"ciclos": 0})

    def _run_terminado(self):
        a = self.grabar(0, target_latency_ms=90.0, client_latency_ms=90.0)
        b = self.grabar(1, target_success_rate=40.0)
        self.grabar(2, target_latency_ms=90.0, client_latency_ms=90.0)
        comun = {"offset_s": None, "averia_activa": False}
        (self.run_dir / "run.json").write_text(json.dumps({
            "estado": "COMPLETADO", "instantes": [
                {"instante": "base", "xk_ref": f"xk/{a}", **comun},
                {"instante": "t030", "xk_ref": f"xk/{b}", **comun},
                {"instante": "t120", "xk_ref": None, **comun}]}), encoding="utf-8")

    def main(self, *args):
        with mock.patch.object(er, "campana_en_marcha", lambda: None), \
                mock.patch.object(er.os, "nice", lambda n: 0), mock.patch("builtins.print"):
            return er.main(list(args), campanas=self.base / "campanas")

    def test_sobre_un_run_grabado(self):
        self._run_terminado()
        antes = {p: p.read_bytes() for p in self.run_dir.rglob("*") if p.is_file()}
        self.assertEqual(self.main("s2"), 0)
        d = self.run_dir / "reglas_p1"
        self.assertEqual({p.name for p in d.iterdir()},
                         {"herramienta.json", "sesion.json", "ciclos_finales.jsonl", "base", "t030"})
        for instante, problema in (("base", False), ("t030", True)):
            r = json.loads((d / instante / "respuesta.json").read_text())
            meta = json.loads((d / instante / "meta.json").read_text())
            self.assertIs(r["hay_problema"], problema)      # no ve los X_k posteriores
            self.assertEqual((meta["estado"], meta["ciclos_nuevos"]), ("COMPLETADA", 1))
            self.assertTrue(meta["validacion"]["ok"])
        self.assertEqual(len((d / "ciclos_finales.jsonl").read_text().splitlines()), 2)
        for p, contenido in antes.items():
            self.assertEqual(p.read_bytes(), contenido, p)
        self.assertEqual(list(self.run_dir.glob(".reglas_p1*")), [])
        filas = (self.base / "campanas" / "reglas_p1_resumen.csv").read_text().splitlines()
        self.assertEqual(len(filas), 1 + 4)

    def test_no_repite_y_rehacer_respeta_lo_contestado_en_vivo(self):
        self._run_terminado()
        self.main("s2/run_001")
        marca = self.run_dir / "reglas_p1" / "marca"
        marca.touch()
        self.main("--todos")
        self.assertTrue(marca.exists())
        self.main("--todos", "--rehacer")
        self.assertFalse(marca.exists())
        ficha = self.run_dir / "reglas_p1" / "herramienta.json"
        ficha.write_text(ficha.read_text().replace("sobre_xk_grabados", "en_vivo"))
        marca.touch()
        self.main("--todos", "--rehacer")
        self.assertTrue(marca.exists())

    def test_en_otra_carpeta_no_escribe_en_las_campanas(self):
        self._run_terminado()
        self.assertEqual(self.main("s2", "--en", str(self.base / "otra")), 0)
        self.assertFalse((self.run_dir / "reglas_p1").exists())
        self.assertTrue((self.base / "otra/s2/run_001/reglas_p1/base/respuesta.json").is_file())

    def test_un_fallo_no_deja_restos(self):
        self._run_terminado()
        with mock.patch.object(er.ReglasP1, "responder", side_effect=RuntimeError("x")):
            self.assertEqual(self.main("s2"), 1)
        self.assertEqual([p.name for p in self.run_dir.iterdir() if "reglas" in p.name], [])

    def test_no_arranca_con_una_campana_en_marcha(self):
        with mock.patch.object(er, "campana_en_marcha", lambda: "pid 1"), \
                mock.patch("builtins.print"):
            self.assertEqual(er.main(["--todos"], campanas=self.base), 2)


if __name__ == "__main__":
    unittest.main()
