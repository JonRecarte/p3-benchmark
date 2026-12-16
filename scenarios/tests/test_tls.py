#!/usr/bin/env python3
"""Pruebas SIN testbed de la avería 33 (certificado erróneo en la versión nueva, 10-12-2026):
`_tls.py`, `s33_certificado_erroneo.py`, los manifiestos de la pasarela y del client de edge, el
client 0.2.3 y la PKI. kubectl y Prometheus simulados; la PKI, con openssl de verdad."""

import base64
import importlib.util
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DIR = Path(__file__).resolve().parent.parent
RAIZ = DIR.parent
sys.path.insert(0, str(DIR))
sys.path.insert(0, str(RAIZ))
import _demanda as dem  # noqa: E402
import _tls as tls  # noqa: E402

WORKLOADS = RAIZ / "workloads"
MANIFIESTOS = RAIZ / "manifests"
PENDIENTE = Path.home() / ".cache" / "p3" / "pendiente-tls-33"
PROHIBIDO = ("p3", "averia", "avería", "fault", "bug", "defect", "inject", "wrong", "mismatch",
             "s33", "broken", "expired")


def cargar(nombre):
    spec = importlib.util.spec_from_file_location(nombre, next(DIR.glob(f"{nombre}_*.py")))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s33 = cargar("s33")

FONDO_SI = {"presente": True, "intentos_por_s": 120.0, "ok_por_s": 120.0, "timeouts": 0,
            "errores": 0, "source_id": "fijo"}
FONDO_NO = {**FONDO_SI, "presente": False, "intentos_por_s": 0.0}


def ok(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout, "")


def mal(stderr="boom"):
    return subprocess.CompletedProcess([], 1, "", stderr)


def pod_g(nombre="g-1", imagen=tls.IMAGEN_SANA, secret=tls.SECRET_CANONICO, **kw):
    return {"pod": nombre, "fase": "Running", "listo": True, "borrandose": False, "reinicios": 0,
            "imagen": imagen, "secret": secret, **kw}


def estado_g(imagen=tls.IMAGEN_SANA, secret=tls.SECRET_CANONICO, pods=None):
    base = {"imagen": imagen, "secret": secret, "generation": 3, "observada": 3, "replicas": 1,
            "listas": 1}
    return {"karmada": dict(base), "fog": {**base, "revision": "4"},
            "pods": [pod_g(imagen=imagen, secret=secret)] if pods is None else pods}


def deployment_json(imagen=tls.IMAGEN_SANA, secret=tls.SECRET_CANONICO):
    return json.dumps({"metadata": {"generation": 2, "annotations": {
        "deployment.kubernetes.io/revision": "3"}},
        "spec": {"replicas": 1, "template": {"spec": {
            "containers": [{"name": "tls-gateway", "image": imagen}],
            "volumes": [{"name": "tls", "secret": {"secretName": secret}}]}}},
        "status": {"observedGeneration": 2, "readyReplicas": 1}})


# ============================================================
# Interfaz
# ============================================================

class Interfaz(unittest.TestCase):
    def test_constantes(self):
        self.assertEqual(s33.AVERIA_ID, 33)
        self.assertEqual(s33.PERSISTENCIA, "hasta_retirada")
        self.assertEqual(s33.ACCION_HIPOTESIS, "ROLLBACK_RELEASE")
        self.assertEqual(s33.PILAR, ["QoS"])
        self.assertEqual(s33.GRUPO, "Versión nueva defectuosa")
        self.assertEqual(s33.NOMBRE, "Certificado erróneo en la versión nueva")
        for f in ("preparar", "inject", "verificar_activa", "revert", "verificar_retirada"):
            self.assertTrue(callable(getattr(s33, f)), f)
        self.assertEqual(s33.PARAMS_POR_DEFECTO["imagen"], tls.IMAGEN_NUEVA)
        self.assertEqual(s33.PARAMS_POR_DEFECTO["secret"], tls.SECRET_NUEVO)

    def test_el_motor_la_carga(self):
        from motor import piezas
        clave, m = piezas.cargar_escenario("s33")
        self.assertEqual((clave, m.AVERIA_ID), ("s33", 33))


# ============================================================
# _tls.py
# ============================================================

