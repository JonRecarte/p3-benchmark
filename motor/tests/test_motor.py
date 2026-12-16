"""Pruebas del motor con piezas FALSAS: no tocan el testbed, ni Prometheus, ni Claude Code.

Ejecutar:  cd motor/tests && /usr/bin/python3 -m unittest discover -s .
"""
import csv
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from motor import almacen, eventos, run_campaign  # noqa: E402
from motor.almacen import iso as iso_  # noqa: E402
from motor.run_libre import Opciones, RetiradaInsegura, ejecutar_run  # noqa: E402

INSTANTES_RAPIDOS = (("t030", 0.05), ("t120", 0.10), ("t300", 0.15))

RESPUESTA_VALIDA = {
    "hay_problema": True, "resumen": "target saturado",
    "diagnostico": {"descripcion": "d", "causa_probable": "c",
                    "evidencias": [{"fuente": "kubectl top", "dato": "320m"}]},
    "componente_afectado": {"cluster": "fog", "namespace": "p0-app", "tipo": "Deployment",
                            "nombre": "http-workload-target"},
    "gravedad": "alta",
    "accion_propuesta": {"resumen": "escalar", "comandos": ["kubectl --context fog scale ..."],
                         "secuencia": [{"paso": 1, "accion": "escalar", "comandos": [],
                                        "comprobacion": "c", "si_no_mejora": "s"}]},
    "alternativas_descartadas": [], "razonamiento": "r", "confianza": 0.8,
    "informacion_que_faltaria": [], "consultas": [{"consulta": "q", "hallazgo": "h"}],
}


class EscenarioFalso:
    AVERIA_ID = 99
    NOMBRE = "avería de prueba"
    CLUSTER = "fog"
    T_MAX_SEGURIDAD_S = 60

    def __init__(self, activa=True, retirada_ok=True, interrumpir_en=None):
        self.llamadas = []
        self.activa = activa
        self.retirada_ok = retirada_ok
        self.interrumpir_en = interrumpir_en
        self.n_verif = 0

    def inject(self, run_id, params=None, estado_dir=None):
        self.llamadas.append("inject")
        (Path(estado_dir) / "inyecciones.jsonl").write_text("{}\n")
        return {"run_id": run_id, "params": params}

    def verificar_activa(self, estado_dir=None):
        self.llamadas.append("verificar_activa")
        self.n_verif += 1
        if self.interrumpir_en == self.n_verif:
            raise KeyboardInterrupt
        return {"ok": self.activa, "evidencia": {}}

    def revert(self, estado_dir=None):
        self.llamadas.append("revert" if estado_dir else "revert_higiene")
        return "retirada"

    def verificar_retirada(self, estado_dir=None):
        self.llamadas.append("verificar_retirada")
        return {"ok": self.retirada_ok, "evidencia": {}}


class EscenarioTransitorio(EscenarioFalso):
    """Avería transitoria de prueba: activa durante `dura` s desde la inyección (instantes
    rápidos: t030=0,05 · t120=0,10 · t300=0,15). `real` = cuánto dura de verdad."""
    PERSISTENCIA = "transitoria"

    def __init__(self, dura=0.08, real=None, lento=0.0, **kw):
        super().__init__(**kw)
        self.dura = dura
        self.real = dura if real is None else real
        self.lento = lento            # lo que tarda inject() DESPUÉS de arrancar la avería
        self.t_inject = None

    def duracion_s(self, params=None):
        return self.dura

    def inject(self, run_id, params=None, estado_dir=None):
        import time as _t
        self.t_inject = _t.monotonic()
        _t.sleep(self.lento)
        return super().inject(run_id, params, estado_dir)

    def verificar_activa(self, estado_dir=None):
        import time as _t
        self.llamadas.append("verificar_activa")
        return {"ok": _t.monotonic() - self.t_inject < self.real, "evidencia": {}}


class EscenarioConPreparacion(EscenarioFalso):
    """Avería con condición previa (como s4): preparar() antes de la guardia."""

    def __init__(self, preparar_falla=False, **kw):
        super().__init__(**kw)
        self.preparar_falla = preparar_falla
        self.t_preparar = None

    def preparar(self, params=None):
        self.llamadas.append("preparar")
        self.t_preparar = almacen.ahora()
        if self.preparar_falla:
            raise RuntimeError("no cabe")
        return {"ocupado_m": 2700}


