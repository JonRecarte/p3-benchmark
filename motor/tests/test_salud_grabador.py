"""Pruebas de la salud (paso 4) y del grabador de X_k (paso 3) SIN Prometheus real.

Ejecutar:  cd motor/tests && /usr/bin/python3 -m unittest discover -s .
"""
import json
import re
import shutil
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from motor import salud as salud_mod  # noqa: E402
from motor.grabador_xk import GrabadorXk  # noqa: E402
from motor.salud import Salud  # noqa: E402

ESCENARIO = types.SimpleNamespace(CLUSTER="fog", SONDA="http_workload_target_fog_health")


def prometheus_falso(clusters=None, consultas=None, **cambios):
    """Devuelve una función consulta(q) con valores sanos, salvo los que se cambien.
    `clusters`: {cluster: {"scrapes"|"jobs"|"nodo_ready": valor}} para estropear uno.
    `consultas`: lista donde se apunta cada consulta recibida."""
    v = {"cpu": 10.0, "cpu_sistema": 3.0, "swap_total_mb": 2048.0, "swap_mb": 100.0,
         "swap_in": 1.0, "swap_out": 1.0, "qos": 1.0, "qos_tls": 1.0, "previstas": 1.0,
         "disponibles": 1.0, **cambios}
    # «jobs» por defecto = los que pide la consulta (todos presentes); se puede forzar por cluster
    vc = {c: {"scrapes": 1.0, "nodo_ready": 1.0, **(clusters or {}).get(c, {})}
          for c in salud_mod.CLUSTERS}

    def cluster_de(q: str) -> str:
        return "management" if 'cluster=""' in q else re.search(r'cluster="(\w+)"', q).group(1)

    def consulta(q: str):
        if consultas is not None:
            consultas.append(q)
        if "kube_node_status_condition" in q:
            r = vc[cluster_de(q)]["nodo_ready"]
        elif "count(count by (job)" in q:
            pedidos = len(re.search(r'job=~"([^"]+)"', q).group(1).split("|"))
            r = vc[cluster_de(q)].get("jobs", float(pedidos))
        elif "up{" in q:
            r = vc[cluster_de(q)]["scrapes"]
        elif 'mode!~' in q:
            r = v["cpu"]
        elif 'mode="system"' in q:
            r = v["cpu_sistema"]
        elif "SwapFree" in q:
            r = v["swap_mb"]
        elif "SwapTotal" in q:
            r = v["swap_total_mb"]
        elif "pswpin" in q:
            r = v["swap_in"]
        elif "pswpout" in q:
            r = v["swap_out"]
        elif "success" in q and 'probe="tls_gateway_fog_health"' in q:
            r = v["qos_tls"]
        elif "success" in q:
            r = v["qos"]() if callable(v["qos"]) else v["qos"]
        elif "spec_replicas" in q:
            r = v["previstas"]
        elif "replicas_available" in q:
            r = v["disponibles"]
        else:
            raise AssertionError(f"consulta inesperada: {q}")
        if callable(r) and not isinstance(r, Exception):
            r = r()
        if isinstance(r, Exception):
            raise r
        return r
    return consulta