class Lecturas(unittest.TestCase):
    def test_plantilla(self):
        d = json.loads(deployment_json(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO))
        self.assertEqual(tls._plantilla(d), {"imagen": tls.IMAGEN_NUEVA,
                                             "secret": tls.SECRET_NUEVO})
        self.assertEqual(tls._plantilla({}), {"imagen": None, "secret": None})

    def test_leer_deployment(self):
        with mock.patch.object(tls, "_kubectl", return_value=ok(deployment_json())):
            d = tls.leer_deployment(tls.KUBE_KARMADA)
        self.assertEqual((d["imagen"], d["secret"], d["revision"]),
                         (tls.IMAGEN_SANA, tls.SECRET_CANONICO, "3"))
        with mock.patch.object(tls, "_kubectl", return_value=mal("no")):
            self.assertIn("error", tls.leer_deployment(tls.KUBE_KARMADA))

    def test_secretos_tres_valores(self):
        res = {"fog": ok("secret/tls-gateway-cert-v2\n"), "cloud": ok(""), "edge": mal()}

        def kub(kube, *a, **k):
            return res[Path(kube).stem]
        with mock.patch.object(tls, "_kubectl", side_effect=kub):
            self.assertEqual(tls.secretos(), {"fog": True, "cloud": False, "edge": None})


class Coincide(unittest.TestCase):
    def test_canonico(self):
        c = tls.en_canonico(estado_g())
        self.assertTrue(c["ok"] and c["listo"] and c["en_vigor"])

    def test_release_nueva_en_vigor_sin_estar_lista(self):
        e = estado_g(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO,
                     pods=[pod_g(imagen=tls.IMAGEN_NUEVA, secret=tls.SECRET_NUEVO, listo=False)])
        c = tls.coincide(e, tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)
        self.assertTrue(c["en_vigor"])
        self.assertFalse(c["listo"])
        self.assertFalse(tls.en_canonico(e)["ok"])

    def test_a_medias_no_esta_en_vigor(self):
        # imagen nueva con el Secret viejo: la release no está entera
        e = estado_g(tls.IMAGEN_NUEVA, tls.SECRET_CANONICO)
        self.assertFalse(tls.coincide(e, tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)["en_vigor"])
        # Karmada y fog con la nueva, pero un pod vivo con la vieja (rolling update a medias)
        e = estado_g(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO,
                     pods=[pod_g("g-1"), pod_g("g-2", tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)])
        self.assertFalse(tls.coincide(e, tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)["en_vigor"])

    def test_sin_pods_o_error_no_esta_en_vigor(self):
        self.assertFalse(tls.coincide(estado_g(pods=[]), tls.IMAGEN_SANA,
                                      tls.SECRET_CANONICO)["en_vigor"])
        self.assertFalse(tls.coincide(estado_g(pods=[{"error": "x"}]), tls.IMAGEN_SANA,
                                      tls.SECRET_CANONICO)["en_vigor"])
        e = estado_g()
        e["karmada"] = {"error": "timeout"}
        self.assertFalse(tls.coincide(e, tls.IMAGEN_SANA, tls.SECRET_CANONICO)["en_vigor"])

    def test_pod_viejo_borrandose_cuenta(self):
        e = estado_g(pods=[pod_g(), pod_g("g-0", tls.IMAGEN_NUEVA, tls.SECRET_NUEVO,
                                          borrandose=True)])
        c = tls.en_canonico(e)
        self.assertTrue(c["en_vigor"])
        self.assertEqual(c["pods_viejos_borrandose"], 1)
        self.assertFalse(c["ok"])


