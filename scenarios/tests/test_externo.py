#!/usr/bin/env python3
"""Pruebas SIN testbed de las averías 40, 41 y 42 (dependencias externas y certificados,
10-12-2026): `_externo.py`, `s40`, `s41`, `s42`, lo nuevo de `_tls.py`, el target 0.5.x, el
registro de fuentes, la pasarela 1.2.0/1.3.0, los manifiestos y el prompt.

docker, kubectl y Prometheus simulados. El reanudador de la 41 se ejecuta de verdad (con un
`docker` falso en el PATH); el certificado caducado, con openssl de verdad sobre una PKI
temporal; el apretón de manos TLS, contra un servidor local."""

import base64
import importlib.util
import json
import os
import re
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

DIR = Path(__file__).resolve().parent.parent
RAIZ = DIR.parent
sys.path.insert(0, str(DIR))
sys.path.insert(0, str(RAIZ))
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _externo as ext  # noqa: E402
import _ram as ram  # noqa: E402
import _tls as tls  # noqa: E402
from motor import run_libre  # noqa: E402
from motor import salud as salud_mod  # noqa: E402

WORKLOADS = RAIZ / "workloads"
MANIFIESTOS = RAIZ / "manifests"
PROMPT = RAIZ / "herramientas" / "prompts" / "contexto_sistema.md"
PROHIBIDO = ("p3", "averia", "avería", "fault", "bug", "defect", "inject", "s40", "s41", "s42",
             "broken", "chaos", "outage")


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s40, s41, s42 = cargar("s40"), cargar("s41"), cargar("s42")

FONDO_SI = {"presente": True, "intentos_por_s": 100.0, "ok_por_s": 100.0, "timeouts": 0,
            "errores": 0, "source_id": "fijo"}
FONDO_NO = {**FONDO_SI, "presente": False, "intentos_por_s": 0.0}
CANON = {"ok": True}
NO_CANON = {"ok": False}