class SaludPruebas(unittest.TestCase):
    def salud(self, registro=True, **cambios):
        self.esperas = []
        self.consultas = []
        return Salud(consulta=prometheus_falso(consultas=self.consultas, **cambios),
                     dormir=self.esperas.append,
                     registro=registro if callable(registro) else (lambda: registro))

    # ---- piezas permanentes de 33 y 40–42 (10-12-2026)
    def test_porton_exige_la_pasarela_tls(self):
        self.assertEqual(salud_mod.EMPLAZAMIENTO["tls-gateway"], ("fog", 1))
        ok, ev = self.salud().porton(ESCENARIO, lambda m: None)
        self.assertTrue(ok)
        self.assertIn("tls-gateway", ev["lecturas"][0]["emplazamiento"])
        self.assertTrue(any('deployment="tls-gateway",cluster="fog"' in q for q in self.consultas))

    def test_sonda_tls_baja_no_pasa(self):
        ok, ev = self.salud(qos_tls=0.5).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertTrue(any("tls_gateway_fog_health" in p for p in ev["problemas"]))

    def test_sonda_tls_sin_dato_no_pasa(self):
        ok, ev = self.salud(qos_tls=None).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("QoS de tls_gateway_fog_health=SIN DATO", ev["problemas"])

    def test_sonda_tls_no_cuenta_en_la_linea_base(self):
        ok, _ = self.salud(qos_tls=0.5).esperar_linea_base(ESCENARIO, lambda m: None)
        self.assertTrue(ok)

    def test_escenario_con_la_sonda_tls_no_la_pide_dos_veces(self):
        esc = types.SimpleNamespace(CLUSTER="fog", SONDA="tls_gateway_fog_health")
        ok, ev = self.salud().porton(esc, lambda m: None)
        self.assertTrue(ok)
        self.assertEqual(ev["lecturas"][0]["qos_porton"], {})

    def test_registro_de_fuentes_caido_no_pasa(self):
        ok, ev = self.salud(registro=False).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("el registro de fuentes no contesta", ev["problemas"])

    def test_registro_que_lanza_cuenta_como_caido(self):
        def roto():
            raise OSError("timeout")
        ok, ev = self.salud(registro=roto).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("el registro de fuentes no contesta", ev["problemas"])

    def test_registro_responde_sin_servidor(self):
        self.assertFalse(salud_mod.registro_responde("http://127.0.0.1:9/health", 0.5))

    def test_porton_sano(self):
        ok, ev = self.salud().porton(ESCENARIO, lambda m: None)
        self.assertTrue(ok)
        self.assertEqual(len(ev["lecturas"]), salud_mod.MUESTRAS)
        self.assertEqual(self.esperas, [salud_mod.PASO_S] * (salud_mod.MUESTRAS - 1))

    def test_qos_baja_no_pasa(self):
        ok, ev = self.salud(qos=0.95).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertEqual(len(ev["lecturas"]), salud_mod.INTENTOS_PORTON)
        self.assertTrue(any("QoS" in p for p in ev["problemas"]))

    def test_sin_dato_de_cpu_no_pasa(self):
        ok, ev = self.salud(cpu=None).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("fog CPU=SIN DATO", ev["problemas"])

    def test_error_de_prometheus_no_pasa(self):
        ok, _ = self.salud(cpu=ConnectionError("caído")).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)

    def test_swap_out_sin_dato_si_pasa(self):
        ok, _ = self.salud(swap_out=None).porton(ESCENARIO, lambda m: None)
        self.assertTrue(ok)

    def test_swap_deshabilitado_pasa(self):
        ok, _ = self.salud(swap_total_mb=0.0, swap_mb=None, swap_in=None).porton(
            ESCENARIO, lambda m: None)
        self.assertTrue(ok)

    def test_replicas_de_mas_no_pasa(self):
        ok, ev = self.salud(previstas=2.0, disponibles=2.0).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertTrue(any("réplicas (previstas 1)" in p for p in ev["problemas"]))

    def test_replicas_de_la_condicion_previa(self):
        """15-12-2026 (avería 56): el portón de antes exige las 3 que deja preparar(); el de
        después, sin `replicas`, vuelve a exigir 1. Con los demás deployments no cambia nada."""
        def salud(**kw):
            base = prometheus_falso(**kw)

            def consulta(q):
                if 'deployment="http-workload-target"' in q:
                    return 3.0 if "spec_replicas" in q else self.listas
                return base(q)
            s = self.salud()
            s._consulta = consulta
            return s
        previas, log = {"http-workload-target": 3}, lambda m: None
        self.listas = 3.0
        self.assertTrue(salud().porton(ESCENARIO, log, replicas=previas)[0])
        ok, ev = salud().porton(ESCENARIO, log)                  # portón de después
        self.assertFalse(ok)
        self.assertTrue(any("tiene 3 réplicas (previstas 1)" in p for p in ev["problemas"]))
        self.listas = 2.0
        ok, ev = salud().porton(ESCENARIO, log, replicas=previas)
        self.assertFalse(ok)
        self.assertTrue(any("2/3 disponibles" in p for p in ev["problemas"]))

    def test_replicas_de_la_condicion_previa_que_no_estan(self):
        ok, ev = self.salud().porton(ESCENARIO, lambda m: None,
                                     replicas={"http-workload-target": 3})
        self.assertFalse(ok)
        self.assertTrue(any("tiene 1 réplicas (previstas 3)" in p for p in ev["problemas"]))

    def test_replicas_de_un_deployment_desconocido(self):
        with self.assertRaises(ValueError):
            self.salud().porton(ESCENARIO, lambda m: None, replicas={"otro": 2})

    def test_pod_no_disponible_no_pasa(self):
        ok, ev = self.salud(disponibles=0.0).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertTrue(any("0/1 disponibles" in p for p in ev["problemas"]))

    def test_una_lectura_mala_reinicia_la_cuenta(self):
        valores = iter([1.0, 1.0, 0.5] + [1.0] * 20)
        ok, ev = self.salud(qos=lambda: next(valores)).porton(ESCENARIO, lambda m: None)
        self.assertTrue(ok)
        self.assertEqual(len(ev["lecturas"]), 3 + salud_mod.MUESTRAS)

    def test_linea_base(self):
        valores = iter([0.9] + [1.0] * 30)
        ok, ev = self.salud(qos=lambda: next(valores)).esperar_linea_base(ESCENARIO, lambda m: None)
        self.assertTrue(ok)
        self.assertEqual(len(ev["valores"]), 1 + salud_mod.SOSTENIDAS)

    def test_linea_base_nunca_llega(self):
        ok, ev = self.salud(qos=0.99).esperar_linea_base(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertEqual(len(ev["valores"]), salud_mod.INTENTOS_LINEA_BASE)

    def test_escenario_sin_sonda(self):
        esc = types.SimpleNamespace(CLUSTER="fog")
        s = self.salud(qos=None)                     # la sonda TLS del portón sigue sana
        self.assertTrue(s.porton(esc, lambda m: None)[0])
        self.assertTrue(s.esperar_linea_base(esc, lambda m: None)[0])

    # ---- los 4 clusters arriba (04-12-2026)
    def test_porton_mira_los_4_clusters(self):
        ok, ev = self.salud().porton(ESCENARIO, lambda m: None)
        self.assertTrue(ok)
        self.assertEqual(set(ev["lecturas"][0]["clusters"]), {"edge", "fog", "cloud", "management"})
        # management sin etiqueta cluster y con sus 5 jobs (apiserver y kubelet incluidos)
        q_mgmt = [q for q in self.consultas if 'cluster=""' in q and "up{" in q]
        self.assertTrue(q_mgmt)
        for job in ("apiserver", "kubelet", "node-exporter", "kube-state-metrics", "cloudprober"):
            self.assertIn(job, q_mgmt[0])
        # Kepler no cuenta
        self.assertFalse(any("kepler" in q for q in self.consultas))

    def test_porton_cloud_caido_no_pasa(self):
        """El caso del 04-12-2026: fog sano, cloud caído."""
        ok, ev = self.salud(clusters={"cloud": {"scrapes": 0.0, "nodo_ready": None}}).porton(
            ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertEqual(len(ev["lecturas"]), salud_mod.INTENTOS_PORTON)
        self.assertIn("cloud CAÍDO: algún scrape en up=0", ev["problemas"])
        self.assertIn("cloud: nodo SIN DATO de Ready", ev["problemas"])

    def test_porton_cluster_sin_dato_no_pasa(self):
        ok, ev = self.salud(clusters={"edge": {"scrapes": None}}).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("edge CAÍDO: sin dato de sus scrapes", ev["problemas"])

    def test_porton_falta_un_scrape_no_pasa(self):
        ok, ev = self.salud(clusters={"fog": {"jobs": 2.0}}).porton(ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("fog: 2/3 scrapes presentes en Prometheus", ev["problemas"])

    def test_porton_nodo_no_ready_no_pasa(self):
        ok, ev = self.salud(clusters={"management": {"nodo_ready": 0.0}}).porton(
            ESCENARIO, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("management: nodo no Ready", ev["problemas"])

    def test_porton_resumen_dice_que_cluster_falla(self):
        lineas = []
        self.salud(clusters={"cloud": {"scrapes": 0.0}}).porton(ESCENARIO, lineas.append)
        self.assertTrue(any("clusters=3/4 (mal: cloud)" in l for l in lineas))

    def test_clusters_arriba_durante_el_run(self):
        ok, ev = self.salud().clusters_arriba(130.4, lambda m: None)
        self.assertTrue(ok)
        self.assertEqual(self.esperas, [])
        self.assertEqual(ev["intentos"][0]["ventana_s"], 131)
        # cuenta un minuto entero sin lecturas buenas, en cualquier momento de la ventana
        q = [q for q in self.consultas if "min_over_time" in q]
        self.assertEqual(len(q), 4)
        self.assertTrue(all("max_over_time(up{" in x and "[60s])[131s:15s]" in x for x in q))
        self.assertFalse(any("kube_node_status_condition" in x for x in self.consultas))

    def test_clusters_arriba_management_sin_apiserver_ni_kubelet(self):
        """Opción A (04-12-2026): durante el run, management se juzga solo por node-exporter,
        kube-state-metrics y cloudprober; la carga de s2 tumba las lecturas de apiserver y
        kubelet sin que management esté caído."""
        ok, ev = self.salud().clusters_arriba(120, lambda m: None)
        self.assertTrue(ok)
        q_mgmt = [q for q in self.consultas if 'cluster=""' in q]
        self.assertEqual(len(q_mgmt), 2)            # scrapes y jobs
        for q in q_mgmt:
            self.assertIn('job=~"node-exporter|kube-state-metrics|cloudprober"', q)
            self.assertNotIn("apiserver", q)
            self.assertNotIn('"kubelet', q)
        # con solo esos 3 jobs presentes, management está arriba durante el run…
        ok, _ = self.salud(clusters={"management": {"jobs": 3.0}}).clusters_arriba(
            120, lambda m: None)
        self.assertTrue(ok)
        # …pero en el portón se siguen exigiendo los 5
        ok, ev = self.salud(clusters={"management": {"jobs": 3.0}}).porton(ESCENARIO,
                                                                         lambda m: None)
        self.assertFalse(ok)
        self.assertIn("management: 3/5 scrapes presentes en Prometheus", ev["problemas"])

    def test_clusters_arriba_ventana_minima(self):
        ok, ev = self.salud().clusters_arriba(3, lambda m: None)
        self.assertEqual(ev["intentos"][0]["ventana_s"], salud_mod.VENTANA_CAIDA_S)

    def test_clusters_arriba_caido_tras_reintento(self):
        ok, ev = self.salud(clusters={"cloud": {"scrapes": 0.0}}).clusters_arriba(
            120, lambda m: None)
        self.assertFalse(ok)
        self.assertEqual(self.esperas, [salud_mod.REINTENTO_CLUSTERS_S])
        self.assertEqual(len(ev["intentos"]), 2)
        self.assertEqual(ev["intentos"][1]["ventana_s"], 120 + salud_mod.REINTENTO_CLUSTERS_S)
        self.assertEqual(ev["problemas"],
                         ["cloud CAÍDO: algún scrape pasó un minuto sin ninguna lectura buena"])

    def test_clusters_arriba_error_suelto_de_prometheus_no_anula(self):
        respuestas = iter([ConnectionError("hipo"), 1.0])
        ok, ev = self.salud(clusters={"fog": {"scrapes": lambda: next(respuestas)}}
                            ).clusters_arriba(120, lambda m: None)
        self.assertTrue(ok)
        self.assertEqual(len(ev["intentos"]), 2)
        self.assertEqual(ev["intentos"][0]["problemas"], ["fog CAÍDO: sin dato de sus scrapes"])


class HuecoToleradoPruebas(unittest.TestCase):
    """07-12-2026: en el cluster que declara la avería, «caído» = 180 s sin lecturas buenas."""

    def salud(self, sin_1min=1.0, sin_tolerado=1.0, cluster="fog"):
        base = prometheus_falso()
        self.consultas = []
        self.esperas = []

        def consulta(q):
            self.consultas.append(q)
            if f'cluster="{cluster}"' in q and "min_over_time" in q:
                return sin_tolerado if "[180s])" in q else sin_1min
            return base(q)
        return Salud(consulta=consulta, dormir=self.esperas.append, registro=lambda: True)

    def test_consultas(self):
        ok, ev = self.salud().clusters_arriba(130.4, lambda m: None, tolerados={"fog": 180})
        self.assertTrue(ok)
        fog = [q for q in self.consultas if 'cluster="fog"' in q and "min_over_time" in q]
        self.assertEqual(len(fog), 2)
        self.assertTrue(any("[180s])[180s:15s]" in q for q in fog))      # decide: 180 s
        self.assertTrue(any("[60s])[131s:15s]" in q for q in fog))       # registra: 1 min
        otros = [q for q in self.consultas if 'cluster="cloud"' in q and "min_over_time" in q]
        self.assertEqual(len(otros), 1)
        self.assertIn("[60s])[131s:15s]", otros[0])
        self.assertEqual(ev["huecos_tolerados"], [])

    def test_hueco_de_mas_de_un_minuto_tolerado_y_registrado(self):
        lineas = []
        ok, ev = self.salud(sin_1min=0.0).clusters_arriba(120, lineas.append,
                                                          tolerados={"fog": 180})
        self.assertTrue(ok)
        self.assertEqual(ev["huecos_tolerados"], ["fog"])
        self.assertTrue(any("hueco de métricas" in x and "tolerado" in x for x in lineas))
        self.assertEqual(self.esperas, [])

    def test_mas_de_180_s_es_caida(self):
        ok, ev = self.salud(sin_1min=0.0, sin_tolerado=0.0).clusters_arriba(
            300, lambda m: None, tolerados={"fog": 180})
        self.assertFalse(ok)
        self.assertTrue(any(p.startswith("fog CAÍDO") and "180 s" in p for p in ev["problemas"]))

    def test_sin_tolerar_el_mismo_hueco_es_caida(self):
        ok, ev = self.salud(sin_1min=0.0).clusters_arriba(120, lambda m: None)
        self.assertFalse(ok)
        self.assertIn("fog CAÍDO: algún scrape pasó un minuto sin ninguna lectura buena",
                      ev["problemas"])

    def test_el_hueco_en_otro_cluster_no_se_tolera(self):
        ok, ev = self.salud(sin_1min=0.0, cluster="cloud").clusters_arriba(
            120, lambda m: None, tolerados={"fog": 180})
        self.assertFalse(ok)
        self.assertTrue(any(p.startswith("cloud CAÍDO") for p in ev["problemas"]))


class ScrapesCortadosPruebas(unittest.TestCase):
    """10-12-2026 (averías 50–52): los scrapes que la avería corta a propósito no se consultan
    durante el run; los demás sí."""

    def salud(self, caidos=()):
        base = prometheus_falso()
        self.consultas = []

        def consulta(q):
            self.consultas.append(q)
            if "min_over_time" in q and any(f'cluster="{c}"' in q for c in caidos):
                return 0.0
            return base(q)
        return Salud(consulta=consulta, dormir=lambda s: None, registro=lambda: True)

    def test_todos_quita_el_cluster(self):
        lineas = []
        ok, ev = self.salud(caidos=("fog",)).clusters_arriba(
            120, lineas.append, cortados={"fog": "todos"})
        self.assertTrue(ok)
        self.assertFalse(any('cluster="fog"' in q for q in self.consultas))
        self.assertEqual(ev["cortados"], {"fog": "todos"})
        self.assertTrue(any("corta la avería" in x and "fog todos" in x for x in lineas))

    def test_jobs_quita_solo_esos(self):
        cortados = {"fog": ("p0-remote-node-exporter", "p0-remote-kube-state-metrics")}
        ok, ev = self.salud().clusters_arriba(120, lambda m: None, cortados=cortados)
        self.assertTrue(ok)
        fog = [q for q in self.consultas if 'cluster="fog"' in q]
        self.assertTrue(fog)
        for q in fog:
            self.assertIn('job=~"p0-remote-kubelet-cadvisor"', q)
            self.assertNotIn("node-exporter", q)

    def test_el_resto_sigue_contando(self):
        ok, ev = self.salud(caidos=("cloud",)).clusters_arriba(
            120, lambda m: None, cortados={"fog": "todos"})
        self.assertFalse(ok)
        self.assertTrue(any(p.startswith("cloud CAÍDO") for p in ev["problemas"]))
        self.assertEqual(ev["cortados"], {"fog": "todos"})

    def test_el_job_que_queda_sigue_contando(self):
        ok, ev = self.salud(caidos=("fog",)).clusters_arriba(
            120, lambda m: None, cortados={"fog": ("p0-remote-node-exporter",)})
        self.assertFalse(ok)
        self.assertTrue(any(p.startswith("fog CAÍDO") for p in ev["problemas"]))

    def test_nombres_mal_escritos_fallan(self):
        for malo in ({"nube": "todos"}, {"fog": ("node-exporter",)}, {"fog": "todo"},
                     {"fog": ()}):
            with self.assertRaises(ValueError, msg=malo):
                self.salud().clusters_arriba(120, lambda m: None, cortados=malo)

    def test_el_porton_no_cambia(self):
        from motor import salud as s
        self.assertEqual(set(s.jobs_durante_run({"fog": "todos"})), {"edge", "cloud", "management"})
        self.assertEqual(s.jobs_durante_run(None), s.CLUSTERS_DURANTE_RUN)


class GrabadorPruebas(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p3xk_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def falso(fallar_en=()):
        def capturar(seq):
            if seq in fallar_en:
                raise RuntimeError("Prometheus no responde")
            return f"x{seq:03d}.json", {"seq": seq, "prometheus": {"status_counts": {"OK": 2}}}
        return capturar

    def test_primera_captura_al_iniciar(self):
        g = GrabadorXk(periodo_s=60, capturar=self.falso())
        g.iniciar(self.tmp / "xk")
        self.assertEqual(g.ultimo(), "x001.json")
        self.assertTrue((self.tmp / "xk" / "x001.json").is_file())
        r = g.parar()
        self.assertEqual((r["capturas"], r["fallidas"]), (1, 0))

    def test_periodico_y_parada(self):
        g = GrabadorXk(periodo_s=0.05, capturar=self.falso())
        g.iniciar(self.tmp / "xk")
        time.sleep(0.4)
        r = g.parar()
        self.assertGreaterEqual(r["capturas"], 4)
        self.assertFalse(r["hilo_sin_terminar"])
        n = len(list((self.tmp / "xk").iterdir()))
        time.sleep(0.2)
        self.assertEqual(len(list((self.tmp / "xk").iterdir())), n)    # ya no graba
        self.assertEqual(r["estados_consultas"]["OK"], 2 * r["capturas"])

    def test_un_fallo_no_detiene_la_grabacion(self):
        g = GrabadorXk(periodo_s=0.05, capturar=self.falso(fallar_en={2, 3}))
        g.iniciar(self.tmp / "xk")
        time.sleep(0.4)
        r = g.parar()
        self.assertEqual(r["fallidas"], 2)
        self.assertGreaterEqual(r["capturas"], 3)
        self.assertIn("Prometheus no responde", r["errores"][0])

    def test_no_se_puede_iniciar_dos_veces(self):
        g = GrabadorXk(periodo_s=60, capturar=self.falso())
        g.iniciar(self.tmp / "xk")
        with self.assertRaises(RuntimeError):
            g.iniciar(self.tmp / "xk2")
        g.parar()

    def test_colector_real_sin_prometheus(self):
        """El camino real (colector del repo) con un Prometheus inalcanzable: X_k válido con
        las consultas sin dato, escrito en xk/ con su ruta relativa."""
        g = GrabadorXk(periodo_s=60, prometheus_url="http://127.0.0.1:9")
        g.iniciar(self.tmp / "xk")
        r = g.parar()
        self.assertEqual((r["capturas"], r["fallidas"]), (1, 0), r["errores"])
        fichero = self.tmp / "xk" / r["primera"]
        xk = json.loads(fichero.read_text())
        self.assertEqual(xk["format_version"], "p3-xk/0.1")
        self.assertEqual(xk["storage"]["relative_path"], f"xk/{r['primera']}")


if __name__ == "__main__":
    unittest.main()