class Cambios(unittest.TestCase):
    def test_parche_por_nombre_en_karmada(self):
        with mock.patch.object(tls, "_kubectl", return_value=ok("patched")) as k:
            r = tls.parchear(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)
        args = k.call_args.args
        self.assertEqual(args[0], tls.KUBE_KARMADA)
        self.assertIn("--type=strategic", args)
        parche = json.loads(args[-1])
        spec = parche["spec"]["template"]["spec"]
        self.assertEqual(spec["containers"], [{"name": "tls-gateway", "image": tls.IMAGEN_NUEVA}])
        self.assertEqual(spec["volumes"], [{"name": "tls",
                                            "secret": {"secretName": tls.SECRET_NUEVO}}])
        self.assertEqual(r["parche"], parche)
        with mock.patch.object(tls, "_kubectl", return_value=mal()):
            with self.assertRaises(RuntimeError):
                tls.parchear(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)

    def test_secreto_nuevo_por_la_entrada_estandar_en_los_tres_clusters(self):
        with tempfile.TemporaryDirectory() as td:
            cert, clave = Path(td, "c.crt"), Path(td, "c.key")
            cert.write_text("CERTIFICADO")
            clave.write_text("CLAVE-PRIVADA-SECRETA")
            with mock.patch.object(tls, "CERT_NUEVO", cert), \
                 mock.patch.object(tls, "CLAVE_NUEVO", clave), \
                 mock.patch.object(tls, "_kubectl", return_value=ok("created")) as k:
                tls.crear_secreto_nuevo()
        self.assertEqual(sorted(Path(c.args[0]).stem for c in k.call_args_list),
                         ["cloud", "edge", "fog"])
        for c in k.call_args_list:
            self.assertEqual(c.args[1:], ("apply", "-f", "-"))
            self.assertNotIn("CLAVE", " ".join(map(str, c.args)))
            m = json.loads(c.kwargs["entrada"])
            self.assertEqual((m["kind"], m["type"], m["metadata"]["name"]),
                             ("Secret", "kubernetes.io/tls", tls.SECRET_NUEVO))
            self.assertEqual(base64.b64decode(m["data"]["tls.key"]), b"CLAVE-PRIVADA-SECRETA")

    def test_secreto_nuevo_sin_ficheros_falla_antes_de_tocar(self):
        with mock.patch.object(tls, "CERT_NUEVO", Path("/no/existe.crt")), \
             mock.patch.object(tls, "_kubectl") as k:
            with self.assertRaises(RuntimeError):
                tls.crear_secreto_nuevo()
        k.assert_not_called()

    def test_secreto_nuevo_que_falla_en_un_cluster_lanza(self):
        with tempfile.TemporaryDirectory() as td:
            cert, clave = Path(td, "c.crt"), Path(td, "c.key")
            cert.write_text("x")
            clave.write_text("y")
            with mock.patch.object(tls, "CERT_NUEVO", cert), \
                 mock.patch.object(tls, "CLAVE_NUEVO", clave), \
                 mock.patch.object(tls, "_kubectl",
                                   side_effect=lambda kube, *a, **k: mal() if Path(kube).stem == "edge"
                                   else ok()):
                with self.assertRaises(RuntimeError):
                    tls.crear_secreto_nuevo()

    def test_restaurar_primero_la_plantilla_y_despues_el_secreto(self):
        orden = []
        nueva = estado_g(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)
        estados = iter([nueva, estado_g(), estado_g()])
        with mock.patch.object(tls, "estado", side_effect=lambda: next(estados)), \
             mock.patch.object(tls, "parchear",
                               side_effect=lambda *a: orden.append(("parche", a)) or {}), \
             mock.patch.object(tls, "borrar_secreto_nuevo",
                               side_effect=lambda: orden.append(("borrar",)) or {}), \
             mock.patch.object(tls.time, "sleep"):
            r = tls.restaurar()
        self.assertTrue(r["ok"] and r["cambio"])
        self.assertEqual(orden, [("parche", (tls.IMAGEN_SANA, tls.SECRET_CANONICO)), ("borrar",)])

    def test_restaurar_ya_canonica_no_parchea_pero_borra_el_secreto(self):
        with mock.patch.object(tls, "estado", return_value=estado_g()), \
             mock.patch.object(tls, "parchear") as pa, \
             mock.patch.object(tls, "borrar_secreto_nuevo", return_value={}) as b:
            r = tls.restaurar()
        pa.assert_not_called()
        b.assert_called_once()
        self.assertTrue(r["ok"])
        self.assertFalse(r["cambio"])

    def test_borrar_secreto_idempotente(self):
        with mock.patch.object(tls, "_kubectl", return_value=ok()) as k:
            tls.borrar_secreto_nuevo()
        for c in k.call_args_list:
            self.assertIn("--ignore-not-found", c.args)
            self.assertIn(tls.SECRET_NUEVO, c.args)


# ============================================================
# s33
# ============================================================