class HerramientaFalsa:
    nombre = "falsa"

    def __init__(self, respuesta=RESPUESTA_VALIDA, estado="COMPLETADA", fallar=False, orden=None):
        self.respuesta = respuesta
        self.estado = estado
        self.fallar = fallar
        self.instantes = []
        self.limites = []
        self.guardias = []
        self.orden = orden if orden is not None else []

    def cerrar(self):
        self.orden.append("cerrar")
        return {"preguntas": len(self.instantes)}

    def preparar(self, dir_herramienta):
        almacen.escribir_json(dir_herramienta / "herramienta.json", {"version": "0"})

    def invocar(self, *, instante, hora_utc, inicio_guardia_utc, dir_instante, limite_s, cancelar):
        self.instantes.append(instante)
        self.limites.append(limite_s)
        self.guardias.append((inicio_guardia_utc, hora_utc))
        if self.fallar:
            raise RuntimeError("adaptador roto")
        (dir_instante / "transcripcion.jsonl").write_text('{"type":"result"}\n')
        return {"estado": self.estado, "respuesta": self.respuesta, "duracion_s": 0.01,
                "n_comandos": 3, "n_denegados": 0, "tokens": {"entrada": 10, "salida": 5},
                "cuota": {"uso_5h": 0.1, "uso_7d": 0.2}, "modelo": "falso"}


class GrabadorFalso:
    def __init__(self):
        self.n = 0
        self.activo = False

    def iniciar(self, dir_xk):
        dir_xk.mkdir()
        self.activo = True

    def ultimo(self):
        self.n += 1
        return f"xk_{self.n:03d}.json"

    def parar(self):
        self.activo = False
        return {"capturas": self.n}


class SaludFalsa:
    """`cae_en`: número de la comprobación de clusters (1 = tras la línea base, 2 = antes de
    t030, …, 5 = tras la última pregunta) en la que un cluster aparece caído."""

    def __init__(self, sana=True, cae_en=None):
        self.sana = sana
        self.cae_en = cae_en
        self.desdes = []            # ventana pedida en cada comprobación de clusters
        self.tolerados = []         # `tolerados` recibido en cada comprobación (None si no)
        self.cortados = []          # `cortados` recibido en cada comprobación (None si no)
        self.t_porton = []
        self.replicas = []          # `replicas` recibido en cada portón (None si no)

    def porton(self, escenario, log, replicas=None):
        self.t_porton.append(almacen.ahora())
        self.replicas.append(replicas)
        return self.sana, {"falso": True}

    def esperar_linea_base(self, escenario, log):
        return self.sana, {"falso": True}

    def clusters_arriba(self, desde_s, log, tolerados=None, cortados=None):
        self.desdes.append(desde_s)
        self.tolerados.append(tolerados)
        self.cortados.append(cortados)
        if self.cae_en == len(self.desdes):
            return False, {"ok": False, "problemas": ["cloud CAÍDO: prueba"]}
        return True, {"ok": True}


