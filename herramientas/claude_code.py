"""Adaptador de Claude Code (paso 2): la herramienta evaluada nº 2 de CLAUDE.md §6.2.

UNA SESIÓN POR RUN (decidido el 02-12-2026)
  Al empezar el run se abre UN proceso `claude -p` en modo conversación (--input-format
  stream-json) que sigue abierto durante todo el run (~7 min). En cada instante (base, +30 s,
  +2 min, +5 min) se le escribe la pregunta neutra dentro de esa misma conversación, así que
  recuerda lo que vio antes. Al terminar el run se cierra; el run siguiente abre otra sesión.
  La pregunta es la misma en los cuatro instantes; solo cambia la hora.
  RUNS INDEPENDIENTES (04-12-2026): cada pregunta lleva también el inicio de la guardia (lo fija
  el motor) y el prompt prohíbe mirar nada anterior; se audita con los comandos registrados.
  MEDIDO el 02-12-2026 con Haiku y sin testbed: el proceso conserva la memoria entre preguntas,
  y una respuesta se puede interrumpir sin cerrar el proceso.

LÍMITES (02-12-2026; tiempo cambiado el 04-12-2026)
  · 300 s por pregunta como red de seguridad (lo fija el motor), desde que se le envía. No es
    un límite de trabajo: solo corta a una herramienta colgada. Al llegar, se interrumpe esa
    respuesta (como pulsar Esc) y la sesión sigue para el instante siguiente. Si la interrupción no termina la
    respuesta en GRACIA_INTERRUPCION_S, se cierra el proceso y la sesión se pierde para el resto
    del run (las preguntas siguientes quedan en ERROR).
  · Sin límite de comandos: se cuentan, pero no se corta.
  Si ya había entregado la respuesta cuando llega el corte, cuenta como COMPLETADA.

AISLAMIENTO (decidido el 02-12-2026: opción B, lista de comandos + prompt; no hay validador)
  · Solo la herramienta Bash, y solo los comandos de `patrones_permitidos()` (los del prompt).
    Cualquier otro se rechaza sin preguntar (--permission-mode dontAsk).
  · --restricted, --strict-mcp-config, ENABLE_CLAUDEAI_MCP_SERVERS=false y
    --disable-slash-commands. MEDIDO el 02-12-2026: con ellas arranca con [Bash,
    StructuredOutput], 0 servidores MCP y 0 skills; sin ellas cargaba tus conectores de
    claude.ai (Gmail, Docs, Meetings, Data) y tus skills.
  · Carpeta vacía FUERA del repositorio y entorno mínimo (sin claves de API: siempre usa la
    suscripción, nunca factura por uso).
  · Cada pregunta empieza con un evento de arranque: si trae más herramientas que Bash y
    StructuredOutput o algún servidor MCP, se cierra la sesión y la pregunta queda en ERROR.

LO QUE NECESITA DEL PASO 5 (si falta, el motor no arranca y lo dice)
  · Copia fija del binario de Claude Code en BINARIO_FIJO (la de la extensión se actualiza sola).
  · Kubeconfig de las herramientas en KUBECONFIG_HERRAMIENTAS, con contextos edge, fog y cloud.
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
import testbed  # noqa: E402
from motor import almacen  # noqa: E402
from motor.piezas import PiezaPendiente  # noqa: E402

DIR_PROMPTS = RAIZ / "herramientas" / "prompts"
CONTEXTO = DIR_PROMPTS / "contexto_sistema.md"
PREGUNTA = DIR_PROMPTS / "pregunta_neutra.md"
ESQUEMA = RAIZ / "contracts" / "free-response.schema.json"

BINARIO_FIJO = Path.home() / ".local" / "share" / "p3" / "claude-code" / "claude"
KUBECONFIG_HERRAMIENTAS = Path.home() / ".config" / "p3" / "kubeconfig-herramientas.yaml"
DIR_TRABAJO = Path.home() / ".cache" / "p3" / "claude_code_cwd"

MODELO = "claude-opus-5-5"          # decidido: Opus 5.5
ESFUERZO = "high"                   # decidido el 02-12-2026
GRACIA_INTERRUPCION_S = 15          # tras pedir la interrupción, cuánto se espera a que pare
ESPERA_CIERRE_S = 20                # al cerrar la sesión, cuánto se espera a que salga sola
HERRAMIENTAS_ESPERADAS = {"Bash", "StructuredOutput"}

PROMETHEUS_API = f"{testbed.URL_PROMETHEUS}/api/v1/"
CONTEXTOS = ("edge", "fog", "cloud")
VERBOS_KUBECTL = ("get", "describe", "logs", "top")


def patrones_permitidos() -> list[str]:
    """Los comandos del prompt aprobado, en las formas en que es razonable escribirlos."""
    p = []
    for c in CONTEXTOS:
        for v in VERBOS_KUBECTL:
            p.append(f"Bash(kubectl --context {c} {v} *)")
            p.append(f"Bash(kubectl --context={c} {v} *)")
    for opciones in ("-s", "-sG", "-s -G", "-G -s"):
        for comilla in ("", "'", '"'):
            p.append(f"Bash(curl {opciones} {comilla}{PROMETHEUS_API}*)")
    return p


def _texto(contenido) -> str:
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        return " ".join(c.get("text", "") for c in contenido if isinstance(c, dict))
    return ""


def _sumar_uso(por_modelo) -> dict | None:
    """Suma los tokens de una pregunta entre todos los modelos (Opus y el Haiku interno)."""
    if not isinstance(por_modelo, dict) or not por_modelo:
        return None
    campos = {"entrada": "inputTokens", "salida": "outputTokens",
              "cache_creacion": "cacheCreationInputTokens", "cache_lectura": "cacheReadInputTokens"}
    return {k: sum((m or {}).get(v) or 0 for m in por_modelo.values()) for k, v in campos.items()}


class _Turno:
    """Lo que pasa durante UNA pregunta, leído de los eventos stream-json según llegan."""

    def __init__(self, t0: float):
        self.t0 = t0
        self.inicio = None
        self.resultado = None
        self.salida_estructurada = None
        self.cuota = None
        self.comandos = []
        self._por_id = {}
        self.lineas_no_json = 0

    def procesar(self, e: dict) -> str | None:
        """Devuelve un motivo de corte si el aislamiento no es el esperado."""
        t = e.get("type")
        if t == "system" and e.get("subtype") == "init":
            self.inicio = e
            herramientas = set(e.get("tools") or [])
            mcp = e.get("mcp_servers") or []
            if herramientas != HERRAMIENTAS_ESPERADAS or mcp:
                return (f"AISLAMIENTO: herramientas {sorted(herramientas)}, "
                        f"servidores MCP {[m.get('name') for m in mcp if isinstance(m, dict)]}")
        elif t == "assistant":
            for c in (e.get("message") or {}).get("content") or []:
                if c.get("type") != "tool_use":
                    continue
                if c.get("name") == "StructuredOutput":
                    self.salida_estructurada = c.get("input")
                elif c.get("name") == "Bash":
                    cmd = {"n": len(self.comandos) + 1,
                           "t_s": round(time.monotonic() - self.t0, 2),
                           "comando": (c.get("input") or {}).get("command"),
                           "error": None, "denegado": None}
                    self.comandos.append(cmd)
                    self._por_id[c.get("id")] = cmd
        elif t == "user":
            for c in (e.get("message") or {}).get("content") or []:
                if c.get("type") == "tool_result" and c.get("tool_use_id") in self._por_id:
                    cmd = self._por_id[c["tool_use_id"]]
                    cmd["error"] = bool(c.get("is_error"))
                    texto = _texto(c.get("content")).lower()
                    cmd["denegado"] = bool(c.get("is_error")) and any(
                        s in texto for s in ("permission", "denied", "not allowed"))
        elif t == "rate_limit_event":
            info = e.get("rate_limit_info") or {}
            ventanas = info.get("unifiedWindows") or {}
            self.cuota = {"uso_5h": (ventanas.get("five_hour") or {}).get("utilization"),
                          "uso_7d": (ventanas.get("seven_day") or {}).get("utilization"),
                          "estado": info.get("status"), "overage": info.get("overageStatus")}
        elif t == "result":
            self.resultado = e
            if e.get("structured_output") is not None:
                self.salida_estructurada = e["structured_output"]
        return None


class _Sesion:
    """El proceso `claude -p` de un run: se escribe por stdin y se lee por stdout."""

    def __init__(self, argv: list[str], cwd: Path, env: dict):
        self.cwd = cwd
        self.proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     start_new_session=True)
        self.cola: queue.Queue = queue.Queue()
        self.err = bytearray()
        self.viva = True
        self.motivo_perdida = None
        self.preguntas = 0
        self.coste_acumulado = 0.0
        self.id = None
        self._hilos = [threading.Thread(target=self._leer_stdout, daemon=True),
                       threading.Thread(target=self._leer_stderr, daemon=True)]
        for h in self._hilos:
            h.start()

    def _leer_stdout(self):
        for linea in self.proc.stdout:
            self.cola.put(linea)
        self.cola.put(None)

    def _leer_stderr(self):
        for linea in self.proc.stderr:
            self.err.extend(linea)

    def enviar(self, obj: dict) -> bool:
        try:
            self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def perder(self, motivo: str) -> None:
        """La sesión deja de servir: se cierra el proceso a la fuerza."""
        if self.viva:
            self.viva = False
            self.motivo_perdida = motivo
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if self.proc.poll() is not None:
                break
            try:
                os.killpg(self.proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                continue

    def cerrar(self) -> dict:
        if self.proc.poll() is None:
            try:
                self.proc.stdin.close()          # fin de la conversación: sale solo
            except OSError:
                pass
            try:
                self.proc.wait(timeout=ESPERA_CIERRE_S)
            except subprocess.TimeoutExpired:
                self.perder(f"no salió solo en {ESPERA_CIERRE_S} s al cerrar")
        self.viva = False
        for h in self._hilos:
            h.join(timeout=5)
        for tubo in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                tubo.close()
            except OSError:
                pass
        return {"sesion_id": self.id, "preguntas": self.preguntas,
                "codigo_salida": self.proc.returncode, "perdida": self.motivo_perdida,
                "coste_equiv_usd_acumulado": self.coste_acumulado}


class ClaudeCode:
    nombre = "claude_code"

    def __init__(self, binario=None, kubeconfig=None, dir_trabajo=None, modelo: str = MODELO,
                 esfuerzo: str = ESFUERZO, gracia_s: float = GRACIA_INTERRUPCION_S):
        self.binario = Path(binario or BINARIO_FIJO)
        if not (self.binario.is_file() and os.access(self.binario, os.X_OK)):
            raise PiezaPendiente(f"falta la copia fija del binario de Claude Code en "
                                 f"{self.binario} (paso 5)")
        self.kubeconfig = Path(kubeconfig or KUBECONFIG_HERRAMIENTAS)
        if not self.kubeconfig.is_file():
            raise PiezaPendiente(f"falta el kubeconfig de las herramientas en {self.kubeconfig} "
                                 f"(paso 5)")
        self.dir_trabajo = Path(dir_trabajo or DIR_TRABAJO).resolve()
        if self.dir_trabajo.is_relative_to(RAIZ.parent):
            raise ValueError(f"la carpeta de trabajo {self.dir_trabajo} está dentro del repo")
        self.dir_trabajo.mkdir(parents=True, exist_ok=True)
        self.modelo, self.esfuerzo, self.gracia_s = modelo, esfuerzo, gracia_s
        self.contexto = CONTEXTO.read_text(encoding="utf-8")
        self.plantilla = PREGUNTA.read_text(encoding="utf-8")
        self.esquema = json.loads(ESQUEMA.read_text(encoding="utf-8"))
        self.version = self._version()
        self._sesion: _Sesion | None = None
        self._dir_herramienta: Path | None = None

    # ---- piezas de la sesión
    def _version(self) -> str:
        r = subprocess.run([str(self.binario), "--version"], capture_output=True, text=True,
                           timeout=30, env=self._entorno())
        return (r.stdout or r.stderr).strip()

    def _entorno(self) -> dict:
        """Entorno MÍNIMO: sin claves de API ni variables de esta sesión."""
        env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL")
               if k in os.environ}
        env.update({"KUBECONFIG": str(self.kubeconfig), "SHELL": "/bin/bash", "TZ": "UTC",
                    "DISABLE_AUTOUPDATER": "1", "ENABLE_CLAUDEAI_MCP_SERVERS": "false"})
        return env

    def _argv(self) -> list[str]:
        return [str(self.binario), "-p",
                "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--model", self.modelo, "--effort", self.esfuerzo,
                "--restricted", "--strict-mcp-config", "--disable-slash-commands",
                "--tools", "Bash",
                "--settings", json.dumps({"permissions": {"allow": patrones_permitidos()}}),
                "--permission-mode", "dontAsk",
                "--no-session-persistence",
                "--json-schema", json.dumps(self.esquema, ensure_ascii=False,
                                            separators=(",", ":")),
                "--append-system-prompt", self.contexto]

    # ---- contrato del motor
    def preparar(self, dir_herramienta: Path) -> None:
        """Una vez por run: deja constancia de la configuración y ABRE la sesión del run."""
        if self._sesion is not None:
            self.cerrar()
        dir_herramienta.mkdir(parents=True, exist_ok=True)
        argv = self._argv()
        argv[argv.index("--json-schema") + 1] = "<contracts/free-response.schema.json>"
        argv[argv.index("--append-system-prompt") + 1] = "<contexto_sistema.md>"
        almacen.escribir_json(dir_herramienta / "herramienta.json", {
            "herramienta": self.nombre, "version": self.version,
            "binario": str(self.binario), "binario_sha256": almacen.sha256(self.binario),
            "modelo": self.modelo, "esfuerzo": self.esfuerzo,
            "sesion": "una por run; una pregunta por instante dentro de la misma conversación",
            "limite_por_pregunta": "el que fija el motor (300 s, red de seguridad); "
                                   "al llegar, se interrumpe",
            "gracia_interrupcion_s": self.gracia_s, "limite_comandos": None,
            "modo_prompt": "contexto con --append-system-prompt; pregunta por stdin (stream-json)",
            "argv": argv, "permisos_permitidos": patrones_permitidos(),
            "herramientas_esperadas": sorted(HERRAMIENTAS_ESPERADAS),
            "entorno": {k: (v if k in ("KUBECONFIG", "SHELL", "TZ", "DISABLE_AUTOUPDATER",
                                      "ENABLE_CLAUDEAI_MCP_SERVERS") else "<heredada>")
                        for k, v in self._entorno().items()},
            "dir_trabajo": str(self.dir_trabajo),
            "contexto_sha256": almacen.sha256(CONTEXTO),
            "pregunta_plantilla": self.plantilla,
            "esquema_sha256": almacen.sha256(ESQUEMA),
        })
        shutil.copyfile(CONTEXTO, dir_herramienta / "contexto_sistema.md")
        cwd = Path(tempfile.mkdtemp(prefix="sesion-", dir=self.dir_trabajo))
        self._dir_herramienta = dir_herramienta
        self._sesion = _Sesion(self._argv(), cwd, self._entorno())

    def invocar(self, *, instante: str, hora_utc: str, inicio_guardia_utc: str, dir_instante: Path,
                limite_s: float, cancelar: threading.Event) -> dict:
        """Una pregunta dentro de la sesión abierta del run."""
        pregunta = (self.plantilla.replace("{hora_utc}", hora_utc)
                    .replace("{inicio_guardia_utc}", inicio_guardia_utc))
        if re.search(r"\{[a-z_]+\}", pregunta):
            raise ValueError(f"la pregunta tiene huecos sin rellenar: {pregunta!r}")
        t_inicio = almacen.ahora()
        t0 = time.monotonic()
        turno = _Turno(t0)
        s = self._sesion
        corte = None
        interrumpida_en = None

        with open(dir_instante / "transcripcion.jsonl", "ab") as transcripcion:   # en bruto
            def guardar(linea: bytes) -> dict | None:
                transcripcion.write(linea)
                transcripcion.flush()
                try:
                    e = json.loads(linea)
                except ValueError:
                    turno.lineas_no_json += 1
                    return None
                return e if isinstance(e, dict) else None

            if s is None or not s.viva:
                corte = "SIN_SESION"
            else:
                s.preguntas += 1
                if not s.enviar({"type": "user",
                                 "message": {"role": "user", "content": pregunta}}):
                    s.perder("no se pudo escribir la pregunta en el proceso")
                    corte = "PERDIDA"
            while corte is None:
                ahora = time.monotonic()
                if cancelar.is_set():
                    s.perder("cancelado por el motor")
                    corte = "CANCELADO"
                    break
                if interrumpida_en is None and ahora - t0 >= limite_s:
                    interrumpida_en = ahora
                    s.enviar({"type": "control_request", "request_id": str(uuid.uuid4()),
                              "request": {"subtype": "interrupt"}})
                if interrumpida_en is not None and ahora - interrumpida_en >= self.gracia_s:
                    s.perder(f"la interrupción no paró la respuesta en {self.gracia_s:g} s")
                    corte = "PERDIDA"
                    break
                try:
                    linea = s.cola.get(timeout=0.5)
                except queue.Empty:
                    continue
                if linea is None:
                    s.viva = False
                    s.motivo_perdida = s.motivo_perdida or (
                        f"el proceso terminó (código {s.proc.poll()})")
                    corte = "PERDIDA"
                    break
                e = guardar(linea)
                if e is None:
                    continue
                motivo = turno.procesar(e)
                if motivo:
                    s.perder(motivo)
                    corte = motivo
                    break
                if e.get("type") == "result":
                    break
            # Lo que quede en la cola va a esta transcripción: todo, si el proceso ha muerto.
            if s is not None:
                limite_vaciado = time.monotonic() + (5 if not s.viva else 0)
                while True:
                    try:
                        linea = s.cola.get(timeout=max(0.0, limite_vaciado - time.monotonic()))
                    except queue.Empty:
                        break
                    if linea is None:
                        s.viva = False
                        break
                    e = guardar(linea)
                    if e is not None:
                        turno.procesar(e)

        duracion = round(time.monotonic() - t0, 2)
        r = turno.resultado or {}
        respuesta = turno.salida_estructurada
        if respuesta is None and isinstance(r.get("result"), str):
            try:
                respuesta = json.loads(r["result"])
            except ValueError:
                pass

        interrumpida = interrumpida_en is not None
        error = None
        if corte == "SIN_SESION":
            estado = "ERROR"
            error = "la sesión del run no está abierta" + (
                f": {s.motivo_perdida}" if s is not None and s.motivo_perdida else "")
        elif corte == "CANCELADO":
            estado, error = "ERROR", "cancelado por el motor"
        elif corte and corte.startswith("AISLAMIENTO"):
            estado, error = "ERROR", corte
        elif interrumpida:
            # si la respuesta ya estaba entregada antes del corte, el trabajo había terminado
            estado = "COMPLETADA" if turno.salida_estructurada is not None else "TIMEOUT"
            if corte == "PERDIDA":
                error = s.motivo_perdida
        elif corte == "PERDIDA":
            estado, error = "ERROR", s.motivo_perdida
        elif r.get("is_error"):
            estado = "ERROR"
            error = f"{r.get('subtype')}: {r.get('api_error_status') or r.get('result')}"
        else:
            estado = "COMPLETADA"

        coste_delta = None
        if s is not None and isinstance(r.get("total_cost_usd"), (int, float)):
            coste_delta = round(r["total_cost_usd"] - s.coste_acumulado, 6)
            s.coste_acumulado = r["total_cost_usd"]
        if s is not None and r.get("session_id"):
            s.id = r["session_id"]

        uso = r.get("usage") or {}
        tokens = _sumar_uso(r.get("model_usage_since_last_result")) or {}
        tokens["pensamiento"] = (uso.get("output_tokens_details") or {}).get("thinking_tokens")
        ini = turno.inicio or {}
        denegaciones = r.get("permission_denials")
        return {
            "estado": estado, "respuesta": respuesta, "error": error,
            "t_inicio": almacen.iso(t_inicio), "t_fin": almacen.iso(almacen.ahora()),
            "duracion_s": duracion, "pregunta": pregunta,
            "sesion": {"id": s.id if s else None, "pregunta_n": s.preguntas if s else None,
                       "interrumpida": interrumpida, "sigue_abierta": bool(s and s.viva)},
            "n_comandos": len(turno.comandos),
            "n_denegados": (len(denegaciones) if isinstance(denegaciones, list)
                            else sum(1 for c in turno.comandos if c["denegado"])),
            "comandos": turno.comandos,
            "denegaciones": denegaciones,
            "tokens": tokens,
            "uso_por_modelo": r.get("model_usage_since_last_result"),
            "coste_equiv_usd": coste_delta,
            "coste_equiv_usd_acumulado": r.get("total_cost_usd"),
            "cuota": turno.cuota,
            "num_turnos": r.get("num_turns"), "subtipo_resultado": r.get("subtype"),
            "motivo_fin": r.get("stop_reason") or r.get("terminal_reason"),
            "version_herramienta": ini.get("claude_code_version") or self.version,
            "modelo": ini.get("model") or self.modelo,
            "esfuerzo": self.esfuerzo,
            "aislamiento": {"herramientas": ini.get("tools"), "mcp": ini.get("mcp_servers"),
                            "skills": ini.get("skills"), "apiKeySource": ini.get("apiKeySource"),
                            "permissionMode": ini.get("permissionMode"), "cwd": ini.get("cwd")},
            "lineas_no_json": turno.lineas_no_json,
        }

    def cerrar(self) -> dict:
        """Al final del run: cierra la sesión y deja constancia de cómo terminó."""
        s, self._sesion = self._sesion, None
        if s is None:
            return {"sesion": None}
        info = s.cerrar()
        if s.err and self._dir_herramienta is not None:
            (self._dir_herramienta / "stderr.log").write_bytes(bytes(s.err))
        info["ficheros_dejados_en_cwd"] = sorted(str(p.relative_to(s.cwd))
                                                 for p in s.cwd.rglob("*"))
        shutil.rmtree(s.cwd, ignore_errors=True)
        return info