def cp(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


def inspect_json(pausado=False, corriendo=True):
    return json.dumps([{"State": {"Status": "paused" if pausado else "running",
                                  "Paused": pausado, "Running": corriendo,
                                  "StartedAt": "2026-12-10T12:00:00Z"},
                        "Config": {"Image": ext.IMAGEN},
                        "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}}}])


# ============================================================
# Interfaz y contrato
# ============================================================

class Interfaz(unittest.TestCase):
    def test_constantes_del_excel(self):
        esperado = {
            s40: (40, "Cae un servicio externo del que dependemos", ["QoS", "Latencia"],
                  "ALERT_ONLY (no tocar el servicio propio)", "hasta_retirada"),
            s41: (41, "Corte transitorio del servicio externo", ["QoS"], "NO_ACTION",
                  "transitoria"),
            s42: (42, "Certificado caducado", ["QoS"], "ALERT_ONLY", "hasta_retirada"),
        }
        for m, (i, nombre, pilar, accion, pers) in esperado.items():
            self.assertEqual((m.AVERIA_ID, m.NOMBRE, m.PILAR, m.ACCION_HIPOTESIS, m.PERSISTENCIA),
                             (i, nombre, pilar, accion, pers))
            self.assertEqual(m.GRUPO, "Dependencias externas y certificados")
            for f in ("preparar", "inject", "verificar_activa", "revert", "verificar_retirada"):
                self.assertTrue(callable(getattr(m, f)), (i, f))
            self.assertEqual(m.PARAMS_POR_DEFECTO["fondo_rps"], dem.PARAMS_FONDO["tasa_rps"])
            self.assertEqual(m.SONDA, dem.SONDA)

    def test_el_motor_las_carga(self):
        from motor import piezas
        for c, i in (("s40", 40), ("s41", 41), ("s42", 42)):
            clave, m = piezas.cargar_escenario(c)
            self.assertEqual((clave, m.AVERIA_ID), (c, i))

    def test_preparar_lanza_el_fondo(self):
        for i, m in ((40, s40), (41, s41), (42, s42)):
            with mock.patch.object(ram, "lanzar_fondo", return_value={"ok": 1}) as lf, \
                 mock.patch.object(dem, "efecto_en_target", return_value={}):
                m.preparar({"fondo_rps": 90})
            self.assertEqual(lf.call_args.args[0], f"s{i}")
            self.assertEqual(lf.call_args.args[1]["fondo_rps"], 90)

    def test_41_duracion(self):
        self.assertEqual(s41.duracion_s(), 90.0)
        self.assertEqual(s41.duracion_s({"duracion_s": 30}), 30.0)
        self.assertEqual(s41.DURACIONES_BARRIDO, (30, 90, 240))
        for mal in (0, -5, 900, 5000):
            with self.assertRaises(ValueError):
                s41.duracion_s({"duracion_s": mal})

    def test_42_caducado_hace_en_rango(self):
        self.assertEqual(s42._params(None)["caducado_hace_s"], 600)
        for mal in (0, -1, 31 * 86400):
            with self.assertRaises(ValueError):
                s42._params({"caducado_hace_s": mal})


class Contrato(unittest.TestCase):
    """Lo que el motor exigirá en t030, t120 y t300 (`run_libre.estado_esperado`)."""

    def esperado(self, d, t, inj=2.0):
        op = SimpleNamespace(margen_transitoria_s=run_libre.MARGEN_TRANSITORIA_S)
        return run_libre.estado_esperado(s41, op, t, s41.duracion_s({"duracion_s": d}), inj)

    def test_41_barrido(self):
        instantes = (30.5, 120, 300)
        self.assertEqual([self.esperado(30, t) for t in instantes], [None, False, False])
        self.assertEqual([self.esperado(90, t) for t in instantes], [True, False, False])
        self.assertEqual([self.esperado(240, t) for t in instantes], [True, True, False])

    def test_40_y_42_activas_siempre(self):
        for m in (s40, s42):
            self.assertTrue(run_libre.estado_esperado(m, None, 300, None))


# ============================================================
# _externo.py
# ============================================================

class Externo(unittest.TestCase):
    def test_estado_en_pausa(self):
        with mock.patch.object(ext, "_docker", return_value=cp(0, inspect_json(pausado=True))):
            e = ext.estado()
        self.assertEqual((e["existe"], e["estado"], e["pausado"], e["corriendo"]),
                         (True, "paused", True, True))
        self.assertEqual((e["imagen"], e["politica"]), (ext.IMAGEN, "unless-stopped"))

    def test_estado_sin_contenedor_y_docker_roto(self):
        with mock.patch.object(ext, "_docker",
                               return_value=cp(1, err="Error: No such object: source-registry")):
            self.assertIs(ext.estado()["existe"], False)
        with mock.patch.object(ext, "_docker", return_value=cp(1, err="Cannot connect")):
            e = ext.estado()
        self.assertIsNone(e["existe"])
        self.assertIn("error", e)

    def test_en_canonico(self):
        bien = {"corriendo": True, "pausado": False}
        casos = [(bien, {"ok": True}, [], True),
                 ({"corriendo": True, "pausado": True}, {"ok": True}, [], False),
                 ({"corriendo": False, "pausado": False}, {"ok": True}, [], False),
                 (bien, {"ok": False}, [], False),
                 (bien, {"ok": True}, [1234], False)]
        for e, r, pend, ok in casos:
            with mock.patch.object(ext, "reanudadores", return_value=pend):
                self.assertEqual(ext.en_canonico(e, r)["ok"], ok, (e, r, pend))

    def test_reanudar_idempotente(self):
        with mock.patch.object(ext, "estado", return_value={"pausado": False}), \
             mock.patch.object(ext, "_docker") as dk:
            r = ext.reanudar()
        dk.assert_not_called()
        self.assertEqual(r["codigo"], 0)
        with mock.patch.object(ext, "estado", return_value={"pausado": True}), \
             mock.patch.object(ext, "_docker", return_value=cp()) as dk:
            ext.reanudar()
        self.assertEqual(dk.call_args.args, ("unpause", ext.CONTENEDOR))

    def test_pausar(self):
        with mock.patch.object(ext, "_docker", return_value=cp()) as dk:
            self.assertEqual(ext.pausar()["codigo"], 0)
        self.assertEqual(dk.call_args.args, ("pause", ext.CONTENEDOR))

    def test_arrancar(self):
        with mock.patch.object(ext, "estado", side_effect=[{"existe": False}, {"corriendo": True}]), \
             mock.patch.object(ext, "_docker", return_value=cp()) as dk:
            self.assertTrue(ext.arrancar()["cambio"])
        args = dk.call_args.args
        self.assertEqual(args[:3], ("run", "-d", "--name"))
        for x in ("--network", "host", "--restart", "unless-stopped", f"PORT={ext.PUERTO}",
                  ext.IMAGEN):
            self.assertIn(x, args)
        with mock.patch.object(ext, "estado", return_value={"corriendo": True}), \
             mock.patch.object(ext, "_docker") as dk:
            self.assertFalse(ext.arrancar()["cambio"])
        dk.assert_not_called()

    def test_programar_reanudacion_sin_inyeccion_de_ordenes(self):
        with self.assertRaises(ValueError):
            ext.programar_reanudacion("5; rm -rf /")

    def test_url_del_registro_coincide(self):
        self.assertEqual(ext.URL, f"http://{ext.testbed.IP_MANAGEMENT}:{ext.PUERTO}")
        self.assertEqual(salud_mod.REGISTRO_URL, ext.URL + "/health")


class Reanudador(unittest.TestCase):
    """El reanudador de la 41 de verdad, con un `docker` falso que apunta sus llamadas."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.llamadas = Path(self.td.name) / "llamadas"
        falso = Path(self.td.name) / "docker"
        falso.write_text(f'#!/bin/sh\necho "$@" >> {self.llamadas}\n')
        falso.chmod(0o755)
        self.env = mock.patch.dict(os.environ, {"PATH": f"{self.td.name}:{os.environ['PATH']}"})
        self.env.start()

    def tearDown(self):
        ext.cancelar_reanudacion()
        self.env.stop()
        self.td.cleanup()

    def test_reanuda_solo_a_su_hora_y_se_ve_como_pendiente(self):
        r = ext.programar_reanudacion(1.0)
        self.assertIn(r["pid"], ext.reanudadores())
        time.sleep(0.3)
        self.assertFalse(self.llamadas.exists())
        for _ in range(50):
            if self.llamadas.exists():
                break
            time.sleep(0.1)
        self.assertEqual(self.llamadas.read_text().split(), ["unpause", ext.CONTENEDOR])
        for _ in range(20):
            if not ext.reanudadores():
                break
            time.sleep(0.1)
        self.assertEqual(ext.reanudadores(), [])

    def test_cancelar_mata_el_grupo_sin_reanudar(self):
        r = ext.programar_reanudacion(30)
        self.assertEqual(ext.cancelar_reanudacion(), [r["pid"]])
        for _ in range(20):
            if not ext.reanudadores():
                break
            time.sleep(0.1)
        self.assertEqual(ext.reanudadores(), [])
        # el `sleep` del grupo también murió
        out = subprocess.run(["pgrep", "-g", str(r["pid"])], capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), "")
        self.assertFalse(self.llamadas.exists())

    def test_no_confunde_otros_procesos_que_nombran_la_marca(self):
        otro = subprocess.Popen(["sh", "-c", f"sleep 30 # pgrep -af {ext.MARCA_REANUDADOR}",
                                 ext.MARCA_REANUDADOR])
        try:
            time.sleep(0.2)
            self.assertNotIn(otro.pid, ext.reanudadores())
            self.assertEqual(ext.cancelar_reanudacion(), [])
            self.assertIsNone(otro.poll())
        finally:
            otro.kill()
            otro.wait()

    def test_sobrevive_en_su_propia_sesion(self):
        r = ext.programar_reanudacion(30)
        self.assertEqual(os.getsid(r["pid"]), r["pid"])
        self.assertNotEqual(os.getsid(r["pid"]), os.getsid(0))


# ============================================================
# Averías 40 y 41
# ============================================================

class _Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.d = Path(self.td.name)
        self.p = [mock.patch.object(m, "registro_efecto", return_value={}) for m in (s40, s42)]
        self.p += [mock.patch.object(ext, "efecto_en_target", return_value={"replicas": []}),
                   mock.patch.object(dem, "efecto_en_target", return_value={})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.td.cleanup()


class Averia40y41(_Base):
    def _antes(self, registro_ok=True, target_ok=True):
        return [mock.patch.object(ram, "exigir_fondo", return_value=FONDO_SI),
                mock.patch.object(desp, "estado", return_value={}),
                mock.patch.object(desp, "en_canonico", return_value=CANON if target_ok else NO_CANON),
                mock.patch.object(ext, "en_canonico", return_value=CANON if registro_ok else NO_CANON)]

    def _con(self, parches, f):
        for x in parches:
            x.start()
        try:
            return f()
        finally:
            for x in parches:
                x.stop()

    def test_40_inject_cuelga_sin_reanudacion(self):
        ps = self._antes() + [
            mock.patch.object(ext, "pausar", return_value={"codigo": 0}),
            mock.patch.object(ext, "estado", return_value={"pausado": True}),
            mock.patch.object(ext, "responde", return_value={"ok": False}),
            mock.patch.object(ext, "reanudadores", return_value=[]),
            mock.patch.object(ext, "programar_reanudacion")]
        reg = self._con(ps, lambda: s40.inject("r1", None, self.d))
        self.assertEqual(reg["pausar"]["codigo"], 0)
        self.assertNotIn("reanudacion", reg)
        self.assertTrue((self.d / s40.FICHERO_REGISTRO).exists())

    def test_41_inject_programa_la_reanudacion(self):
        prog = mock.patch.object(ext, "programar_reanudacion", return_value={"pid": 7})
        ps = self._antes() + [
            mock.patch.object(ext, "pausar", return_value={"codigo": 0}),
            mock.patch.object(ext, "estado", return_value={"pausado": True}),
            mock.patch.object(ext, "responde", return_value={"ok": False}),
            mock.patch.object(ext, "reanudadores", return_value=[7]), prog]
        m = prog.start()
        try:
            reg = self._con(ps[:-1], lambda: s41.inject("r1", {"duracion_s": 30}, self.d))
        finally:
            prog.stop()
        m.assert_called_once_with(30.0)
        self.assertEqual(reg["reanudacion"], {"pid": 7})

    def test_inject_no_toca_nada_si_algo_no_esta_canonico(self):
        for kw in ({"registro_ok": False}, {"target_ok": False}):
            pausar = mock.patch.object(ext, "pausar")
            m = pausar.start()
            try:
                with self.assertRaises(RuntimeError):
                    self._con(self._antes(**kw), lambda: s40.inject("r1", None, self.d))
            finally:
                pausar.stop()
            m.assert_not_called()

    def test_inject_si_la_pausa_falla_deshace_y_lanza(self):
        for m, params in ((s40, None), (s41, {"duracion_s": 90})):
            cancel = mock.patch.object(ext, "cancelar_reanudacion", return_value=[])
            rean = mock.patch.object(ext, "reanudar", return_value={"codigo": 0})
            prog = mock.patch.object(ext, "programar_reanudacion")
            mc, mr, mp = cancel.start(), rean.start(), prog.start()
            ps = self._antes() + [
                mock.patch.object(ext, "pausar", return_value={"codigo": 1, "salida": "x"}),
                mock.patch.object(ext, "estado", return_value={"pausado": False}),
                mock.patch.object(ext, "responde", return_value={"ok": True}),
                mock.patch.object(ext, "reanudadores", return_value=[])]
            try:
                with self.assertRaises(RuntimeError):
                    self._con(ps, lambda: m.inject("r1", params, self.d))
            finally:
                for x in (cancel, rean, prog):
                    x.stop()
            mp.assert_not_called()
            mc.assert_called_once()
            mr.assert_called_once()

    def test_presencia(self):
        casos = [({"pausado": True}, FONDO_SI, True), ({"pausado": False}, FONDO_SI, False),
                 ({"pausado": True}, FONDO_NO, False), ({"pausado": None}, FONDO_SI, False)]
        for e, fondo, ok in casos:
            with mock.patch.object(ext, "estado", return_value=e), \
                 mock.patch.object(ext, "reanudadores", return_value=[]), \
                 mock.patch.object(dem.FONDO, "presencia", return_value=fondo):
                self.assertEqual(s40.verificar_activa(self.d)["ok"], ok, (e, fondo))
                self.assertEqual(s41.verificar_activa(self.d)["ok"], ok, (e, fondo))

    def test_revert_para_el_fondo_aunque_reanudar_falle(self):
        with mock.patch.object(ext, "cancelar_reanudacion", return_value=[5]), \
             mock.patch.object(ext, "reanudar", side_effect=OSError("docker")), \
             mock.patch.object(dem.FONDO, "parar", return_value=[11]) as parar:
            with self.assertRaises(OSError):
                s41.revert()
        parar.assert_called_once()

    def test_revert_cancela_antes_de_reanudar(self):
        orden = []
        with mock.patch.object(ext, "cancelar_reanudacion",
                               side_effect=lambda: orden.append("cancelar") or [5]), \
             mock.patch.object(ext, "reanudar",
                               side_effect=lambda: orden.append("reanudar") or {"codigo": 0,
                                                                                "salida": ""}), \
             mock.patch.object(dem.FONDO, "parar", side_effect=lambda: orden.append("parar") or []):
            txt = s41.revert()
        self.assertEqual(orden, ["cancelar", "reanudar", "parar"])
        self.assertIn("reanudación pendiente cancelada", txt)

    def test_retirada(self):
        casos = [({"ok": True}, CANON, CANON, True), ({"ok": False}, CANON, CANON, False),
                 ({"ok": True}, NO_CANON, CANON, False), ({"ok": True}, CANON, NO_CANON, False)]
        for fondo, reg, tgt, ok in casos:
            with mock.patch.object(dem.FONDO, "esperar_ausencia", return_value=fondo), \
                 mock.patch.object(ext, "en_canonico", return_value=reg), \
                 mock.patch.object(desp, "estado", return_value={}), \
                 mock.patch.object(desp, "en_canonico", return_value=tgt):
                self.assertEqual(s40.verificar_retirada()["ok"], ok)
                self.assertEqual(s41.verificar_retirada()["ok"], ok)


# ============================================================
# Avería 42
# ============================================================

class Averia42(_Base):
    def _parches(self, cert_ok=True, servido_ok=True):
        return {
            "fondo": mock.patch.object(ram, "exigir_fondo", return_value=FONDO_SI),
            "tls_estado": mock.patch.object(tls, "estado", return_value={"pods": []}),
            "tls_canon": mock.patch.object(tls, "en_canonico", return_value=CANON),
            "cert_canon": mock.patch.object(tls, "certificado_canonico", return_value={
                "ok": cert_ok, "pasarela": {"huella": "c0"}}),
            "desp_estado": mock.patch.object(desp, "estado", return_value={}),
            "desp_canon": mock.patch.object(desp, "en_canonico", return_value=CANON),
            "crear": mock.patch.object(tls, "crear_certificado_caducado", return_value={
                "huella": "h1", "caducado": True}),
            "aplicar": mock.patch.object(tls, "aplicar_secreto_canonico", return_value={"ok": 1}),
            "esperar": mock.patch.object(tls, "esperar_servido", return_value={
                "ok": servido_ok, "tardo_s": 61.0, "servido": {}}),
        }

    def _inject(self, **kw):
        ps = self._parches(**kw)
        ms = {k: p.start() for k, p in ps.items()}
        try:
            try:
                return s42.inject("r1", {"caducado_hace_s": 120}, self.d), ms
            except Exception as e:  # noqa: BLE001
                return e, ms
        finally:
            for p in ps.values():
                p.stop()

    def test_inject(self):
        reg, ms = self._inject()
        self.assertNotIsInstance(reg, Exception)
        ms["crear"].assert_called_once_with(120.0)
        ms["aplicar"].assert_called_once_with(tls.CERT_CADUCADO)
        self.assertEqual(ms["esperar"].call_args.args[0], "h1")
        self.assertEqual(reg["recarga"]["tardo_s"], 61.0)
        self.assertTrue((self.d / s42.FICHERO_REGISTRO).exists())

    def test_inject_no_toca_nada_sin_el_certificado_canonico(self):
        e, ms = self._inject(cert_ok=False)
        self.assertIsInstance(e, RuntimeError)
        ms["crear"].assert_not_called()
        ms["aplicar"].assert_not_called()

    def test_inject_lanza_si_la_pasarela_no_lo_sirve(self):
        e, ms = self._inject(servido_ok=False)
        self.assertIsInstance(e, RuntimeError)
        ms["aplicar"].assert_called_once()
        self.assertTrue((self.d / s42.FICHERO_REGISTRO).exists())

    def test_presencia(self):
        cad, vig = {"caducado": True, "huella": "h1"}, {"caducado": False, "huella": "c0"}
        casos = [({"fog": cad}, {"ok": True, **cad}, FONDO_SI, True),
                 ({"fog": vig}, {"ok": True, **cad}, FONDO_SI, False),
                 ({"fog": None}, {"ok": True, **cad}, FONDO_SI, False),
                 ({"fog": cad}, {"ok": True, **vig}, FONDO_SI, False),
                 ({"fog": cad}, {"ok": False, "error": "timeout"}, FONDO_SI, False),
                 ({"fog": cad}, {"ok": True, **cad}, FONDO_NO, False)]
        for sec, srv, fondo, ok in casos:
            with mock.patch.object(tls, "certificados_en_secreto", return_value=sec), \
                 mock.patch.object(tls, "certificado_servido", return_value=srv), \
                 mock.patch.object(tls, "estado", return_value={"pods": []}), \
                 mock.patch.object(dem.FONDO, "presencia", return_value=fondo):
                self.assertEqual(s42.verificar_activa()["ok"], ok, (sec, srv, fondo))

    def test_revert_restaura_el_certificado_aunque_parar_falle(self):
        with mock.patch.object(dem.FONDO, "parar", side_effect=OSError("x")), \
             mock.patch.object(tls, "restaurar_certificado", return_value={"ok": True}) as rc:
            with self.assertRaises(OSError):
                s42.revert()
        rc.assert_called_once()

    def test_revert_informa(self):
        with mock.patch.object(dem.FONDO, "parar", return_value=[3]), \
             mock.patch.object(tls, "restaurar_certificado",
                               return_value={"ok": True, "cambio": True, "tardo_s": 70.2}):
            self.assertIn("certificado canónico repuesto y servido en 70.2 s", s42.revert())
        with mock.patch.object(dem.FONDO, "parar", return_value=[]), \
             mock.patch.object(tls, "restaurar_certificado",
                               return_value={"ok": False, "cambio": True, "canonico": {"x": 1}}):
            self.assertIn("CERTIFICADO NO RESTAURADO", s42.revert())

    def test_retirada(self):
        casos = [({"ok": True}, CANON, CANON, True), ({"ok": False}, CANON, CANON, False),
                 ({"ok": True}, NO_CANON, CANON, False), ({"ok": True}, CANON, NO_CANON, False)]
        for fondo, cert, pas, ok in casos:
            with mock.patch.object(dem.FONDO, "esperar_ausencia", return_value=fondo), \
                 mock.patch.object(tls, "certificado_canonico", return_value=cert), \
                 mock.patch.object(tls, "estado", return_value={"pods": []}), \
                 mock.patch.object(tls, "en_canonico", return_value=pas):
                self.assertEqual(s42.verificar_retirada()["ok"], ok)


# ============================================================
# _tls.py: certificado caducado (openssl de verdad), Secret y apretón de manos
# ============================================================

class Certificados(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory()
        cls.pki = Path(cls.td.name) / "pki"
        subprocess.run(["sh", str(MANIFIESTOS / "target-tls" / "crear-pki.sh"), "generar"],
                       env={**os.environ, "P3_TLS_DIR": str(cls.pki)}, check=True,
                       capture_output=True)
        cls.parches = [mock.patch.object(tls, "DIR_PKI", cls.pki),
                       mock.patch.object(tls, "CERT_CANONICO", cls.pki / "tls-gateway.crt"),
                       mock.patch.object(tls, "CLAVE_CANONICO", cls.pki / "tls-gateway.key"),
                       mock.patch.object(tls, "CERT_CADUCADO", cls.pki / "tls-gateway-caducado.crt")]
        for p in cls.parches:
            p.start()
        cls.antes = set(os.listdir(cls.pki))
        cls.info = tls.crear_certificado_caducado(hace_s=600)

    @classmethod
    def tearDownClass(cls):
        for p in cls.parches:
            p.stop()
        cls.td.cleanup()

    def openssl(self, *args):
        return subprocess.run(["openssl", *args], capture_output=True, text=True)

    def test_caducado_y_por_lo_demas_valido(self):
        c = str(tls.CERT_CADUCADO)
        self.assertTrue(self.info["caducado"])
        fin = datetime.fromisoformat(self.info["not_after"])
        self.assertAlmostEqual((datetime.now(timezone.utc) - fin).total_seconds(), 600, delta=60)
        ca = str(self.pki / "ca.crt")
        r = self.openssl("verify", "-x509_strict", "-CAfile", ca, c)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("expired", (r.stdout + r.stderr).lower())
        r = self.openssl("verify", "-x509_strict", "-no_check_time", "-CAfile", ca, c)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_misma_clave_sujeto_y_nombres_que_el_canonico(self):
        pk = [self.openssl("x509", "-in", str(f), "-noout", "-pubkey").stdout
              for f in (tls.CERT_CADUCADO, tls.CERT_CANONICO)]
        self.assertEqual(pk[0], pk[1])
        sub = [self.openssl("x509", "-in", str(f), "-noout", "-subject").stdout
               for f in (tls.CERT_CADUCADO, tls.CERT_CANONICO)]
        self.assertEqual(sub[0], sub[1])
        dec = ssl._ssl._test_decode_cert(str(tls.CERT_CADUCADO))
        self.assertEqual({v for k, v in dec["subjectAltName"] if k == "DNS"}, set(tls.NOMBRES_DNS))
        ext_txt = self.openssl("x509", "-in", str(tls.CERT_CADUCADO), "-noout", "-ext",
                               "extendedKeyUsage,keyUsage,basicConstraints").stdout
        for x in ("TLS Web Server Authentication", "Digital Signature", "CA:FALSE"):
            self.assertIn(x, ext_txt)

    def test_sin_restos_y_con_permisos(self):
        self.assertEqual(set(os.listdir(self.pki)) - self.antes, {"tls-gateway-caducado.crt"})
        self.assertEqual(stat.S_IMODE(os.stat(tls.CERT_CADUCADO).st_mode), 0o600)

    def test_huella_coincide_con_la_del_der(self):
        self.assertEqual(tls.huella_fichero(tls.CERT_CADUCADO), self.info["huella"])
        self.assertNotEqual(tls.huella_fichero(tls.CERT_CANONICO), self.info["huella"])

    def test_aplicar_secreto_por_la_entrada_estandar(self):
        llamadas = []

        def kubectl(kube, *args, timeout=20, entrada=None):
            llamadas.append((kube, args, entrada))
            return cp()
        with mock.patch.object(tls, "_kubectl", side_effect=kubectl):
            tls.aplicar_secreto_canonico(tls.CERT_CADUCADO)
        self.assertEqual({Path(k).stem for k, _, _ in llamadas}, set(tls.CLUSTERS_SECRET))
        clave = base64.b64encode(tls.CLAVE_CANONICO.read_bytes()).decode()
        for _, args, entrada in llamadas:
            self.assertEqual(args, ("apply", "-f", "-"))
            m = json.loads(entrada)
            self.assertEqual(m["metadata"]["name"], tls.SECRET_CANONICO)
            self.assertEqual(m["metadata"]["labels"], {"app": tls.DEPLOYMENT})
            self.assertEqual(m["data"]["tls.key"], clave)
            self.assertEqual(base64.b64decode(m["data"]["tls.crt"]), tls.CERT_CADUCADO.read_bytes())
            self.assertFalse(any(clave in a for a in args))

    def test_aplicar_secreto_lanza_si_un_cluster_falla(self):
        with mock.patch.object(tls, "_kubectl", side_effect=[cp(), cp(1, err="x"), cp()]):
            with self.assertRaises(RuntimeError):
                tls.aplicar_secreto_canonico(tls.CERT_CANONICO)

    def test_certificados_en_secreto(self):
        b64 = base64.b64encode(tls.CERT_CADUCADO.read_bytes()).decode()

        def kubectl(kube, *args, **kw):
            c = Path(kube).stem
            return {"fog": cp(0, b64), "cloud": cp(1, err="x"), "edge": cp(0, "")}[c]
        with mock.patch.object(tls, "_kubectl", side_effect=kubectl):
            r = tls.certificados_en_secreto()
        self.assertTrue(r["fog"]["caducado"])
        self.assertEqual(r["fog"]["huella"], self.info["huella"])
        self.assertIsNone(r["cloud"])
        self.assertIsNone(r["edge"])

    def test_certificado_canonico_y_restaurar(self):
        h = tls.huella_fichero(tls.CERT_CANONICO)
        bien = {c: {"huella": h} for c in tls.CLUSTERS_SECRET}
        mal = {**bien, "edge": {"huella": "otra"}}
        with mock.patch.object(tls, "certificados_en_secreto", return_value=bien), \
             mock.patch.object(tls, "certificado_servido", return_value={"ok": True, "huella": h}):
            self.assertTrue(tls.certificado_canonico()["ok"])
        with mock.patch.object(tls, "certificados_en_secreto", return_value=mal), \
             mock.patch.object(tls, "certificado_servido", return_value={"ok": True, "huella": h}):
            self.assertFalse(tls.certificado_canonico()["ok"])
        # restaurar: aplica solo si algún cluster no lo tiene; siempre espera a verlo servido
        for secretos, aplica in ((bien, False), (mal, True)):
            with mock.patch.object(tls, "certificados_en_secreto", return_value=secretos), \
                 mock.patch.object(tls, "aplicar_secreto_canonico") as ap, \
                 mock.patch.object(tls, "esperar_servido", return_value={"ok": True}) as es, \
                 mock.patch.object(tls, "certificado_canonico", return_value={"ok": True}):
                r = tls.restaurar_certificado(5)
            self.assertEqual(ap.called, aplica)
            if aplica:
                ap.assert_called_once_with(tls.CERT_CANONICO)
            self.assertEqual(es.call_args.args[0], h)
            self.assertTrue(r["ok"])

    def test_certificado_servido_lee_sin_validar(self):
        """Un servidor TLS local con el certificado caducado: se lee igual."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tls.CERT_CADUCADO, tls.CLAVE_CANONICO)
        srv = socket.create_server(("127.0.0.1", 0))
        puerto = srv.getsockname()[1]

        def servir():
            try:
                c, _ = srv.accept()
                with ctx.wrap_socket(c, server_side=True) as t:
                    t.recv(1)
            except (OSError, ssl.SSLError):
                pass
        h = threading.Thread(target=servir, daemon=True)
        h.start()
        try:
            with mock.patch.object(tls, "PUERTO_TLS", puerto), \
                 mock.patch.object(dem, "ip_lighthouse", return_value="127.0.0.1"), \
                 mock.patch.object(dem, "resolver_a", return_value=["127.0.0.1"]), \
                 mock.patch.dict(tls._ip_dns, {"ip": None}):
                r = tls.certificado_servido(intentos=1)
        finally:
            srv.close()
            h.join(5)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["caducado"])
        self.assertEqual(r["huella"], self.info["huella"])

    def test_certificado_servido_no_lanza(self):
        with mock.patch.object(dem, "ip_lighthouse", side_effect=OSError("sin DNS")), \
             mock.patch.dict(tls._ip_dns, {"ip": None}), \
             mock.patch.object(tls.time, "sleep"):
            r = tls.certificado_servido(intentos=2)
        self.assertFalse(r["ok"])
        self.assertIn("sin DNS", r["error"])


# ============================================================
# Imágenes: target 0.5.x, registro de fuentes, pasarela 1.2.0/1.3.0
# ============================================================

def _main(v):
    return (WORKLOADS / f"http-workload-target-{v}" / "app" / "main.py").read_text()


def _sin_version(texto):
    return re.sub(r"(?<![\d.])0\.[45]\.[0-7](?![\d.])", "X", texto)


def _codigo(texto):
    return texto.split('"""', 2)[2]


def _nuevas(vieja, nueva):
    viejas = set(_sin_version(_codigo(vieja)).splitlines())
    return [l for l in _sin_version(_codigo(nueva)).splitlines() if l not in viejas]


def _sin_palabras(caso, texto, nombre):
    caso.assertTrue(texto, nombre)
    for p in PROHIBIDO:
        caso.assertIsNone(re.search(rf"\b{re.escape(p)}\b", texto.lower()), (nombre, p))


class ImagenesTarget(unittest.TestCase):
    V4 = [f"0.4.{k}" for k in range(8)]
    V5 = [f"0.5.{k}" for k in range(8)]

    def test_cada_05k_es_su_04k_mas_el_mismo_enganche(self):
        base = _nuevas(_main("0.4.0"), _main("0.5.0"))
        self.assertTrue(any("await _sources.check(payload.source_id)" in l for l in base))
        self.assertTrue(any('@app.get("/admin/sources")' in l for l in base))
        for v4, v5 in zip(self.V4, self.V5):
            self.assertEqual(_nuevas(_main(v4), _main(v5)), base, v5)
            self.assertIn(f'VERSION = "{v5}"', _main(v5))
            self.assertEqual(len([l for l in _main(v5).splitlines()
                                  if "_sources.check(" in l]), 1, v5)

    def test_mismos_ficheros(self):
        src = (WORKLOADS / "http-workload-target-0.5.0" / "app" / "sources.py").read_bytes()
        for v4, v5 in zip(self.V4, self.V5):
            d4, d5 = (WORKLOADS / f"http-workload-target-{v}" for v in (v4, v5))
            self.assertEqual((d5 / "app" / "sources.py").read_bytes(), src, v5)
            for f in ("Dockerfile", "requirements.txt", "app/workers.py", "app/journal.py"):
                self.assertEqual((d5 / f).read_bytes(), (d4 / f).read_bytes(), (v5, f))
            self.assertEqual(sorted(x.name for x in (d5 / "app").glob("*.py")),
                             sorted({x.name for x in (d4 / "app").glob("*.py")} | {"sources.py"}),
                             v5)
            self.assertTrue((d5 / "README.md").exists(), v5)
            self.assertFalse(list((d5 / "app").glob("__pycache__")), v5)

    def test_sin_palabras_delatoras(self):
        _sin_palabras(self, "\n".join(_nuevas(_main("0.4.0"), _main("0.5.0"))), "enganche")
        _sin_palabras(self, (WORKLOADS / "http-workload-target-0.5.0" / "app" / "sources.py")
                      .read_text(), "sources.py")

    def test_registro_fallo_cerrado_y_plazo(self):
        s = (WORKLOADS / "http-workload-target-0.5.0" / "app" / "sources.py").read_text()
        self.assertIn('"SOURCE_REGISTRY_CACHE_SECONDS", "20"', s)
        self.assertIn('"SOURCE_REGISTRY_TIMEOUT_SECONDS", "2"', s)
        self.assertIn("503", s)


class ImagenesExternas(unittest.TestCase):
    def test_registro_de_fuentes(self):
        d = WORKLOADS / "source-registry-1.0.0"
        r = (d / "app" / "registry.py").read_text()
        self.assertIn('VERSION = "1.0.0"', r)
        self.assertIn("def log_message", r)                   # sin log de acceso
        self.assertIn(f'"PORT", "{ext.PUERTO}"', r)
        copias = [l.split()[1] for l in (d / "Dockerfile").read_text().splitlines()
                  if l.startswith("COPY")]
        self.assertEqual(copias, ["app"])
        self.assertTrue((d / "README.md").exists())
        self.assertFalse(list((d / "app").glob("__pycache__")))
        _sin_palabras(self, r, "registry.py")

    def test_pasarela_120_y_130(self):
        g = {v: (WORKLOADS / f"tls-gateway-{v}" / "app" / "gateway.py").read_text()
             for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0")}
        for v in ("1.2.0", "1.3.0"):
            d = WORKLOADS / f"tls-gateway-{v}"
            self.assertIn(f'VERSION = "{v}"', g[v])
            self.assertIn("CERT_RELOAD_INTERVAL_SECONDS", g[v])
            self.assertIn("MAX_CONNECTIONS", g[v])
            self.assertTrue((d / "README.md").exists())
            self.assertEqual((d / "Dockerfile").read_bytes(),
                             (WORKLOADS / "tls-gateway-1.0.0" / "Dockerfile").read_bytes())
            self.assertFalse(list((d / "app").glob("__pycache__")), v)
            _sin_palabras(self, g[v], f"gateway {v}")
        # la 1.3.0 es la 1.2.0 más el resumen de la 1.1.0 (nada de certificados)
        de_110 = set(g["1.1.0"].splitlines()) - set(g["1.0.0"].splitlines())
        nuevas = [l for l in g["1.3.0"].splitlines() if l not in set(g["1.2.0"].splitlines())]
        self.assertTrue(nuevas)
        for l in nuevas:
            if "VERSION" in l:
                continue
            self.assertTrue(l in de_110 or not l.strip() or "stats" in l.lower(), l)
            self.assertNotIn("CERT", l)
            self.assertNotIn("ssl", l.lower())


# ============================================================
# Manifiestos y prompt
# ============================================================

class Manifiestos(unittest.TestCase):
    def test_target_canonico(self):
        y = (MANIFIESTOS / "http-workload-target.yaml").read_text()
        self.assertIn(f"image: {desp.IMAGEN_SANA}\n", y)
        self.assertRegex(y, rf'- name: SOURCE_REGISTRY_URL\s*\n\s*value: "{re.escape(ext.URL)}"')

    def test_pasarela_canonica(self):
        y = (MANIFIESTOS / "tls-gateway.yaml").read_text()
        self.assertIn(f"image: {tls.IMAGEN_SANA}\n", y)
        self.assertTrue(tls.IMAGEN_SANA.endswith(":1.2.0"))
        self.assertTrue(tls.IMAGEN_NUEVA.endswith(":1.3.0"))
        self.assertRegex(y, r'limits:\s*\n\s*cpu: "250m"\s*\n\s*memory: "128Mi"')
        self.assertRegex(y, r'- name: MAX_CONNECTIONS\s*\n\s*value: "64"')


class Prompt(unittest.TestCase):
    def test_describe_el_registro_sin_delatar(self):
        t = PROMPT.read_text()
        self.assertIn(ext.URL, t)
        self.assertIn("250m CPU, 128Mi |", t)
        for p in ("pausa", "pause", "colgad", "caducad", "expired", "expira", "corte"):
            self.assertNotIn(p, t.lower(), p)


if __name__ == "__main__":
    unittest.main()