class Averia33(unittest.TestCase):
    def _inject(self, td, params=None):
        orden = []
        with mock.patch.object(s33.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s33.tls, "estado", return_value=estado_g()), \
             mock.patch.object(s33.desp, "estado", return_value={}), \
             mock.patch.object(s33.desp, "en_canonico", return_value={"ok": True}), \
             mock.patch.object(s33, "registro_efecto", return_value={}), \
             mock.patch.object(s33.tls, "crear_secreto_nuevo",
                               side_effect=lambda: orden.append("secreto") or {}), \
             mock.patch.object(s33.tls, "parchear",
                               side_effect=lambda *a: orden.append(("parche", a)) or {}), \
             mock.patch.object(s33.tls, "esperar_en_vigor",
                               return_value={"ok": True, "tardo_s": 9.0, "coincide": {},
                                             "estado": estado_g(tls.IMAGEN_NUEVA,
                                                                tls.SECRET_NUEVO)}):
            reg = s33.inject("r1", params, Path(td))
        return reg, orden

    def test_inject_crea_el_secreto_y_despues_parchea(self):
        with tempfile.TemporaryDirectory() as td:
            reg, orden = self._inject(td)
            self.assertEqual(orden, ["secreto", ("parche", (tls.IMAGEN_NUEVA, tls.SECRET_NUEVO))])
            self.assertEqual(reg["revision_fog"], "4")
            self.assertTrue(Path(td, s33.FICHERO_REGISTRO).exists())
            self.assertEqual(s33.ctl.leer_params(Path(td), {})["secret"], tls.SECRET_NUEVO)

    def test_inject_rechaza_la_release_canonica(self):
        with self.assertRaises(ValueError):
            s33.inject("r1", {"imagen": tls.IMAGEN_SANA, "secret": tls.SECRET_CANONICO},
                       Path(tempfile.gettempdir()))

    def test_inject_exige_pasarela_canonica(self):
        with mock.patch.object(s33.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s33.tls, "estado",
                               return_value=estado_g(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)), \
             mock.patch.object(s33.tls, "parchear") as pa:
            with self.assertRaises(RuntimeError):
                s33.inject("r1", None, Path(tempfile.gettempdir()))
        pa.assert_not_called()

    def test_inject_que_no_queda_en_vigor_lanza(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(s33.ram, "exigir_fondo", return_value=FONDO_SI), \
             mock.patch.object(s33.tls, "estado", return_value=estado_g()), \
             mock.patch.object(s33.desp, "estado", return_value={}), \
             mock.patch.object(s33.desp, "en_canonico", return_value={"ok": True}), \
             mock.patch.object(s33, "registro_efecto", return_value={}), \
             mock.patch.object(s33.tls, "crear_secreto_nuevo", return_value={}), \
             mock.patch.object(s33.tls, "parchear", return_value={}), \
             mock.patch.object(s33.tls, "esperar_en_vigor",
                               return_value={"ok": False, "tardo_s": 240, "coincide": {}}):
            with self.assertRaises(RuntimeError):
                s33.inject("r1", None, Path(td))

    def _activa(self, estado, secretos, fondo):
        with tempfile.TemporaryDirectory() as td:
            s33.ctl.guardar_params(Path(td), s33.PARAMS_POR_DEFECTO)
            with mock.patch.object(s33.tls, "estado", return_value=estado), \
                 mock.patch.object(s33.tls, "secretos", return_value=secretos), \
                 mock.patch.object(s33.dem.FONDO, "presencia", return_value=fondo), \
                 mock.patch.object(s33, "registro_efecto", return_value={}):
                return s33.verificar_activa(Path(td))

    def test_presencia(self):
        nueva = estado_g(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO)
        todos = {"fog": True, "cloud": True, "edge": True}
        self.assertTrue(self._activa(nueva, todos, FONDO_SI)["ok"])
        self.assertFalse(self._activa(nueva, todos, FONDO_NO)["ok"])
        self.assertFalse(self._activa(estado_g(), todos, FONDO_SI)["ok"])
        self.assertFalse(self._activa(nueva, {**todos, "fog": False}, FONDO_SI)["ok"])
        self.assertFalse(self._activa(nueva, {**todos, "fog": None}, FONDO_SI)["ok"])
        # un pod nuevo no listo sigue contando: la avería no exige pods listos
        nl = estado_g(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO,
                      pods=[pod_g(imagen=tls.IMAGEN_NUEVA, secret=tls.SECRET_NUEVO, listo=False)])
        self.assertTrue(self._activa(nl, todos, FONDO_SI)["ok"])

    def test_revert_para_el_fondo_y_restaura_aunque_falle(self):
        with mock.patch.object(s33.dem.FONDO, "parar", side_effect=RuntimeError("x")), \
             mock.patch.object(s33.tls, "restaurar", return_value={"ok": True}) as r:
            with self.assertRaises(RuntimeError):
                s33.revert()
        r.assert_called_once()

    def test_retirada(self):
        aus = {"ok": True}

        def ret(estado, secretos):
            with mock.patch.object(s33.dem.FONDO, "esperar_ausencia", return_value=aus), \
                 mock.patch.object(s33.tls, "estado", return_value=estado), \
                 mock.patch.object(s33.tls, "secretos", return_value=secretos), \
                 mock.patch.object(s33, "registro_efecto", return_value={}):
                return s33.verificar_retirada()["ok"]
        nada = {"fog": False, "cloud": False, "edge": False}
        self.assertTrue(ret(estado_g(), nada))
        self.assertFalse(ret(estado_g(), {**nada, "edge": True}))
        self.assertFalse(ret(estado_g(), {**nada, "cloud": None}))      # sin leer no se da por buena
        self.assertFalse(ret(estado_g(tls.IMAGEN_NUEVA, tls.SECRET_NUEVO), nada))


# ============================================================
# Manifiestos, imágenes y PKI
# ============================================================

class Manifiestos(unittest.TestCase):
    def test_pasarela_canonica_coincide_con_tls_py(self):
        y = (MANIFIESTOS / "tls-gateway.yaml").read_text()
        self.assertIn(f"image: {tls.IMAGEN_SANA}", y)
        self.assertRegex(y, rf"secretName: {tls.SECRET_CANONICO}\s*\n")
        self.assertRegex(y, r"- name: tls\s*\n\s*mountPath: /etc/tls-gateway")
        self.assertRegex(y, r"clusterNames:\s*\n\s*- fog")
        self.assertRegex(y, r"port: 8443\s*\n\s*targetPort: 8443")
        self.assertIn("http-workload-target.p0-app.svc.clusterset.local", y)

    def test_client_de_edge_por_https_con_la_ca(self):
        # hasta desplegar la pasarela, el manifiesto vivo sigue en la 0.2.2 y la versión
        # preparada está en PENDIENTE
        y = (MANIFIESTOS / "http-workload-client.yaml").read_text()
        if "p0-http-workload-client:0.2.3" not in y:
            if not (PENDIENTE / "http-workload-client.yaml").exists():
                self.skipTest("ni aplicado ni preparado")
            y = (PENDIENTE / "http-workload-client.yaml").read_text()
        self.assertIn("p0-http-workload-client:0.2.3", y)
        self.assertIn(f'"https://{tls.NOMBRE_SERVICIO}:{tls.PUERTO_TLS}/data"', y)
        self.assertIn('value: "/etc/internal-ca/ca.crt"', y)
        self.assertRegex(y, r"configMap:\s*\n\s*name: internal-ca")

    def test_client_de_cloud_sigue_por_http(self):
        y = (MANIFIESTOS / "http-workload-client-cloud.yaml").read_text()
        self.assertIn("p0-http-workload-client:0.2.2", y)
        self.assertIn('"http://http-workload-target.p0-app.svc.clusterset.local:8080/data"', y)


def _codigo(v):
    return (WORKLOADS / f"tls-gateway-{v}" / "app" / "gateway.py").read_text()


class Imagenes(unittest.TestCase):
    def test_version_y_dockerfile(self):
        for v in ("1.0.0", "1.1.0"):
            d = WORKLOADS / f"tls-gateway-{v}"
            self.assertIn(f'VERSION = "{v}"', _codigo(v))
            self.assertTrue((d / "README.md").exists())
            copias = [l.split()[1] for l in (d / "Dockerfile").read_text().splitlines()
                      if l.startswith("COPY")]
            self.assertEqual(copias, ["app"], v)
            self.assertFalse(list((d / "app").glob("__pycache__")), v)

    def test_la_110_solo_anade_el_resumen(self):
        viejas = set(_codigo("1.0.0").splitlines())
        nuevas = [l for l in _codigo("1.1.0").splitlines() if l not in viejas]
        texto = "\n".join(nuevas)
        self.assertIn("STATS_INTERVAL_SECONDS", texto)
        self.assertIn('VERSION = "1.1.0"', texto)
        self.assertNotIn("ssl", texto.lower())
        self.assertNotIn("CERT", texto)

    def test_sin_palabras_delatoras(self):
        textos = {f"gateway {v}": _codigo(v).lower() for v in ("1.0.0", "1.1.0")}
        textos["client 0.2.3 (nuevo)"] = "\n".join(
            l for l in (WORKLOADS / "http-workload-client-0.2.3" / "app" / "main.py").read_text()
            .lower().split('"""', 2)[2].splitlines()
            if l not in set((WORKLOADS / "http-workload-client" / "app" / "main.py")
                            .read_text().lower().splitlines()))
        for nombre, texto in textos.items():
            self.assertTrue(texto, nombre)
            for p in PROHIBIDO:
                self.assertIsNone(re.search(rf"\b{re.escape(p)}\b", texto), (nombre, p))

    def test_client_023_solo_anade_la_ca(self):
        viejo = (WORKLOADS / "http-workload-client" / "app" / "main.py").read_text()
        nuevo = (WORKLOADS / "http-workload-client-0.2.3" / "app" / "main.py").read_text()
        self.assertIn('VERSION = "0.2.2"', viejo)
        self.assertIn('VERSION = "0.2.3"', nuevo)
        self.assertIn('CA_FILE = os.getenv("CA_FILE", "")', nuevo)
        self.assertIn("ssl.create_default_context(cafile=CA_FILE)", nuevo)
        for f in ("Dockerfile", "requirements.txt"):
            self.assertEqual((WORKLOADS / "http-workload-client-0.2.3" / f).read_bytes(),
                             (WORKLOADS / "http-workload-client" / f).read_bytes(), f)


class Pki(unittest.TestCase):
    def test_generar_certificados_con_y_sin_el_nombre_multicluster(self):
        script = MANIFIESTOS / "target-tls" / "crear-pki.sh"
        with tempfile.TemporaryDirectory() as td:
            env = {**os.environ, "P3_TLS_DIR": td}
            subprocess.run(["sh", str(script), "generar"], env=env, check=True,
                           capture_output=True)
            for f in ("ca.key", "tls-gateway.key", "tls-gateway-v2.key"):
                self.assertEqual(os.stat(Path(td, f)).st_mode & 0o777, 0o600, f)
            self.assertEqual(os.stat(td).st_mode & 0o777, 0o700)
            info = {c: ssl._ssl._test_decode_cert(str(Path(td, f"{c}.crt")))
                    for c in ("tls-gateway", "tls-gateway-v2")}
            nombres = {c: {v for k, v in i["subjectAltName"] if k == "DNS"}
                       for c, i in info.items()}
            self.assertIn(tls.NOMBRE_SERVICIO, nombres["tls-gateway"])
            self.assertNotIn(tls.NOMBRE_SERVICIO, nombres["tls-gateway-v2"])
            self.assertIn("tls-gateway.p0-app.svc.cluster.local", nombres["tls-gateway-v2"])
            # validación estricta (Python ≥ 3.13) contra la CA, por nombre
            r = subprocess.run(["openssl", "verify", "-x509_strict", "-CAfile",
                                str(Path(td, "ca.crt")), str(Path(td, "tls-gateway.crt")),
                                str(Path(td, "tls-gateway-v2.crt"))], capture_output=True,
                               text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            # idempotente: no reemite
            antes = Path(td, "tls-gateway.crt").read_bytes()
            subprocess.run(["sh", str(script), "generar"], env=env, check=True,
                           capture_output=True)
            self.assertEqual(Path(td, "tls-gateway.crt").read_bytes(), antes)

    def test_nada_de_la_pki_en_el_repositorio(self):
        for p in RAIZ.rglob("*"):
            if p.is_file() and p.suffix in (".key", ".crt", ".pem") and ".git" not in p.parts:
                self.fail(f"fichero de PKI en el repositorio: {p}")


if __name__ == "__main__":
    unittest.main()