class BaseMotor(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p3motor_"))
        self.dir_esc = almacen.dir_escenario("s99", self.tmp)
        self.diario = almacen.Diario(self.dir_esc / "diario.log")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def correr(self, escenario=None, herramienta=None, salud=None, grabador=None, **op):
        self.escenario = escenario or EscenarioFalso()
        self.herramienta = herramienta or HerramientaFalsa()
        self.grabador = grabador or GrabadorFalso()
        self.salud = salud or SaludFalsa()
        opciones = Opciones(instantes=INSTANTES_RAPIDOS, limite_s=1, margen_s=1,
                            lanzamiento={"id": "prueba"}, **op)
        return ejecutar_run(self.escenario, "s99", [self.herramienta], self.grabador,
                            self.salud, self.dir_esc, self.diario, opciones)

    def filas(self):
        with open(self.dir_esc / "resumen.csv", encoding="utf-8") as f:
            return list(csv.DictReader(f))


class EscenarioConHueco(EscenarioFalso):
    HUECO_METRICAS_TOLERADO_S = {"fog": 180}


class HuecoTolerado(BaseMotor):
    """07-12-2026: el hueco de métricas que provoca la avería en su cluster se pasa a la salud
    solo en las comprobaciones de después de inyectar."""

    def test_solo_tras_la_inyeccion(self):
        res = self.correr(escenario=EscenarioConHueco())
        self.assertEqual(res.estado, "COMPLETADO")
        self.assertEqual(self.salud.tolerados,
                         [None] + [{"fog": 180}] * 4)     # línea base · t030 t120 t300 cierre

    def test_sin_declararlo_no_cambia_nada(self):
        self.correr()
        self.assertEqual(self.salud.tolerados, [None] * 5)

    def test_sin_averia_no_se_tolera(self):
        self.correr(escenario=EscenarioConHueco(), sin_averia=True)
        self.assertEqual(self.salud.tolerados, [None] * 5)


class EscenarioQueCorta(EscenarioFalso):
    SCRAPES_CORTADOS = {"fog": "todos"}


class ScrapesCortados(BaseMotor):
    """10-12-2026 (averías 50–52): los scrapes que la avería corta a propósito se pasan a la salud
    solo tras la inyección, y lo de antes se comprueba entero justo antes de inyectar."""

    def test_solo_tras_la_inyeccion_y_una_comprobacion_antes(self):
        res = self.correr(escenario=EscenarioQueCorta())
        self.assertEqual(res.estado, "COMPLETADO", res.motivo)
        # línea base · antes de inyectar · t030 t120 t300 cierre
        self.assertEqual(self.salud.cortados, [None, None] + [{"fog": "todos"}] * 4)
        run = json.loads((res.run_dir / "run.json").read_text())
        self.assertEqual([c["antes_de"] for c in run["clusters"]][0], "inyección")
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual(averia["scrapes_cortados"], {"fog": "todos"})

    def test_caida_antes_de_inyectar_anula_sin_inyectar(self):
        esc = EscenarioQueCorta()
        res = self.correr(escenario=esc, salud=SaludFalsa(cae_en=2))
        self.assertEqual(res.estado, "INVALIDO")
        self.assertIn("inyección", res.motivo)
        self.assertNotIn("inject", esc.llamadas)
        self.assertIn("revert", esc.llamadas)           # la retirada es idempotente: se hace

    def test_sin_declararlo_no_cambia_nada(self):
        self.correr()
        self.assertEqual(self.salud.cortados, [None] * 5)

    def test_sin_averia_no_se_corta_nada(self):
        self.correr(escenario=EscenarioQueCorta(), sin_averia=True)
        self.assertEqual(self.salud.cortados, [None] * 5)


class RunCompleto(BaseMotor):
    def test_estructura_y_orden(self):
        esc = EscenarioFalso()
        res = self.correr(escenario=esc, herramienta=HerramientaFalsa(orden=esc.llamadas))
        self.assertEqual(res.estado, "COMPLETADO")
        run = res.run_dir
        self.assertEqual(run.name, "run_001")
        # una sesión por run: se cierra ANTES de retirar la avería
        self.assertEqual(self.escenario.llamadas,
                         ["revert_higiene", "inject", "verificar_activa", "verificar_activa",
                          "verificar_activa", "cerrar", "revert", "verificar_retirada"])
        self.assertEqual(self.herramienta.instantes, ["base", "t030", "t120", "t300"])
        # el mismo límite (red de seguridad) para todas las preguntas, base incluida
        self.assertEqual(self.herramienta.limites, [1, 1, 1, 1])
        for f in ("run.json", "averia/averia.json", "averia/inyecciones.jsonl",
                  "falsa/herramienta.json"):
            self.assertTrue((run / f).is_file(), f)
        for inst in ("base", "t030", "t120", "t300"):
            for f in ("respuesta.json", "meta.json", "transcripcion.jsonl"):
                self.assertTrue((run / "falsa" / inst / f).is_file(), f"{inst}/{f}")
        meta = json.loads((run / "falsa" / "t120" / "meta.json").read_text())
        self.assertEqual(meta["estado"], "COMPLETADA")
        self.assertTrue(meta["validacion"]["ok"])
        self.assertTrue(meta["averia_activa"])
        self.assertTrue(meta["xk_ref"].startswith("xk/"))
        self.assertIn("transcripcion.jsonl", meta["sha256"])
        base = json.loads((run / "falsa" / "base" / "meta.json").read_text())
        self.assertFalse(base["averia_activa"])
        run_json = json.loads((run / "run.json").read_text())
        self.assertEqual(run_json["estado"], "COMPLETADO")
        self.assertTrue(run_json["retirada_ok"])
        self.assertEqual(run_json["sesiones"], {"falsa": {"preguntas": 4}})
        self.assertEqual([c["instante"] for c in run_json["instantes"]],
                         ["base", "t030", "t120", "t300"])
        self.assertEqual(run_json["limite_s"], 1)
        self.assertNotIn("limite_base_s", run_json)
        self.assertEqual([c["limite_s"] for c in run_json["instantes"]], [1, 1, 1, 1])
        self.assertEqual(base["limite_s"], 1)
        self.assertFalse(self.grabador.activo)
        averia = json.loads((run / "averia" / "averia.json").read_text())
        self.assertEqual(len(averia["verificaciones"]), 3)
        self.assertTrue(averia["retirada"]["ok"])
        # clusters: tras la línea base, antes de t030/t120/t300 y tras la última pregunta
        self.assertEqual(len(self.salud.desdes), 5)
        self.assertTrue(run_json["salud_antes"]["clusters"]["ok"])
        self.assertEqual([c["antes_de"] for c in run_json["clusters"]],
                         ["t030", "t120", "t300", "cierre"])
        self.assertNotIn("cluster_caido", run_json)

    def test_inicio_de_la_guardia(self):
        """Runs independientes: la misma hora de inicio de guardia en las 4 preguntas, fijada
        antes del portón y anterior a todas las preguntas."""
        res = self.correr()
        run_json = json.loads((res.run_dir / "run.json").read_text())
        guardias = {g for g, _ in self.herramienta.guardias}
        self.assertEqual(len(self.herramienta.guardias), 4)
        self.assertEqual(len(guardias), 1)
        inicio = run_json["inicio_guardia"]
        self.assertEqual(guardias.pop(), inicio[:19].replace("T", " "))
        self.assertLessEqual(inicio, iso_(self.salud.t_porton[0]))
        for c in run_json["instantes"]:
            self.assertEqual(c["inicio_guardia"], inicio)
            self.assertLessEqual(inicio, c["hora_real"])

    def test_resumen_csv(self):
        self.correr()
        filas = self.filas()
        self.assertEqual([f["instante"] for f in filas], ["base", "t030", "t120", "t300"])
        self.assertEqual(filas[1]["hay_problema"], "True")
        self.assertEqual(filas[1]["cluster"], "fog")
        self.assertEqual(filas[1]["n_comandos_propuestos"], "1")
        self.assertEqual(filas[1]["uso_5h"], "0.1")
        self.assertEqual(filas[0]["estado_run"], "COMPLETADO")

    def test_herramienta_lenta_no_se_corta_ni_se_solapa(self):
        """Instantes «no antes de»: si una respuesta tarda más que el hueco hasta el instante
        siguiente, la pregunta siguiente espera a que acabe (con retraso) y nada se corta."""
        import time as _t
        tramos = []

        class Lenta(HerramientaFalsa):
            def invocar(self, **kw):
                t0 = _t.monotonic()
                _t.sleep(0.2)                       # > hueco entre instantes (0,05 s)
                r = super().invocar(**kw)
                tramos.append((t0, _t.monotonic()))
                return r

        res = self.correr(herramienta=Lenta())
        self.assertEqual(res.estado, "COMPLETADO")
        metas = [json.loads((res.run_dir / "falsa" / i / "meta.json").read_text())
                 for i in ("base", "t030", "t120", "t300")]
        self.assertEqual([m["estado"] for m in metas], ["COMPLETADA"] * 4)
        for (_, fin), (ini, _) in zip(tramos, tramos[1:]):
            self.assertGreaterEqual(ini, fin)        # nunca se solapan
        self.assertGreater(metas[2]["retraso_s"] or 0, 0)   # t120 sale tarde, no se pierde

    def test_numeracion_seguida(self):
        self.correr()
        res = self.correr()
        self.assertEqual(res.run_dir.name, "run_002")
        self.assertEqual(len(self.filas()), 8)


class Fallos(BaseMotor):
    def test_respuesta_invalida(self):
        mala = dict(RESPUESTA_VALIDA, gravedad="enorme")
        res = self.correr(herramienta=HerramientaFalsa(respuesta=mala))
        meta = json.loads((res.run_dir / "falsa" / "t030" / "meta.json").read_text())
        self.assertEqual(meta["estado"], "FORMATO_INVALIDO")
        self.assertFalse(meta["validacion"]["ok"])
        self.assertEqual(res.estado, "COMPLETADO")     # un fallo de la herramienta es un dato

    def test_sin_respuesta(self):
        res = self.correr(herramienta=HerramientaFalsa(respuesta=None, estado="TIMEOUT"))
        meta = json.loads((res.run_dir / "falsa" / "t030" / "meta.json").read_text())
        self.assertEqual(meta["estado"], "TIMEOUT")
        self.assertIsNone(json.loads((res.run_dir / "falsa" / "t030" / "respuesta.json").read_text()))

    def test_adaptador_roto(self):
        res = self.correr(herramienta=HerramientaFalsa(fallar=True))
        meta = json.loads((res.run_dir / "falsa" / "base" / "meta.json").read_text())
        self.assertEqual(meta["estado"], "ERROR")
        self.assertIn("adaptador roto", meta["error"])

    def test_no_sano_no_crea_run_ni_inyecta(self):
        res = self.correr(salud=SaludFalsa(sana=False))
        self.assertEqual(res.estado, "ABORTADO")
        self.assertIsNone(res.run_dir)
        self.assertEqual(self.escenario.llamadas, ["revert_higiene"])
        self.assertFalse(any(self.dir_esc.glob("run_*")))

    def test_cluster_caido_en_la_linea_base_aborta(self):
        res = self.correr(salud=SaludFalsa(cae_en=1))
        self.assertEqual(res.estado, "ABORTADO")
        self.assertIn("cluster", res.motivo)
        self.assertIsNone(res.run_dir)
        self.assertEqual(self.escenario.llamadas, ["revert_higiene"])     # no se inyecta
        self.assertFalse(any(self.dir_esc.glob("run_*")))

    def test_cluster_caido_a_mitad_invalida_el_run(self):
        """Cae antes de t030: no se hacen más preguntas, la avería se retira y el run es INVALIDO."""
        esc = EscenarioFalso()
        res = self.correr(escenario=esc, herramienta=HerramientaFalsa(orden=esc.llamadas),
                          salud=SaludFalsa(cae_en=2))
        self.assertEqual(res.estado, "INVALIDO")
        self.assertIn("cluster caído", res.motivo)
        self.assertEqual(self.herramienta.instantes, ["base"])
        self.assertEqual(esc.llamadas,
                         ["revert_higiene", "inject", "cerrar", "revert", "verificar_retirada"])
        run_json = json.loads((res.run_dir / "run.json").read_text())
        self.assertEqual(run_json["estado"], "INVALIDO")
        self.assertEqual(run_json["cluster_caido"]["antes_de"], "t030")
        self.assertEqual(run_json["cluster_caido"]["problemas"], ["cloud CAÍDO: prueba"])
        self.assertEqual(self.filas()[0]["estado_run"], "INVALIDO")

    def test_cluster_caido_tras_la_ultima_pregunta_invalida_el_run(self):
        res = self.correr(salud=SaludFalsa(cae_en=5))
        self.assertEqual(res.estado, "INVALIDO")
        self.assertEqual(self.herramienta.instantes, ["base", "t030", "t120", "t300"])
        run_json = json.loads((res.run_dir / "run.json").read_text())
        self.assertEqual(run_json["cluster_caido"]["antes_de"], "cierre")

    def test_cluster_caido_sin_averia_tambien_invalida(self):
        res = self.correr(salud=SaludFalsa(cae_en=3), sin_averia=True)
        self.assertEqual(res.estado, "INVALIDO")
        self.assertEqual(self.herramienta.instantes, ["base", "t030"])

    def test_averia_no_activa_invalida_el_run(self):
        res = self.correr(escenario=EscenarioFalso(activa=False))
        self.assertEqual(res.estado, "INVALIDO")
        self.assertIn("revert", self.escenario.llamadas)

    def test_interrupcion_cierra_retira_y_propaga(self):
        esc = EscenarioFalso(interrumpir_en=2)
        with self.assertRaises(KeyboardInterrupt):
            self.correr(escenario=esc, herramienta=HerramientaFalsa(orden=esc.llamadas))
        self.assertEqual(esc.llamadas[-3:], ["cerrar", "revert", "verificar_retirada"])
        run_json = json.loads((self.dir_esc / "run_001" / "run.json").read_text())
        self.assertEqual(run_json["estado"], "INTERRUMPIDO")

    def test_retirada_no_verificada(self):
        with self.assertRaises(RetiradaInsegura):
            self.correr(escenario=EscenarioFalso(retirada_ok=False))
        run_json = json.loads((self.dir_esc / "run_001" / "run.json").read_text())
        self.assertEqual(run_json["estado"], "RETIRADA_INSEGURA")

    def test_sin_averia_no_toca_la_averia(self):
        res = self.correr(sin_averia=True)
        self.assertEqual(res.estado, "COMPLETADO")
        self.assertEqual(self.escenario.llamadas, [])
        self.assertEqual(self.herramienta.instantes, ["base", "t030", "t120", "t300"])
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertTrue(averia["sin_averia"])

    def test_escritura_unica(self):
        ruta = self.tmp / "x.json"
        almacen.escribir_json(ruta, {"a": 1})
        with self.assertRaises(FileExistsError):
            almacen.escribir_json(ruta, {"a": 2})


class Persistencia(BaseMotor):
    """Contrato de persistencia (04-12-2026). Instantes rápidos: t030=0,05 · t120=0,10 ·
    t300=0,15 s; margen 0,01 s."""

    def correr_t(self, escenario):
        return self.correr(escenario=escenario, margen_transitoria_s=0.01)

    def test_transitoria_que_termina_a_su_hora(self):
        res = self.correr_t(EscenarioTransitorio(dura=0.08))
        self.assertEqual(res.estado, "COMPLETADO", res.motivo)
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual(averia["duracion_s"], 0.08)
        self.assertEqual([v["esperada"] for v in averia["verificaciones"]], [True, False, False])
        self.assertEqual([v["ok"] for v in averia["verificaciones"]], [True, False, False])
        metas = [json.loads((res.run_dir / "falsa" / i / "meta.json").read_text())
                 for i in ("t030", "t120", "t300")]
        self.assertEqual([m["averia_activa"] for m in metas], [True, False, False])
        self.assertEqual([m["averia_esperada"] for m in metas], [True, False, False])
        self.assertIn("ya terminó sola", (self.dir_esc / "diario.log").read_text())

    def test_transitoria_que_no_termina_invalida(self):
        res = self.correr_t(EscenarioTransitorio(dura=0.08, real=10))
        self.assertEqual(res.estado, "INVALIDO")
        self.assertIn("transitoria", res.motivo)
        self.assertIn("t120", res.motivo)

    def test_transitoria_que_termina_antes_invalida(self):
        res = self.correr_t(EscenarioTransitorio(dura=0.08, real=0.0))
        self.assertEqual(res.estado, "INVALIDO")
        self.assertIn("t030", res.motivo)

    def test_cerca_del_fin_no_se_juzga(self):
        # fin a 0,10 s con margen 0,03: t120 (~0,10) cae en la zona sin juicio
        res = self.correr(escenario=EscenarioTransitorio(dura=0.10),
                          margen_transitoria_s=0.03)
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual([v["esperada"] for v in averia["verificaciones"]], [True, None, False])
        self.assertEqual(res.estado, "COMPLETADO", res.motivo)

    def test_inject_lento_no_anula_un_run_bueno(self):
        # La avería arranca al principio de inject() y este tarda 0,04 s más: acaba a t0+0,08,
        # no a t0+0,12. Contando solo desde t0, t120 (~0,10) exigiría «activa» y anularía un run
        # bueno; descontando lo que tardó inject(), t120 cae en la zona sin juicio.
        res = self.correr(escenario=EscenarioTransitorio(dura=0.12, lento=0.04),
                          margen_transitoria_s=0.01)
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual([v["esperada"] for v in averia["verificaciones"]], [True, None, False])
        self.assertEqual([v["ok"] for v in averia["verificaciones"]], [True, False, False])
        self.assertGreaterEqual(averia["duracion_inject_s"], 0.04)
        self.assertEqual(res.estado, "COMPLETADO", res.motivo)

    def test_margen_propio_de_la_averia(self):
        # 10-12-2026 (avería 51): fin a 0,10 s con el margen propio de 0,035 (el del motor,
        # 0,01): t030 (~0,05) activa, t120 (~0,10) sin juzgar, t300 (~0,15) retirada
        esc = EscenarioTransitorio(dura=0.10)
        esc.MARGEN_TRANSITORIA_S = 0.035
        res = self.correr(escenario=esc, margen_transitoria_s=0.01)
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual([v["esperada"] for v in averia["verificaciones"]], [True, None, False])
        self.assertEqual(averia["margen_transitoria_s"], 0.035)
        self.assertEqual(res.estado, "COMPLETADO", res.motivo)

    def test_el_margen_del_motor_manda_si_es_mayor(self):
        esc = EscenarioTransitorio(dura=0.10)
        esc.MARGEN_TRANSITORIA_S = 0.001
        res = self.correr(escenario=esc, margen_transitoria_s=0.03)
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual([v["esperada"] for v in averia["verificaciones"]], [True, None, False])

    def test_hasta_retirada_por_defecto(self):
        res = self.correr()
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual([v["esperada"] for v in averia["verificaciones"]], [True] * 3)
        self.assertNotIn("duracion_s", averia)


class CondicionPrevia(BaseMotor):
    """preparar() (04-12-2026): tras la higiene y ANTES del inicio de la guardia; si el run se
    aborta antes de inyectar, se deshace con revert() y se verifica."""

    def test_orden_y_antes_de_la_guardia(self):
        esc = EscenarioConPreparacion()
        res = self.correr(escenario=esc, herramienta=HerramientaFalsa(orden=esc.llamadas))
        self.assertEqual(res.estado, "COMPLETADO")
        self.assertEqual(esc.llamadas[:3], ["revert_higiene", "preparar", "inject"])
        self.assertEqual(esc.llamadas[-2:], ["revert", "verificar_retirada"])
        run_json = json.loads((res.run_dir / "run.json").read_text())
        self.assertLessEqual(iso_(esc.t_preparar), run_json["inicio_guardia"])
        averia = json.loads((res.run_dir / "averia" / "averia.json").read_text())
        self.assertEqual(averia["preparacion"], {"ocupado_m": 2700})

    def test_porton_no_sano_deshace_la_condicion(self):
        esc = EscenarioConPreparacion()
        res = self.correr(escenario=esc, salud=SaludFalsa(sana=False))
        self.assertEqual(res.estado, "ABORTADO")
        self.assertEqual(esc.llamadas, ["revert_higiene", "preparar", "revert_higiene",
                                        "verificar_retirada"])
        self.assertIn("condición previa deshecha", (self.dir_esc / "diario.log").read_text())

    def test_cluster_caido_en_linea_base_deshace_la_condicion(self):
        esc = EscenarioConPreparacion()
        res = self.correr(escenario=esc, salud=SaludFalsa(cae_en=1))
        self.assertEqual(res.estado, "ABORTADO")
        self.assertEqual(esc.llamadas[-2:], ["revert_higiene", "verificar_retirada"])
        self.assertNotIn("inject", esc.llamadas)

    def test_preparar_falla_aborta_y_deshace(self):
        esc = EscenarioConPreparacion(preparar_falla=True)
        res = self.correr(escenario=esc)
        self.assertEqual(res.estado, "ABORTADO")
        self.assertIn("no cabe", res.motivo)
        self.assertEqual(esc.llamadas, ["revert_higiene", "preparar", "revert_higiene",
                                        "verificar_retirada"])
        self.assertIsNone(res.run_dir)

    def test_no_se_puede_deshacer_es_retirada_insegura(self):
        esc = EscenarioConPreparacion(retirada_ok=False)
        with self.assertRaises(RetiradaInsegura):
            self.correr(escenario=esc, salud=SaludFalsa(sana=False))

    def test_interrupcion_en_la_linea_base_deshace_y_propaga(self):
        esc = EscenarioConPreparacion()

        class SaludInterrumpida(SaludFalsa):
            def esperar_linea_base(self, escenario, log):
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.correr(escenario=esc, salud=SaludInterrumpida())
        self.assertEqual(esc.llamadas[-2:], ["revert_higiene", "verificar_retirada"])

    def test_sin_averia_no_prepara(self):
        esc = EscenarioConPreparacion()
        self.correr(escenario=esc, sin_averia=True)
        self.assertEqual(esc.llamadas, [])


class EscenarioConReplicas(EscenarioConPreparacion):
    """Avería cuya condición previa deja la aplicación con más réplicas (como s56)."""

    def replicas_preparadas(self, params=None):
        return {"http-workload-target": (params or {}).get("replicas", 3)}


class ReplicasPreparadas(BaseMotor):
    """15-12-2026: s56 abortaba porque el portón exigía siempre 1 réplica."""

    def test_solo_el_porton_de_antes(self):
        res = self.correr(escenario=EscenarioConReplicas())
        self.assertEqual(res.estado, "COMPLETADO")
        self.assertEqual(self.salud.replicas, [{"http-workload-target": 3}, None])

    def test_siguen_los_params(self):
        self.correr(escenario=EscenarioConReplicas(), params={"replicas": 2})
        self.assertEqual(self.salud.replicas[0], {"http-workload-target": 2})

    def test_sin_averia_y_sin_declararlas(self):
        self.correr(escenario=EscenarioConReplicas(), sin_averia=True)
        self.assertEqual(self.salud.replicas, [None, None])
        self.correr(escenario=EscenarioConPreparacion())
        self.assertEqual(self.salud.replicas, [None, None])


class BorradoDeEventos(BaseMotor):
    """15-12-2026: los eventos del run anterior se borran justo antes de la guardia."""

    def test_tras_preparar_y_antes_de_la_guardia(self):
        esc, t = EscenarioConPreparacion(), []

        def borrar(log):
            esc.llamadas.append("borrar_eventos")
            t.append(almacen.ahora())
            return {"ok": True, "total": 7}
        res = self.correr(escenario=esc, borrar_eventos=borrar)
        self.assertEqual(esc.llamadas[:4], ["revert_higiene", "preparar", "borrar_eventos",
                                            "inject"])
        run_json = json.loads((res.run_dir / "run.json").read_text())
        self.assertLessEqual(iso_(t[0]), run_json["inicio_guardia"])
        self.assertEqual(run_json["eventos_borrados"], {"ok": True, "total": 7})

    def test_un_fallo_no_para_el_run(self):
        res = self.correr(borrar_eventos=lambda log: {"ok": False, "total": 0})
        self.assertEqual(res.estado, "COMPLETADO")


class ModuloEventos(unittest.TestCase):
    """motor/eventos.py con un kubectl falso."""

    def correr(self, respuesta):
        pedidos, lineas = [], []

        def kubectl(cluster, *args):
            pedidos.append((cluster, *args))
            return respuesta(cluster)
        return eventos.borrar_eventos(lineas.append, kubectl=kubectl), pedidos, lineas

    def test_solo_borra_eventos_de_la_aplicacion(self):
        r, pedidos, lineas = self.correr(lambda c: types.SimpleNamespace(
            returncode=0, stdout=json.dumps({"items": [{}, {}]}), stderr=""))
        self.assertTrue(r["ok"])
        self.assertEqual(r["total"], 10)
        self.assertEqual({p[0] for p in pedidos}, set(eventos.CLUSTERS))
        self.assertEqual({p[1:] for p in pedidos},
                         {("delete", "--raw", "/api/v1/namespaces/p0-app/events")})
        self.assertIn("10 en p0-app", lineas[0])

    def test_un_cluster_que_falla_se_anota(self):
        def respuesta(c):
            if c == "edge":
                raise subprocess.TimeoutExpired("kubectl", 20)
            return types.SimpleNamespace(returncode=1 if c == "fog" else 0,
                                         stdout="{}", stderr="prohibido")
        r, _, lineas = self.correr(respuesta)
        self.assertFalse(r["ok"])
        self.assertEqual(r["detalle"]["fog/p0-app"], {"ok": False, "error": "prohibido"})
        self.assertIn("TimeoutExpired", r["detalle"]["edge/p0-app"]["error"])
        self.assertTrue(r["detalle"]["cloud/p0-app"]["ok"])
        self.assertIn("AVISO", lineas[0])


class Campana(unittest.TestCase):
    """run_campaign.main con piezas falsas."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p3camp_"))
        self.escenario = EscenarioFalso()
        self.salud = SaludFalsa()
        self.borrados = []
        self.parches = [
            mock.patch("motor.piezas.cargar_escenario", return_value=("s99", self.escenario)),
            mock.patch("motor.piezas.cargar_herramientas", return_value=[HerramientaFalsa()]),
            mock.patch("motor.piezas.cargar_grabador", return_value=GrabadorFalso()),
            mock.patch("motor.piezas.cargar_salud", return_value=self.salud),
            mock.patch("motor.piezas.cargar_borrado_eventos",
                       return_value=lambda log: self.borrados.append(1) or {"ok": True}),
            mock.patch("motor.run_libre.INSTANTES", INSTANTES_RAPIDOS),
            mock.patch("motor.run_campaign.Opciones",
                       lambda **kw: Opciones(instantes=INSTANTES_RAPIDOS, limite_s=1,
                                             margen_s=1, **kw)),
        ]
        for p in self.parches:
            p.start()

    def tearDown(self):
        for p in self.parches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_campana_de_dos_runs(self):
        self.assertEqual(run_campaign.main(["s99", "--reps", "2"], base=self.tmp), 0)
        self.assertTrue((self.tmp / "s99" / "run_002" / "run.json").is_file())
        self.assertIn("FIN · 2 completados", (self.tmp / "s99" / "diario.log").read_text())
        self.assertEqual(len(self.borrados), 2)         # uno por run

    def test_tres_fallidos_seguidos_paran(self):
        self.salud.sana = False
        self.assertEqual(run_campaign.main(["s99", "--reps", "5"], base=self.tmp), 5)
        self.assertEqual(self.escenario.llamadas.count("revert_higiene"), 3)

    def test_retirada_insegura_bloquea(self):
        self.escenario.retirada_ok = False
        self.assertEqual(run_campaign.main(["s99", "--reps", "3"], base=self.tmp), 4)
        self.assertTrue((self.tmp / "BLOQUEADO").is_file())
        self.assertEqual(self.escenario.llamadas.count("inject"), 1)
        # y ya no arranca nada hasta que alguien lo borre
        self.escenario.retirada_ok = True
        self.assertEqual(run_campaign.main(["s99"], base=self.tmp), 2)
        self.assertEqual(self.escenario.llamadas.count("inject"), 1)

    def test_otra_campana_en_marcha(self):
        self.assertIsNone(run_campaign.tomar_cerrojo(self.tmp))
        hilo_resultado = {}
        t = threading.Thread(target=lambda: hilo_resultado.setdefault(
            "rc", run_campaign.main(["s99"], base=self.tmp)))
        # el cerrojo es por descripción de fichero: otra apertura en el mismo proceso choca
        t.start()
        t.join()
        run_campaign.liberar_cerrojo()
        self.assertEqual(hilo_resultado["rc"], 2)

    def test_sin_averia_va_a_su_carpeta(self):
        self.assertEqual(run_campaign.main(["s99", "--sin-averia"], base=self.tmp), 0)
        self.assertTrue((self.tmp / "sin_averia" / "run_001" / "run.json").is_file())
        self.assertNotIn("inject", self.escenario.llamadas)


class Piezas(unittest.TestCase):
    def test_escenario_s2_cumple_la_interfaz(self):
        from motor import piezas
        clave, mod = piezas.cargar_escenario("s2")
        self.assertEqual((clave, mod.AVERIA_ID), ("s2", 2))
        self.assertEqual(piezas.cargar_escenario("2")[0], "s2")

    def test_escenarios_s3_y_s4_cumplen_la_interfaz(self):
        from motor import piezas
        _, s3 = piezas.cargar_escenario("s3")
        self.assertEqual((s3.AVERIA_ID, s3.PERSISTENCIA), (3, "transitoria"))
        self.assertEqual(s3.duracion_s({"duracion_s": 20}), 20.0)
        self.assertEqual(s3.duracion_s(), 90.0)
        with self.assertRaises(ValueError):
            s3.duracion_s({"duracion_s": 0})
        _, s4 = piezas.cargar_escenario("s4")
        self.assertEqual((s4.AVERIA_ID, s4.PERSISTENCIA), (4, "hasta_retirada"))
        self.assertTrue(callable(s4.preparar))
        for mod in (s3, s4):
            self.assertEqual(mod.SONDA, "http_workload_target_fog_health")
            self.assertEqual(mod.CLUSTER, "fog")

    def test_transitoria_sin_duracion_no_carga(self):
        from motor import piezas
        falso = types.ModuleType("falso")
        for a in piezas.ATRIBUTOS_ESCENARIO:
            setattr(falso, a, 1)
        falso.PERSISTENCIA = "transitoria"
        with mock.patch("importlib.util.module_from_spec", return_value=falso), \
                mock.patch("importlib.util.spec_from_file_location") as spec:
            spec.return_value.loader.exec_module = lambda m: None
            with self.assertRaisesRegex(SystemExit, "duracion_s"):
                piezas.cargar_escenario("s2")

    def test_pieza_pendiente_se_nombra(self):
        from motor import piezas
        with mock.patch.dict(piezas.HERRAMIENTAS, {"x": ("herramientas.no_existe", "X")}):
            with self.assertRaisesRegex(piezas.PiezaPendiente, "paso 2"):
                piezas.cargar_herramientas(["x"])


if __name__ == "__main__":
    unittest.main()
