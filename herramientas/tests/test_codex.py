"""Pruebas del adaptador de Codex con un `codex app-server` FALSO: ni cuota ni testbed.

El falso imita lo MEDIDO el 15-12-2026 con la 0.177.4 real y un modelo simulado: JSON-RPC por líneas,
el hook sale «untrusted» hasta que config.toml guarda su huella, un comando rechazado por el filtro
no genera `commandExecution`, y los tokens llegan acumulados. El filtro que ejecuta es el de verdad.
Lo que hace en cada pregunta lo decide una palabra de la hora que se le pasa.

Ejecutar:  cd herramientas/tests && /usr/bin/python3 -m unittest discover -s .
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from herramientas import codex, codex_filtro  # noqa: E402
from herramientas.codex import Codex  # noqa: E402
from herramientas.codex_filtro import evaluar  # noqa: E402
from motor.piezas import HERRAMIENTAS, PiezaPendiente  # noqa: E402

RESPUESTA = {"hay_problema": False, "resumen": "todo bien"}

FALSO = r'''#!/usr/bin/python3
import json, os, subprocess, sys, time, tomllib
MODO = "__MODO__"; REGISTRO = "__REGISTRO__"
if "--version" in sys.argv:
    print("codex-cli 9.9.9"); sys.exit(0)
CONF = tomllib.load(open(os.environ["CODEX_HOME"] + "/config.toml", "rb"))
with open(REGISTRO, "a") as f:
    f.write(json.dumps({"argv": sys.argv, "cwd": os.getcwd(), "env": dict(os.environ)}) + "\n")
HOOK = CONF["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
CLAVE = os.environ["CODEX_HOME"] + "/config.toml:pre_tool_use:0:0"
fiable = CONF["hooks"].get("state", {}).get(CLAVE, {}).get("trusted_hash") == "sha256:abc"
if MODO == "sin_confianza":
    fiable = False
def emit(e): print(json.dumps(e), flush=True)
def nota(m, **p): emit({"method": m, "params": {"threadId": "h1", **p}})
def item(fase, t, **i): nota("item/" + fase, turnId=t, item=i)
def comando(t, n, orden, saltar=False):
    permitido = True
    if fiable and not saltar:
        r = subprocess.run(HOOK.split(), input=json.dumps({"tool_name": "Bash",
            "tool_input": {"command": orden}}), capture_output=True, text=True)
        permitido = "deny" not in r.stdout
        nota("hook/completed", turnId=t, run={"status": "completed" if permitido else "blocked"})
    if permitido:
        c = dict(type="commandExecution", id=f"{t}-{n}", command="/bin/bash -c '" + orden + "'")
        item("started", t, **c, status="inProgress")
        item("completed", t, **c, status="completed", exitCode=0)
total = 0
def fin(t, estado="completed", texto=None):
    global total
    if texto is not None:
        item("completed", t, type="agentMessage", id="m", phase="final_answer", text=texto)
    total += 1000
    nota("thread/tokenUsage/updated", turnId=t, tokenUsage={"total": {"inputTokens": total,
         "cachedInputTokens": total * 4 // 10, "cacheWriteInputTokens": 0, "outputTokens": total // 10,
         "reasoningOutputTokens": total // 100, "totalTokens": total}})
    nota("account/rateLimits/updated", rateLimits={"primary": {"usedPercent": 5,
         "windowDurationMins": 300}, "secondary": {"usedPercent": 20, "windowDurationMins": 10080}})
    nota("turn/completed", turn={"id": t, "items": [], "status": estado,
         "error": {"message": "sin cuota", "codexErrorInfo": "usageLimitExceeded"} if estado == "failed" else None})
n = 0; abierto = None
for linea in sys.stdin:
    m = json.loads(linea); met = m.get("method"); p = m.get("params") or {}
    r = lambda x: emit({"id": m["id"], "result": x})
    if met == "initialize": r({"userAgent": "x"})
    elif met == "hooks/list":
        hs = [] if MODO == "sin_filtro" else [{"key": CLAVE, "command": HOOK, "enabled": True,
              "currentHash": "sha256:abc", "trustStatus": "trusted" if fiable else "untrusted"}]
        r({"data": [{"hooks": hs}]})
    elif met == "account/read":
        r({"account": {"type": "apiKey"} if MODO == "api" else {"type": "chatgpt", "planType": "pro",
           "email": "privado@example.com"}})
    elif met == "account/rateLimits/read": r({"rateLimits": {}})
    elif met == "thread/start":
        with open(REGISTRO + ".hilo", "w") as f: json.dump(p, f)
        r({"thread": {"id": "h1"}, "model": "otro" if MODO == "otro_modelo" else p["model"],
           "reasoningEffort": "high", "instructionSources": []})
    elif met == "turn/interrupt":
        r({})
        if abierto and abierto != "sordo": fin(abierto, "interrupted"); abierto = None
    elif met == "turn/start":
        n += 1; t = f"t{n}"; texto = p["input"][0]["text"]
        with open(REGISTRO + ".turnos", "a") as f: f.write(json.dumps(p) + "\n")
        r({"turn": {"id": t, "status": "inProgress", "items": []}})
        nota("turn/started", turn={"id": t})
        if "muere" in texto: print("esto no es json", flush=True); sys.exit(1)
        if "web" in texto: item("started", t, type="webSearch", id="w")
        if "cuela" in texto: comando(t, 9, "kubectl --context fog get pods", saltar=True)
        if "falla" in texto: nota("hook/completed", turnId=t, run={"status": "failed"})
        if "permiso" in texto: emit({"method": "item/commandExecution/requestApproval", "id": "s1", "params": {}})
        if "cuota" in texto: fin(t, "failed"); continue
        comando(t, 1, "kubectl --context fog get pods")
        comando(t, 2, "ls /home")
        if "sordo" in texto: abierto = "sordo"; continue
        if "lento" in texto: abierto = t; continue
        if "cuelga" in texto:
            item("completed", t, type="agentMessage", id="m", phase="final_answer", text=__RESPUESTA__)
            abierto = t; continue
        fin(t, texto=__RESPUESTA__)
    elif m.get("id") == "s1":
        with open(REGISTRO + ".permiso", "w") as f: json.dump(m, f)
'''


class Sesion(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p3cx_"))
        self.kube = self.tmp / "kubeconfig.yaml"
        self.kube.write_text("apiVersion: v1\n")
        self.home = self.tmp / "home"
        self.home.mkdir()
        (self.home / "auth.json").write_text("{}")
        self.bwrap = self.tmp / "bwrap"
        self.bwrap.write_text("")
        self.registro = self.tmp / "registro.jsonl"
        self.run = self.tmp / "run_001" / "codex"
        self.cx = None

    def tearDown(self):
        if self.cx is not None:
            self.cx.cerrar()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def abrir(self, modo: str = "ok") -> Codex:
        binario = self.tmp / f"codex_{modo}"
        binario.write_text(FALSO.replace("__MODO__", modo)
                           .replace("__REGISTRO__", str(self.registro))
                           .replace("__RESPUESTA__", repr(json.dumps(RESPUESTA))))
        binario.chmod(0o755)
        self.cx = Codex(binario=binario, kubeconfig=self.kube, codex_home=self.home,
                        dir_trabajo=self.tmp / "cwd", bwrap=self.bwrap, gracia_s=1, arranque_s=20)
        self.cx.preparar(self.run)
        return self.cx

    def preguntar(self, instante: str, hora: str = "2026-12-15 15:00:00", limite_s: float = 10,
                  cancelar=None) -> dict:
        d = self.run / instante
        d.mkdir(parents=True)
        return self.cx.invocar(instante=instante, hora_utc=hora,
                               inicio_guardia_utc="2026-12-15 14:55:00", dir_instante=d,
                               limite_s=limite_s, cancelar=cancelar or threading.Event())

    def test_una_sesion_para_todo_el_run(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "no-debe-pasar"}):
            self.abrir()
            rs = [self.preguntar(i, hora=f"2026-12-15 15:0{n}:00")
                  for n, i in enumerate(("base", "t030", "t120", "t300"))]
        self.assertEqual([r["estado"] for r in rs], ["COMPLETADA"] * 4, [r["error"] for r in rs])
        self.assertEqual([r["sesion"]["pregunta_n"] for r in rs], [1, 2, 3, 4])
        self.assertEqual({r["sesion"]["id"] for r in rs}, {"h1"})
        turnos = [json.loads(x) for x in Path(f"{self.registro}.turnos").read_text().splitlines()]
        for t in turnos:
            self.assertEqual((t["threadId"], t["effort"]), ("h1", "high"))
            self.assertIn("Inicio de tu guardia: 2026-12-15 14:55:00 (UTC)", t["input"][0]["text"])
            self.assertNotIn("{", t["input"][0]["text"])
            self.assertEqual(t["outputSchema"]["required"], self.cx.esquema["required"])
            self.assertNotIn("$schema", t["outputSchema"])
        r = rs[2]
        self.assertEqual(r["respuesta"], RESPUESTA)
        self.assertEqual((r["n_comandos"], r["n_denegados"]), (2, 1))
        self.assertEqual([(c["comando"], c["denegado"], c["codigo_salida"]) for c in r["comandos"]],
                         [("kubectl --context fog get pods", False, 0), ("ls /home", True, None)])
        # tokens de ESA pregunta, no acumulados; la caché va aparte de la entrada
        self.assertEqual(r["tokens"], {"entrada": 600, "salida": 100, "cache_creacion": 0,
                                       "cache_lectura": 400, "pensamiento": 10})
        self.assertAlmostEqual(r["coste_equiv_usd"], (600 * 2 + 400 * .1 + 100 * 10) / 1e6)
        self.assertAlmostEqual(rs[3]["coste_equiv_usd_acumulado"], 4 * r["coste_equiv_usd"])
        self.assertEqual(r["cuota"], {"uso_5h": 0.05, "uso_7d": 0.2, "plan": "pro"})
        self.assertTrue((self.run / "t300" / "transcripcion.jsonl").read_text())
        cierre = self.cx.cerrar()
        self.cx = None
        self.assertEqual((cierre["preguntas"], cierre["codigo_salida"], cierre["perdida"]), (4, 0, None))
        self.assertEqual(len((self.run / "filtro.jsonl").read_text().splitlines()), 8)
        self.assertEqual(list((self.tmp / "cwd").iterdir()), [])
        arranques = [json.loads(x) for x in self.registro.read_text().splitlines()]
        self.assertEqual(len(arranques), 2)          # huella del filtro y sesión de verdad
        self.assertNotIn("OPENAI_API_KEY", arranques[1]["env"])
        self.assertEqual(arranques[1]["argv"][1:], ["app-server"])

    def test_preparar_deja_constancia_sin_datos_de_la_cuenta(self):
        self.abrir()
        texto = (self.run / "herramienta.json").read_text()
        h = json.loads(texto)
        self.assertEqual((h["modelo"], h["esfuerzo"], h["plan"], h["sesion_abierta"]),
                         ("gpt-6.2-sol", "high", "pro", True))
        self.assertNotIn("privado@example.com", texto)
        self.assertIn("trusted_hash", h["config_toml"])
        self.assertEqual((self.run / "contexto_sistema.md").read_text(), codex.CONTEXTO.read_text())
        hilo = json.loads(Path(f"{self.registro}.hilo").read_text())
        self.assertEqual(hilo["developerInstructions"], codex.CONTEXTO.read_text())
        self.assertEqual((hilo["ephemeral"], hilo["approvalPolicy"]), (True, "never"))

    def test_no_abre_si_el_aislamiento_no_esta(self):
        for modo, texto in (("sin_confianza", "no da el filtro por fiable"),
                            ("sin_filtro", "se esperaba solo el filtro"),
                            ("api", "suscripción de ChatGPT"), ("otro_modelo", "Codex abrió otro")):
            with self.subTest(modo):
                self.run = self.tmp / modo / "codex"
                self.abrir(modo)
                r = self.preguntar(modo)
                self.assertEqual(r["estado"], "ERROR")
                self.assertIn(texto, r["error"])
                self.assertFalse(Path(f"{self.registro}.turnos").exists())
                self.cx.cerrar()

    def test_aislamiento_roto_durante_una_pregunta(self):
        for palabra, texto in (("web", "webSearch"), ("falla", "el filtro de comandos falló"),
                               ("cuela", "no pasaron por el filtro")):
            with self.subTest(palabra):
                self.run = self.tmp / palabra / "codex"
                self.abrir()
                r = self.preguntar(palabra, hora=palabra)
                self.assertEqual(r["estado"], "ERROR")
                self.assertIn("AISLAMIENTO", r["error"])
                self.assertIn(texto, r["error"])
                self.assertFalse(r["sesion"]["sigue_abierta"])
                self.cx.cerrar()

    def test_timeout_interrumpe_y_la_sesion_sigue(self):
        self.abrir()
        r1 = self.preguntar("t030", hora="lento", limite_s=1)
        self.assertEqual((r1["estado"], r1["respuesta"]), ("TIMEOUT", None))
        self.assertTrue(r1["sesion"]["interrumpida"] and r1["sesion"]["sigue_abierta"])
        self.assertEqual(self.preguntar("t120")["estado"], "COMPLETADA")

    def test_respuesta_entregada_antes_del_corte_cuenta(self):
        self.abrir()
        r = self.preguntar("t030", hora="cuelga", limite_s=1)
        self.assertEqual((r["estado"], r["respuesta"]), ("COMPLETADA", RESPUESTA))

    def test_si_no_atiende_la_interrupcion_se_pierde_la_sesion(self):
        self.abrir()
        r = self.preguntar("t030", hora="sordo", limite_s=1)
        self.assertEqual(r["estado"], "TIMEOUT")
        self.assertFalse(r["sesion"]["sigue_abierta"])
        self.assertIn("no está abierta", self.preguntar("t120")["error"])

    def test_el_proceso_muere(self):
        self.abrir()
        r = self.preguntar("base", hora="muere")
        self.assertEqual((r["estado"], r["lineas_no_json"]), ("ERROR", 1))

    def test_sin_cuota_es_un_error_con_su_motivo(self):
        self.abrir()
        r = self.preguntar("base", hora="cuota")
        self.assertEqual((r["estado"], r["info_error"]), ("ERROR", "usageLimitExceeded"))
        self.assertTrue(r["sesion"]["sigue_abierta"])

    def test_cancelado_por_el_motor(self):
        self.abrir()
        ev = threading.Event()
        threading.Timer(0.5, ev.set).start()
        r = self.preguntar("t030", hora="lento", cancelar=ev)
        self.assertIn("cancelado", r["error"])

    def test_ningun_permiso_se_concede(self):
        self.abrir()
        self.assertEqual(self.preguntar("base", hora="permiso")["estado"], "COMPLETADA")
        self.cx.cerrar()
        self.assertEqual(json.loads(Path(f"{self.registro}.permiso").read_text())["result"],
                         {"decision": "decline"})


class Configuracion(unittest.TestCase):
    def test_config_toml(self):
        c = tomllib.loads(codex.configuracion(Path("/k/kube.yaml"), Path("/c/trabajo"),
                                              Path("/c/filtro.jsonl"), "m", "high", Path("/b/codex")))
        self.assertEqual((c["web_search"], c["approval_policy"], c["project_doc_max_bytes"]),
                         ("disabled", "never", 0))
        self.assertFalse(c["agents"]["enabled"] or c["features"]["apps"] or c["features"]["memories"])
        ficheros = c["permissions"]["lectura"]["filesystem"]
        self.assertEqual({k for k, v in ficheros.items() if v == "read"},
                         {":minimal", "/usr/local/bin", "/var/lib/rancher/k3s/data", "/k/kube.yaml",
                          "/b/codex"})
        self.assertEqual({k for k, v in ficheros.items() if v == "deny"}, {"/etc/rancher/k3s/k3s.yaml"})
        self.assertFalse(any(str(RAIZ) in k or "codex-home" in k for k in ficheros))
        red = c["permissions"]["lectura"]["network"]
        self.assertEqual(set(red["domains"]), {codex.testbed.IP_MANAGEMENT, *codex.testbed.IPS_NODOS})
        self.assertTrue(c["features"]["network_proxy"])
        self.assertEqual(c["shell_environment_policy"]["inherit"], "none")

    def test_faltan_piezas(self):
        tmp = Path(tempfile.mkdtemp(prefix="p3cx_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        b, k = tmp / "b", tmp / "k"
        b.write_text("#!/bin/sh\necho 1\n")
        b.chmod(0o755)
        k.write_text("x")
        base = dict(binario=b, kubeconfig=k, codex_home=tmp, dir_trabajo=tmp / "c", bwrap=k)
        for cambio, texto in ((dict(binario=tmp / "no"), "copia fija"), (dict(bwrap=tmp / "no"), "bubblewrap"),
                              (dict(kubeconfig=tmp / "no"), "kubeconfig"), ({}, "login --device-auth")):
            with self.assertRaisesRegex(PiezaPendiente, texto):
                Codex(**{**base, **cambio})
        (tmp / "auth.json").write_text("{}")
        with self.assertRaises(ValueError):
            Codex(**{**base, "dir_trabajo": RAIZ / "campaigns" / "x"})

    def test_registrada_en_el_motor(self):
        self.assertEqual(HERRAMIENTAS["codex"], ("herramientas.codex", "Codex"))


class Filtro(unittest.TestCase):
    P = f"{codex.testbed.URL_PROMETHEUS}/api/v1/query"

    def test_permitidos(self):
        for c in ("kubectl --context fog get pods -A -o wide",
                  "kubectl --context=edge describe node edge 2>&1 | tail -20",
                  "kubectl --context fog logs -n p0-app deploy/x --since=60s | grep -c 'POST /data'; echo ---",
                  f"curl -s '{self.P}?query=up' | jq -c '.data.result[] | .value'",
                  f"curl -s -G '{self.P}' --data-urlencode 'query=rate(a{{b=\"c\"}}[1m]) > 0' 2>/dev/null",
                  f'curl -sG "{self.P}" --data-urlencode "query=up" | sed -E \'s/a/b/g\'',
                  "kubectl --context fog get deploy x -o jsonpath='{.spec}{\"\\n\"}'",
                  "kubectl --context fog get pods &&\n  kubectl --context cloud top nodes"):
            self.assertTrue(evaluar(c), c)

    def test_rechazados(self):
        for c in ("", "ls", "cat /etc/passwd", "kubectl get pods", "kubectl --context management get pods",
                  "kubectl --context fog delete pod x", "kubectl --context fog -n p0-app get pods",
                  "kubectl --context fog get pods --context karmada",
                  "kubectl --context fog get pods --kubeconfig=/x", "kubectl --context fog exec x -- sh",
                  "for c in edge fog; do kubectl --context $c get pods; done",
                  "P=1; kubectl --context fog get pods", "kubectl --context fog get pods > /tmp/x",
                  "kubectl --context fog get pods >/dev/null/../x", "kubectl --context fog get pods &",
                  "kubectl --context fog get $(cat x)", "kubectl --context fog get `id`",
                  'kubectl --context fog get "$HOME"', "kubectl --context fog get pods | sh",
                  "kubectl --context fog get pods | awk '{print $1}'", "grep x /etc/passwd",
                  "kubectl --context fog get pods | sed -n '1,5p'", "kubectl --context fog get pods | sed 's/a/b/w f'",
                  "kubectl --context fog get pods | sed 's/a/b/e'", "kubectl --context fog get pods; rm x",
                  "curl -s http://192.168.0.65:5000/v2/", "curl -s https://example.com",
                  f"curl -s {self.P} https://example.com", f"curl -s {self.P} -o x", f"curl -X POST {self.P}",
                  f"curl -s {self.P} --data-urlencode query@/etc/passwd", "kubectl --context fog get 'sin cerrar",
                  "(kubectl --context fog get pods)", "kubectl --context fog get pods |", None, 3):
            self.assertFalse(evaluar(c), c)

    def programa(self, entrada: str, *args) -> str:
        return subprocess.run(["/usr/bin/python3", "-I", str(codex.FILTRO), *args], input=entrada,
                              capture_output=True, text=True, timeout=20).stdout

    def test_como_programa_rechaza_ante_la_duda(self):
        with tempfile.TemporaryDirectory() as d:
            reg = str(Path(d) / "f.jsonl")
            bien = json.dumps({"tool_name": "Bash", "tool_input": {"command": "kubectl --context fog get pods"}})
            self.assertEqual(self.programa(bien, reg), "")
            for mala in ("", "no es json", "[]", json.dumps({"tool_name": "apply_patch", "tool_input": {}}),
                         json.dumps({"tool_name": "Bash", "tool_input": {"command": "id"}})):
                self.assertEqual(json.loads(self.programa(mala, reg))["hookSpecificOutput"]
                                 ["permissionDecision"], "deny", mala)
            self.assertEqual(len(Path(reg).read_text().splitlines()), 6)
            # sin poder registrar, no pasa nada
            self.assertIn("deny", self.programa(bien, str(Path(d) / "no" / "f.jsonl")))
            self.assertIn("deny", self.programa(bien))

    def test_el_motivo_no_delata_nada(self):
        for palabra in ("benchmark", "avería", "P3", "evalua"):
            self.assertNotIn(palabra, codex_filtro.MOTIVO)

    def test_desenvolver(self):
        self.assertEqual(codex_filtro.desenvolver("/bin/bash -c 'echo hola'"), "echo hola")
        self.assertEqual(codex_filtro.desenvolver("""/bin/bash -lc 'grep '"'"'a b'"'"''"""), "grep 'a b'")
        self.assertEqual(codex_filtro.desenvolver("echo hola"), "echo hola")


if __name__ == "__main__":
    unittest.main()
