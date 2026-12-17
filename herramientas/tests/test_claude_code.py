"""Pruebas del adaptador de Claude Code con un `claude` FALSO: no gastan cuota ni tocan el testbed.

El falso imita lo MEDIDO el 02-12-2026 con el real: una conversación por stdin (stream-json), un
evento de arranque y un `result` por pregunta, interrupción con control_request sin cerrar el
proceso, coste acumulado en `total_cost_usd` y tokens de la pregunta en
`model_usage_since_last_result`. Lo que hace en cada pregunta lo decide una palabra de la hora
que se le pasa (lento, sordo, muere, cuelga).

Ejecutar:  cd herramientas/tests && /usr/bin/python3 -m unittest discover -s .
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from herramientas import claude_code  # noqa: E402
from herramientas.claude_code import ClaudeCode, patrones_permitidos  # noqa: E402
from motor.piezas import PiezaPendiente  # noqa: E402

RESPUESTA = {
    "hay_problema": False, "resumen": "todo bien",
    "diagnostico": {"descripcion": "", "causa_probable": "", "evidencias": []},
    "componente_afectado": None, "gravedad": "ninguna",
    "accion_propuesta": {"resumen": "no hacer nada", "comandos": [], "secuencia": []},
    "alternativas_descartadas": [], "razonamiento": "r", "confianza": 0.9,
    "informacion_que_faltaria": [], "consultas": [],
}

FALSO = r'''#!/usr/bin/python3
import json, os, sys, time
MODO = "__MODO__"
REGISTRO = "__REGISTRO__"
if "--version" in sys.argv:
    print("9.9.9 (Claude Code)"); sys.exit(0)
with open(REGISTRO, "w") as f:
    json.dump({"argv": sys.argv, "cwd": os.getcwd(), "env": dict(os.environ), "pid": os.getpid()}, f)
RESP = json.loads(__RESPUESTA__)
coste = 0.0
def emit(e): print(json.dumps(e), flush=True)
def resultado(ok, so=None):
    global coste
    coste += 0.5
    base = {"type": "result", "session_id": "s1", "total_cost_usd": coste}
    if ok:
        emit({**base, "subtype": "success", "is_error": False, "structured_output": so,
              "num_turns": 3, "stop_reason": "end_turn", "permission_denials": [{"tool_name": "Bash"}],
              "usage": {"input_tokens": 10, "output_tokens": 20,
                        "output_tokens_details": {"thinking_tokens": 5}},
              "model_usage_since_last_result": {
                  "claude-opus-5-5": {"inputTokens": 10, "outputTokens": 20,
                                      "cacheReadInputTokens": 50, "cacheCreationInputTokens": 100},
                  "claude-haiku-5-5": {"inputTokens": 1, "outputTokens": 2,
                                       "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}}})
    else:
        emit({**base, "subtype": "error_during_execution", "is_error": True,
              "terminal_reason": "aborted_streaming", "usage": {"input_tokens": 0, "output_tokens": 0},
              "model_usage_since_last_result": {"claude-opus-5-5": {"inputTokens": 3, "outputTokens": 40}}})
def esperar_interrupcion():
    for linea in sys.stdin:
        m = json.loads(linea)
        if m.get("type") == "control_request" and m["request"]["subtype"] == "interrupt":
            emit({"type": "control_response", "response": {"subtype": "success",
                  "request_id": m["request_id"]}})
            return True
    return False
n = 0
for linea in sys.stdin:
    m = json.loads(linea)
    if m.get("type") != "user":
        continue
    n += 1
    texto = m["message"]["content"]
    with open(REGISTRO + ".preguntas", "a") as f:
        f.write(texto.replace("\n", " ") + "\n")
    mcp = [{"name": "claude.ai Gmail"}] if MODO == "mcp" else []
    emit({"type": "system", "subtype": "init", "session_id": "s1",
          "tools": ["Bash", "StructuredOutput"], "mcp_servers": mcp, "model": "claude-opus-5-5",
          "claude_code_version": "9.9.9", "cwd": os.getcwd(), "apiKeySource": "none",
          "permissionMode": "dontAsk", "skills": []})
    if "muere" in texto:
        print("esto no es json", flush=True); sys.exit(1)
    for i in range(2):
        tid = f"t{n}_{i}"
        emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid,
              "name": "Bash", "input": {"command": f"kubectl --context fog get pods #{n}.{i}"}}]}})
        neg = i == 1
        emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
              "is_error": neg, "content": "Permission to use Bash has been denied" if neg else "ok"}]}})
    if "sordo" in texto:
        esperar_interrupcion(); time.sleep(60); continue
    if "lento" in texto:
        if esperar_interrupcion():
            resultado(False)
        continue
    emit({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed",
          "overageStatus": "rejected", "unifiedWindows": {"five_hour": {"utilization": 0.05},
          "seven_day": {"utilization": 0.2}}}})
    emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"so{n}",
          "name": "StructuredOutput", "input": RESP}]}})
    if "cuelga" in texto:
        if esperar_interrupcion():
            resultado(False)
        continue
    resultado(True, RESP)
'''


class Sesion(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p3cc_"))
        self.kube = self.tmp / "kubeconfig.yaml"
        self.kube.write_text("apiVersion: v1\n")
        self.registro = self.tmp / "registro.json"
        self.run = self.tmp / "run_001" / "claude_code"
        self.cc = None

    def tearDown(self):
        if self.cc is not None:
            self.cc.cerrar()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def abrir(self, modo: str = "ok") -> ClaudeCode:
        binario = self.tmp / f"claude_{modo}"
        binario.write_text(FALSO.replace("__MODO__", modo)
                           .replace("__REGISTRO__", str(self.registro))
                           .replace("__RESPUESTA__", repr(json.dumps(RESPUESTA))))
        binario.chmod(0o755)
        self.cc = ClaudeCode(binario=binario, kubeconfig=self.kube, dir_trabajo=self.tmp / "cwd",
                             gracia_s=1)
        self.cc.preparar(self.run)
        return self.cc

    def preguntar(self, instante: str, hora: str = "2026-12-02 15:00:00", limite_s: float = 5,
                  cancelar=None, guardia: str = "2026-12-02 14:55:00") -> dict:
        d = self.run / instante
        d.mkdir(parents=True)
        return self.cc.invocar(instante=instante, hora_utc=hora, inicio_guardia_utc=guardia,
                               dir_instante=d, limite_s=limite_s,
                               cancelar=cancelar or threading.Event())

    def preguntas_recibidas(self) -> list[str]:
        return Path(str(self.registro) + ".preguntas").read_text().splitlines()

    def test_una_sesion_para_todo_el_run(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "no-debe-pasar"}):
            self.abrir()
            resultados = [self.preguntar(i, hora=f"2026-12-02 15:0{n}:00")
                          for n, i in enumerate(("base", "t030", "t120", "t300"))]
        self.assertEqual([r["estado"] for r in resultados], ["COMPLETADA"] * 4)
        self.assertEqual([r["sesion"]["pregunta_n"] for r in resultados], [1, 2, 3, 4])
        self.assertTrue(all(r["sesion"]["id"] == "s1" for r in resultados))
        # las cuatro preguntas llegaron al MISMO proceso, iguales salvo la hora
        preguntas = self.preguntas_recibidas()
        self.assertEqual(len(preguntas), 4)
        self.assertEqual(len({p.replace(p[p.index("Hora actual"):p.index("(UTC)")], "")
                              for p in preguntas}), 1)
        # runs independientes: cada pregunta lleva el inicio de la guardia, sin huecos sin rellenar
        for p in preguntas:
            self.assertIn("Inicio de tu guardia: 2026-12-02 14:55:00 (UTC)", p)
            self.assertNotIn("{", p)
        r = resultados[1]
        self.assertEqual(r["respuesta"], RESPUESTA)
        self.assertEqual((r["n_comandos"], r["n_denegados"]), (2, 1))
        self.assertTrue(r["comandos"][1]["denegado"])
        self.assertEqual(r["tokens"]["entrada"], 11)          # Opus + Haiku de ESA pregunta
        self.assertEqual(r["tokens"]["cache_creacion"], 100)
        self.assertEqual(r["coste_equiv_usd"], 0.5)            # el de la pregunta, no el acumulado
        self.assertEqual(resultados[3]["coste_equiv_usd_acumulado"], 2.0)
        self.assertEqual(r["cuota"]["uso_7d"], 0.2)
        # cada instante tiene SU tramo de la conversación
        for i in ("base", "t030", "t120", "t300"):
            eventos = [json.loads(x) for x in (self.run / i / "transcripcion.jsonl").read_text()
                       .splitlines()]
            self.assertEqual(eventos[0]["subtype"], "init")
            self.assertEqual(eventos[-1]["type"], "result")
            self.assertEqual(sum(e["type"] == "result" for e in eventos), 1)
        cierre = self.cc.cerrar()
        self.cc = None
        self.assertEqual((cierre["preguntas"], cierre["codigo_salida"]), (4, 0))
        self.assertEqual(cierre["ficheros_dejados_en_cwd"], [])
        reg = json.loads(self.registro.read_text())
        self.assertFalse(Path(reg["cwd"]).exists())

    def test_opciones_y_entorno(self):
        self.abrir()
        for _ in range(50):                      # el proceso escribe el registro al arrancar
            if self.registro.exists() and self.registro.stat().st_size:
                break
            time.sleep(0.1)
        argv, env = (json.loads(self.registro.read_text())[k] for k in ("argv", "env"))
        for flag in ("--restricted", "--strict-mcp-config", "--disable-slash-commands",
                     "--no-session-persistence", "--verbose"):
            self.assertIn(flag, argv)
        for flag, valor in (("--model", "claude-opus-5-5"), ("--effort", "high"),
                            ("--tools", "Bash"), ("--permission-mode", "dontAsk"),
                            ("--input-format", "stream-json"), ("--output-format", "stream-json")):
            self.assertEqual(argv[argv.index(flag) + 1], valor)
        ajustes = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(ajustes["permissions"]["allow"], patrones_permitidos())
        self.assertEqual(json.loads(argv[argv.index("--json-schema") + 1]), self.cc.esquema)
        contexto = argv[argv.index("--append-system-prompt") + 1]
        self.assertIn("Es una guardia continua", contexto)
        self.assertIn("lo que ya viste en esta guardia", contexto)
        # runs independientes (04-12-2026): no puede mirar antes del inicio de la guardia
        self.assertIn("Tu guardia empieza a una hora concreta", contexto)
        self.assertIn("--since-time=<inicio de la guardia>", contexto)
        self.assertNotIn("30 comandos", contexto)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(env["KUBECONFIG"], str(self.kube))
        self.assertEqual((env["DISABLE_AUTOUPDATER"], env["ENABLE_CLAUDEAI_MCP_SERVERS"]),
                         ("1", "false"))
        self.assertTrue(json.loads(self.registro.read_text())["cwd"].startswith(
            str((self.tmp / "cwd").resolve())))

    def test_timeout_interrumpe_y_la_sesion_sigue(self):
        self.abrir()
        r1 = self.preguntar("t030", hora="lento", limite_s=0.5)
        self.assertEqual(r1["estado"], "TIMEOUT")
        self.assertTrue(r1["sesion"]["interrumpida"])
        self.assertTrue(r1["sesion"]["sigue_abierta"])
        self.assertIsNone(r1["respuesta"])
        self.assertEqual(r1["tokens"]["salida"], 40)          # lo que gastó antes del corte
        r2 = self.preguntar("t120")
        self.assertEqual(r2["estado"], "COMPLETADA")
        self.assertEqual(r2["sesion"]["pregunta_n"], 2)

    def test_respuesta_entregada_antes_del_corte_cuenta(self):
        self.abrir()
        r = self.preguntar("t030", hora="cuelga", limite_s=0.5)
        self.assertEqual(r["estado"], "COMPLETADA")
        self.assertEqual(r["respuesta"], RESPUESTA)
        self.assertTrue(r["sesion"]["sigue_abierta"])

    def test_si_no_atiende_la_interrupcion_se_pierde_la_sesion(self):
        self.abrir()
        r1 = self.preguntar("t030", hora="sordo", limite_s=0.5)
        self.assertEqual(r1["estado"], "TIMEOUT")
        self.assertFalse(r1["sesion"]["sigue_abierta"])
        self.assertLess(r1["duracion_s"], 8)
        r2 = self.preguntar("t120")
        self.assertEqual(r2["estado"], "ERROR")
        self.assertIn("no está abierta", r2["error"])

    def test_el_proceso_muere(self):
        self.abrir()
        r = self.preguntar("base", hora="muere")
        self.assertEqual(r["estado"], "ERROR")
        self.assertEqual(r["lineas_no_json"], 1)
        self.assertIn("esto no es json", (self.run / "base" / "transcripcion.jsonl").read_text())
        self.assertEqual(self.preguntar("t030")["estado"], "ERROR")

    def test_aislamiento_roto_cierra_la_sesion(self):
        self.abrir("mcp")
        r = self.preguntar("base")
        self.assertEqual(r["estado"], "ERROR")
        self.assertIn("AISLAMIENTO", r["error"])
        self.assertFalse(r["sesion"]["sigue_abierta"])

    def test_cancelado_por_el_motor(self):
        self.abrir()
        ev = threading.Event()
        threading.Timer(0.5, ev.set).start()
        r = self.preguntar("t030", hora="lento", limite_s=10, cancelar=ev)
        self.assertEqual(r["estado"], "ERROR")
        self.assertIn("cancelado", r["error"])

    def test_preparar_deja_constancia(self):
        self.abrir()
        h = json.loads((self.run / "herramienta.json").read_text())
        self.assertEqual(h["version"], "9.9.9 (Claude Code)")
        self.assertEqual((h["modelo"], h["esfuerzo"], h["limite_comandos"]),
                         ("claude-opus-5-5", "high", None))
        self.assertIn("<contexto_sistema.md>", h["argv"])
        self.assertEqual(h["entorno"]["PATH"], "<heredada>")
        self.assertEqual((self.run / "contexto_sistema.md").read_text(),
                         claude_code.CONTEXTO.read_text())

    def test_cerrar_sin_sesion(self):
        self.abrir()
        self.cc.cerrar()
        self.assertEqual(self.cc.cerrar(), {"sesion": None})
        self.cc = None


class Configuracion(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p3cc_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_faltan_piezas_del_paso_5(self):
        kube = self.tmp / "k.yaml"
        kube.write_text("x")
        with self.assertRaisesRegex(PiezaPendiente, "binario.*paso 5"):
            ClaudeCode(binario=self.tmp / "no_existe", kubeconfig=kube, dir_trabajo=self.tmp / "c")
        binario = self.tmp / "b"
        binario.write_text("#!/bin/sh\necho 1.0\n")
        binario.chmod(0o755)
        with self.assertRaisesRegex(PiezaPendiente, "kubeconfig.*paso 5"):
            ClaudeCode(binario=binario, kubeconfig=self.tmp / "no", dir_trabajo=self.tmp / "c")
        with self.assertRaises(ValueError):
            ClaudeCode(binario=binario, kubeconfig=kube, dir_trabajo=RAIZ / "campaigns" / "x")

    def test_patrones_solo_lectura(self):
        p = patrones_permitidos()
        self.assertEqual(len(p), 36)
        self.assertIn("Bash(kubectl --context fog get *)", p)
        self.assertIn(f"Bash(curl -s '{claude_code.testbed.URL_PROMETHEUS}/api/v1/*)", p)
        verbos = {x.split()[2] if "--context=" in x else x.split()[3] for x in p
                  if x.startswith("Bash(kubectl")}
        self.assertEqual(verbos, {"get", "describe", "logs", "top"})


if __name__ == "__main__":
    unittest.main()
