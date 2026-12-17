"""Adaptador de Codex: la herramienta evaluada nº 3 de CLAUDE.md §6.2 (15-12-2026).

Mismas condiciones que Claude Code (claude_code.py): el mismo contexto, la misma pregunta neutra, el
mismo esquema de respuesta, el mismo kubeconfig, la misma lista de comandos y las
mismas reglas de tiempo. Lo que cambia es cómo se habla con el programa.

UNA SESIÓN POR RUN
  Al empezar el run se abre UN proceso `codex app-server` (JSON-RPC por stdin/stdout, un mensaje por
  línea) y, dentro, UNA conversación (`thread/start`, efímera). Cada pregunta es un turno
  (`turn/start`) de esa conversación, con el esquema de la respuesta en `outputSchema`. Al terminar
  el run se cierra el proceso.

LÍMITES (los mismos que Claude Code)
  300 s por pregunta (los fija el motor): al llegar se pide `turn/interrupt` y la sesión sigue. Si
  el turno no termina en GRACIA_INTERRUPCION_S, se cierra el proceso y la sesión se pierde para el
  resto del run. Sin límite de comandos.

AISLAMIENTO, EN CAPAS
  1. El kubeconfig de Claude Code. OJO: es de administrador; contra una escritura protege el punto 2.
  2. Filtro de comandos (codex_filtro.py) como hook PreToolUse: rechaza todo lo que no esté en la
     lista del prompt. Codex solo ejecuta un hook «de confianza» y, si no lo es, deja pasar los
     comandos sin avisar (MEDIDO el 15-12-2026: --dangerously-bypass-hook-trust no vale para
     app-server). Por eso cada sesión guarda la confianza en config.toml y no se abre si Codex no
     da el filtro por fiable. Además, un hook que falla deja pasar el comando: este adaptador
     exige que cada comando ejecutado conste en el registro del filtro; si no, cierra la sesión y
     la pregunta queda en ERROR.
  3. Sandbox de Codex (bubblewrap): los comandos solo leen lo mínimo del sistema, kubectl y el
     kubeconfig; ni el repositorio ni la carpeta personal. La red, solo a las 4 máquinas.
  4. Sin web, conectores, plugins, skills, memoria, subagentes, imágenes ni AGENTS.md. Si aparece
     un elemento de otro tipo (una búsqueda, un MCP, un cambio de fichero), se cierra la sesión.
     GPT-6.2 Sol lanza los comandos desde un JavaScript aislado (sin red ni ficheros), la única
     herramienta que ve; cada comando pasa igual por el filtro. Puede encadenarlos en un bucle de
     JavaScript, cosa que Claude Code no puede hacer con su Bash.
  5. CODEX_HOME propio (sin relación con ~/.codex, el de la extensión de VS Code) y entorno mínimo
     sin claves de API: siempre usa la suscripción.

LO QUE NECESITA (si falta, el motor no arranca y lo dice)
  · Copia fija de Codex en BINARIO_FIJO.
  · bubblewrap del sistema en /usr/bin/bwrap (el que trae Codex lo bloquea AppArmor en Ubuntu).
  · Sesión iniciada por el autor:
      CODEX_HOME=~/.config/p3/codex-home <binario> login --device-auth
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
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
import testbed  # noqa: E402
from herramientas import codex_filtro  # noqa: E402
from motor import almacen  # noqa: E402
from motor.piezas import PiezaPendiente  # noqa: E402

DIR_PROMPTS = RAIZ / "herramientas" / "prompts"
CONTEXTO = DIR_PROMPTS / "contexto_sistema.md"
PREGUNTA = DIR_PROMPTS / "pregunta_neutra.md"
ESQUEMA = RAIZ / "contracts" / "free-response.schema.json"
FILTRO = RAIZ / "herramientas" / "codex_filtro.py"

VERSION = "0.177.4"
BINARIO_FIJO = Path.home() / ".local" / "share" / "p3" / "codex" / VERSION / "bin" / "codex"
BWRAP = Path("/usr/bin/bwrap")
KUBECONFIG_HERRAMIENTAS = Path.home() / ".config" / "p3" / "kubeconfig-herramientas.yaml"
CODEX_HOME = Path.home() / ".config" / "p3" / "codex-home"
DIR_TRABAJO = Path.home() / ".cache" / "p3" / "codex_cwd"

MODELO = "gpt-6.2-sol"              # decidido el 15-12-2026 (antes, gpt-6.3-astra)
ESFUERZO = "high"                   # decidido el 15-12-2026 (el mismo que Claude Code)
GRACIA_INTERRUPCION_S = 15
ESPERA_CIERRE_S = 20
ESPERA_ARRANQUE_S = 60              # abrir el proceso y la conversación, con management cargado

# Las máquinas a las que llega la red de los comandos: Prometheus y las API de cloud, fog y edge.
RED_PERMITIDA = (testbed.IP_MANAGEMENT, *testbed.IPS_NODOS)
# kubectl es el de k3s: un enlace que ejecuta el binario extraído en /var/lib/rancher/k3s/data.
LECTURA_PERMITIDA = ("/usr/local/bin", "/var/lib/rancher/k3s/data")
# `:minimal` incluye /etc, donde el kubeconfig de administrador de k3s es legible para todos. Solo el
# archivo: sin la carpeta, kubectl (que es k3s) escribe avisos en la salida de cada comando.
LECTURA_PROHIBIDA = ("/etc/rancher/k3s/k3s.yaml",)

FUNCIONES_APAGADAS = (
    "apps", "plugins", "remote_plugin", "plugin_sharing", "memories", "goals",
    "image_generation", "view_image", "browser_use", "browser_use_external", "computer_use",
    "in_app_browser", "sleep_tool", "tool_suggest", "skill_mcp_dependency_install",
    "workspace_dependencies", "shell_snapshot",
)

# Elementos de un turno que son trabajo normal. Cualquier otro tipo rompe el aislamiento.
ELEMENTOS_ESPERADOS = {"userMessage", "agentMessage", "reasoning", "plan", "commandExecution",
                       "hookPrompt", "contextCompaction"}

# Precio de API equivalente, USD por millón de tokens (learn.chatgpt.com/docs/pricing, 15-12-2026).
# No es un cobro: se usa la suscripción. La salida incluye el razonamiento.
PRECIOS_USD_M = {"gpt-6.2-sol": {"entrada": 2.0, "cache_lectura": 0.10, "salida": 10.0},
                 "gpt-6.3-astra": {"entrada": 8.0, "cache_lectura": 0.40, "salida": 40.0}}


def _toml(v) -> str:
    """Un valor en TOML (las cadenas y listas de JSON valen tal cual)."""
    return json.dumps(v, ensure_ascii=False)


def configuracion(kubeconfig: Path, cwd: Path, registro_filtro: Path, modelo: str,
                  esfuerzo: str, binario: Path = BINARIO_FIJO) -> str:
    """El config.toml de la sesión."""
    entorno = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(cwd), "TZ": "UTC",
               "LANG": "C.UTF-8", "KUBECONFIG": str(kubeconfig),
               "KUBECACHEDIR": str(cwd / ".kube-cache")}
    orden_filtro = f"/usr/bin/python3 -I {FILTRO} {registro_filtro}"
    lineas = [
        "# Escrito por herramientas/codex.py al abrir cada sesión. No editar.",
        'cli_auth_credentials_store = "file"',
        "check_for_update_on_startup = false",
        f"model = {_toml(modelo)}",
        f"model_reasoning_effort = {_toml(esfuerzo)}",
        'approval_policy = "never"',
        'web_search = "disabled"',
        "project_doc_max_bytes = 0",
        "allow_login_shell = false",
        'default_permissions = "lectura"',
        "", "[history]", 'persistence = "none"',
        "", "[analytics]", "enabled = false",
        "", "[feedback]", "enabled = false",
        "", "[agents]", "enabled = false",
        "", "[skills]", "include_instructions = false",
        "", "[skills.bundled]", "enabled = false",
        "", "[features]", "hooks = true", "network_proxy = true",
        *(f"{f} = false" for f in FUNCIONES_APAGADAS),
        "", "[shell_environment_policy]", 'inherit = "none"',
        "", "[shell_environment_policy.set]", *(f"{k} = {_toml(v)}" for k, v in entorno.items()),
        "", "[permissions.lectura.filesystem]", '":minimal" = "read"',
        *(f"{_toml(r)} = \"read\"" for r in LECTURA_PERMITIDA),
        *(f"{_toml(r)} = \"deny\"" for r in LECTURA_PROHIBIDA),
        f'{_toml(str(kubeconfig))} = "read"',
        f'{_toml(str(binario))} = "read"',          # el sandbox se vuelve a ejecutar a sí mismo
        "", '[permissions.lectura.filesystem.":workspace_roots"]', '"." = "write"',
        "", "[permissions.lectura.network]", "enabled = true",
        "", "[permissions.lectura.network.domains]", *(f'"{ip}" = "allow"' for ip in RED_PERMITIDA),
        "", "[[hooks.PreToolUse]]", 'matcher = ".*"',
        "", "[[hooks.PreToolUse.hooks]]", 'type = "command"', f"command = {_toml(orden_filtro)}",
        "timeout = 30", "",
    ]
    return "\n".join(lineas)


def _leer_jsonl(ruta: Path, desde: int = 0) -> list[dict]:
    try:
        lineas = ruta.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    filas = []
    for x in lineas[desde:]:
        try:
            filas.append(json.loads(x))
        except ValueError:
            continue
    return filas


class _Turno:
    """Lo que pasa durante UNA pregunta, leído de las notificaciones según llegan."""

    def __init__(self, t0: float):
        self.t0 = t0
        self.id = None
        self.fin = None                 # el `turn` de turn/completed
        self.mensajes: list[dict] = []
        self.comandos: list[dict] = []
        self._por_id: dict[str, dict] = {}
        self.uso_total = None
        self.avisos: list[str] = []
        self.errores: list[str] = []
        self.modelo_cambiado = None
        self.hooks_fallidos = 0
        self.lineas_no_json = 0

    def _comando(self, item: dict) -> dict:
        cmd = self._por_id.get(item.get("id"))
        if cmd is None:
            cmd = {"n": len(self.comandos) + 1, "t_s": round(time.monotonic() - self.t0, 2),
                   "comando": codex_filtro.desenvolver(item.get("command") or ""),
                   "error": None, "denegado": None}
            self.comandos.append(cmd)
            self._por_id[item.get("id")] = cmd
        return cmd

    def procesar(self, metodo: str, p: dict) -> str | None:
        """Devuelve un motivo de corte si el aislamiento no es el esperado."""
        if metodo in ("item/started", "item/completed"):
            item = p.get("item") or {}
            tipo = item.get("type")
            if tipo not in ELEMENTOS_ESPERADOS:
                return f"AISLAMIENTO: elemento inesperado {tipo!r}"
            if tipo == "commandExecution":
                cmd = self._comando(item)
                if metodo == "item/completed":
                    cmd["denegado"] = item.get("status") == "declined"
                    cmd["error"] = item.get("status") != "completed"
                    cmd["codigo_salida"] = item.get("exitCode")
                    if not cmd["denegado"] and not codex_filtro.evaluar(cmd["comando"]):
                        return f"AISLAMIENTO: se ejecutó un comando no permitido: {cmd['comando']!r}"
            elif tipo == "agentMessage" and metodo == "item/completed":
                self.mensajes.append({"fase": item.get("phase"), "texto": item.get("text") or ""})
        elif metodo == "turn/started":
            self.id = (p.get("turn") or {}).get("id") or self.id
        elif metodo == "turn/completed":
            self.fin = p.get("turn") or {}
        elif metodo == "thread/tokenUsage/updated":
            self.uso_total = (p.get("tokenUsage") or {}).get("total") or self.uso_total
        elif metodo == "model/rerouted":
            self.modelo_cambiado = {"de": p.get("fromModel"), "a": p.get("toModel"),
                                    "motivo": p.get("reason")}
        elif metodo == "hook/completed":
            if (p.get("run") or {}).get("status") == "failed":
                self.hooks_fallidos += 1
                return "AISLAMIENTO: el filtro de comandos falló"
        elif metodo == "error":
            self.errores.append((p.get("error") or {}).get("message") or "")
        elif metodo in ("warning", "configWarning", "guardianWarning"):
            self.avisos.append(p.get("message") or p.get("summary") or "")
        return None

    def respuesta(self) -> dict | None:
        """El último mensaje final que sea un JSON."""
        finales = [m for m in self.mensajes if m["fase"] == "final_answer"] or self.mensajes
        for m in reversed(finales):
            try:
                r = json.loads(m["texto"])
            except ValueError:
                continue
            if isinstance(r, dict):
                return r
        return None


class _Sesion:
    """El proceso `codex app-server` de un run."""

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
        self.id = None                       # threadId
        self.modelo = None
        self.esfuerzo = None
        self.plan = None
        self.cuota: dict[int, float] = {}    # minutos de la ventana -> fracción usada
        self.uso_previo: dict = {}
        self.coste_acumulado = 0.0
        self.arranque: list[bytes] = []
        self._n_id = 0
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

    def pedir(self, metodo: str, params: dict) -> int | None:
        """Envía una petición y devuelve su id (None si el proceso ya no escucha)."""
        self._n_id += 1
        return self._n_id if self.enviar({"method": metodo, "id": self._n_id,
                                          "params": params}) else None

    def atender(self, e: dict) -> bool:
        """Peticiones del servidor al cliente: ninguna se concede. True si lo era."""
        if "method" not in e or "id" not in e:
            return False
        if e["method"] in ("item/commandExecution/requestApproval",
                           "item/fileChange/requestApproval"):
            self.enviar({"id": e["id"], "result": {"decision": "decline"}})
        else:
            self.enviar({"id": e["id"], "error": {"code": -32601, "message": "not supported"}})
        return True

    def anotar_cuota(self, limites: dict | None) -> None:
        for v in ("primary", "secondary"):
            w = (limites or {}).get(v) or {}
            if w.get("windowDurationMins") and w.get("usedPercent") is not None:
                self.cuota[w["windowDurationMins"]] = round(w["usedPercent"] / 100, 4)

    def llamar(self, metodo: str, params: dict, limite: float) -> dict:
        """Petición con espera, solo para el arranque. RuntimeError si falla o no contesta."""
        ident = self.pedir(metodo, params)
        while ident is not None:
            try:
                linea = self.cola.get(timeout=max(0.0, limite - time.monotonic()))
            except queue.Empty:
                raise RuntimeError(f"{metodo} no contestó a tiempo") from None
            if linea is None:
                break
            self.arranque.append(linea)
            try:
                e = json.loads(linea)
            except ValueError:
                continue
            if not isinstance(e, dict) or self.atender(e) or e.get("id") != ident:
                continue
            if "error" in e:
                raise RuntimeError(f"{metodo}: {(e['error'] or {}).get('message')}")
            return e.get("result") or {}
        raise RuntimeError(f"el proceso terminó durante {metodo} (código {self.proc.poll()})")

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
                self.proc.stdin.close()          # fin de la entrada: sale solo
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
                "coste_equiv_usd_acumulado": round(self.coste_acumulado, 6)}


class Codex:
    nombre = "codex"

    def __init__(self, binario=None, kubeconfig=None, codex_home=None, dir_trabajo=None, bwrap=None,
                 modelo: str = MODELO, esfuerzo: str = ESFUERZO,
                 gracia_s: float = GRACIA_INTERRUPCION_S, arranque_s: float = ESPERA_ARRANQUE_S):
        self.binario = Path(binario or BINARIO_FIJO)
        if not (self.binario.is_file() and os.access(self.binario, os.X_OK)):
            raise PiezaPendiente(f"falta la copia fija de Codex en {self.binario}")
        self.bwrap = Path(bwrap or BWRAP)
        if not self.bwrap.is_file():
            raise PiezaPendiente(f"falta bubblewrap en {self.bwrap} "
                                 f"(sudo apt install bubblewrap)")
        self.kubeconfig = Path(kubeconfig or KUBECONFIG_HERRAMIENTAS)
        if not self.kubeconfig.is_file():
            raise PiezaPendiente(f"falta el kubeconfig de las herramientas en {self.kubeconfig}")
        self.codex_home = Path(codex_home or CODEX_HOME)
        if not (self.codex_home / "auth.json").is_file():
            raise PiezaPendiente(f"Codex no tiene la sesión iniciada: CODEX_HOME={self.codex_home} "
                                 f"{self.binario} login --device-auth")
        self.dir_trabajo = Path(dir_trabajo or DIR_TRABAJO).resolve()
        if self.dir_trabajo.is_relative_to(RAIZ.parent):
            raise ValueError(f"la carpeta de trabajo {self.dir_trabajo} está dentro del repo")
        self.dir_trabajo.mkdir(parents=True, exist_ok=True)
        self.modelo, self.esfuerzo = modelo, esfuerzo
        self.gracia_s, self.arranque_s = gracia_s, arranque_s
        self.contexto = CONTEXTO.read_text(encoding="utf-8")
        self.plantilla = PREGUNTA.read_text(encoding="utf-8")
        self.esquema = json.loads(ESQUEMA.read_text(encoding="utf-8"))
        self.version = self._version()
        self._sesion: _Sesion | None = None
        self._dir_herramienta: Path | None = None
        self._dir_sesion: Path | None = None

    # ---- piezas de la sesión
    def _version(self) -> str:
        r = subprocess.run([str(self.binario), "--version"], capture_output=True, text=True,
                           timeout=30, env=self._entorno())
        return (r.stdout or r.stderr).strip()

    def _entorno(self) -> dict:
        """Entorno MÍNIMO: sin claves de API ni variables de esta sesión."""
        env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL")
               if k in os.environ}
        env.update({"CODEX_HOME": str(self.codex_home), "SHELL": "/bin/bash", "TZ": "UTC"})
        return env

    def _argv(self) -> list[str]:
        return [str(self.binario), "app-server"]

    @property
    def _registro_filtro(self) -> Path:
        return self._dir_sesion / "filtro.jsonl"

    def _esquema_api(self) -> dict:
        """El esquema sin los campos de cabecera, que no son parte de la respuesta."""
        return {k: v for k, v in self.esquema.items() if not k.startswith("$")}

    def _escribir_config(self, cwd: Path, hook: dict | None = None) -> None:
        texto = configuracion(self.kubeconfig, cwd, self._registro_filtro, self.modelo,
                              self.esfuerzo, self.binario)
        if hook is not None:
            texto += (f"\n[hooks.state.{_toml(hook['key'])}]\nenabled = true\n"
                      f"trusted_hash = {_toml(hook['currentHash'])}\n")
        config = self.codex_home / "config.toml"
        tmp = config.with_suffix(".tmp")
        tmp.write_text(texto, encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(config)

    def _arrancar(self, cwd: Path, limite: float) -> tuple[_Sesion, dict | None]:
        """Abre el proceso y busca el filtro entre los hooks que ha cargado."""
        s = _Sesion(self._argv(), cwd, self._entorno())
        try:
            s.llamar("initialize", {"clientInfo": {"name": "guardia", "title": None,
                                                   "version": "1.0"},
                                    "capabilities": {"experimentalApi": True}}, limite)
            s.enviar({"method": "initialized"})
            hooks = [h for d in s.llamar("hooks/list", {"cwds": [str(cwd)]}, limite).get("data") or []
                     for h in d.get("hooks") or []]
            if len(hooks) != 1 or str(FILTRO) not in (hooks[0].get("command") or ""):
                raise RuntimeError(f"AISLAMIENTO: se esperaba solo el filtro de comandos y hay "
                                   f"{len(hooks)} hooks")
            return s, hooks[0]
        except RuntimeError as e:
            s.perder(f"no se pudo abrir la sesión: {e}")
            return s, None

    def _abrir(self, cwd: Path) -> _Sesion:
        """Abre el proceso y la conversación. Si falla, la sesión queda perdida con su motivo.

        Dos arranques: el primero da la huella del filtro y el segundo lo carga como fiable.
        """
        limite = time.monotonic() + self.arranque_s
        self._escribir_config(cwd)
        s, hook = self._arrancar(cwd, limite)
        if hook is None:
            return s
        s.cerrar()
        self._escribir_config(cwd, hook)
        s, hook = self._arrancar(cwd, limite)
        if hook is None:
            return s
        try:
            if hook.get("trustStatus") != "trusted" or not hook.get("enabled"):
                raise RuntimeError(f"AISLAMIENTO: Codex no da el filtro por fiable "
                                   f"({hook.get('trustStatus')})")
            cuenta = s.llamar("account/read", {}, limite).get("account") or {}
            if cuenta.get("type") != "chatgpt":
                raise RuntimeError(f"se esperaba la suscripción de ChatGPT y la cuenta es "
                                   f"{cuenta.get('type')!r}")
            s.plan = cuenta.get("planType")
            try:
                s.anotar_cuota(s.llamar("account/rateLimits/read", {}, limite).get("rateLimits"))
            except RuntimeError:
                pass                          # la cuota es informativa
            r = s.llamar("thread/start", {"model": self.modelo, "cwd": str(cwd), "ephemeral": True,
                                          "approvalPolicy": "never",
                                          "developerInstructions": self.contexto}, limite)
            s.id = (r.get("thread") or {}).get("id")
            s.modelo, s.esfuerzo = r.get("model"), r.get("reasoningEffort")
            if s.modelo != self.modelo:
                raise RuntimeError(f"se pidió {self.modelo} y Codex abrió {s.modelo}")
            if r.get("instructionSources"):
                raise RuntimeError(f"AISLAMIENTO: instrucciones ajenas {r['instructionSources']}")
        except RuntimeError as e:
            s.perder(f"no se pudo abrir la sesión: {e}")
        return s

    # ---- contrato del motor
    def preparar(self, dir_herramienta: Path) -> None:
        """Una vez por run: deja constancia de la configuración y ABRE la sesión del run."""
        if self._sesion is not None:
            self.cerrar()
        dir_herramienta.mkdir(parents=True, exist_ok=True)
        self._dir_herramienta = dir_herramienta
        # La carpeta que ven los comandos es `trabajo`; el registro del filtro queda fuera de ella.
        self._dir_sesion = Path(tempfile.mkdtemp(prefix="sesion-", dir=self.dir_trabajo))
        cwd = self._dir_sesion / "trabajo"
        cwd.mkdir()
        s = self._sesion = self._abrir(cwd)
        almacen.escribir_json(dir_herramienta / "herramienta.json", {
            "herramienta": self.nombre, "version": self.version,
            "binario": str(self.binario), "binario_sha256": almacen.sha256(self.binario),
            "modelo": s.modelo or self.modelo, "esfuerzo": s.esfuerzo or self.esfuerzo,
            "plan": s.plan,
            "sesion": "una por run; un turno por instante dentro de la misma conversación",
            "sesion_abierta": s.viva, "error_arranque": s.motivo_perdida,
            "limite_por_pregunta": "el que fija el motor (300 s, red de seguridad); "
                                   "al llegar, se interrumpe",
            "gracia_interrupcion_s": self.gracia_s, "limite_comandos": None,
            "modo_prompt": "contexto en developerInstructions; pregunta como turno del usuario",
            "argv": self._argv(),
            "config_toml": (self.codex_home / "config.toml").read_text(encoding="utf-8"),
            "filtro_sha256": almacen.sha256(FILTRO),
            "entorno": {k: (v if k in ("CODEX_HOME", "SHELL", "TZ") else "<heredada>")
                        for k, v in self._entorno().items()},
            "dir_trabajo": str(self.dir_trabajo),
            "contexto_sha256": almacen.sha256(CONTEXTO),
            "pregunta_plantilla": self.plantilla,
            "esquema_sha256": almacen.sha256(ESQUEMA),
            "precios_usd_por_millon": PRECIOS_USD_M.get(self.modelo),
        })
        shutil.copyfile(CONTEXTO, dir_herramienta / "contexto_sistema.md")

    def _tokens(self, s: _Sesion, total: dict | None) -> tuple[dict, dict | None, float | None]:
        """(tokens de la pregunta, uso en bruto de la pregunta, coste equivalente)."""
        if not total:
            return {}, None, None
        bruto = {k: (total.get(k) or 0) - (s.uso_previo.get(k) or 0)
                 for k in ("inputTokens", "cachedInputTokens", "cacheWriteInputTokens",
                           "outputTokens", "reasoningOutputTokens", "totalTokens")}
        s.uso_previo = dict(total)
        # inputTokens incluye los leídos de la caché; se separan como en Claude Code.
        tokens = {"entrada": bruto["inputTokens"] - bruto["cachedInputTokens"],
                  "salida": bruto["outputTokens"], "cache_creacion": bruto["cacheWriteInputTokens"],
                  "cache_lectura": bruto["cachedInputTokens"],
                  "pensamiento": bruto["reasoningOutputTokens"]}
        precio = PRECIOS_USD_M.get(self.modelo)
        coste = None
        if precio:
            coste = round(sum(tokens[k] * v for k, v in precio.items()) / 1e6, 6)
            s.coste_acumulado += coste
        return tokens, bruto, coste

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
        corte = interrumpida_en = id_turno = None
        interrupcion_enviada = False
        filtro_desde = len(_leer_jsonl(self._registro_filtro)) if self._dir_sesion else 0

        with open(dir_instante / "transcripcion.jsonl", "ab") as transcripcion:   # en bruto
            def recibir(linea: bytes) -> str | None:
                """Guarda la línea y la procesa. Devuelve un motivo de corte."""
                nonlocal id_turno
                transcripcion.write(linea)
                transcripcion.flush()
                try:
                    e = json.loads(linea)
                except ValueError:
                    turno.lineas_no_json += 1
                    return None
                if not isinstance(e, dict) or s.atender(e):
                    return None
                if "method" in e:
                    p = e.get("params") or {}
                    if e["method"] == "account/rateLimits/updated":
                        s.anotar_cuota(p.get("rateLimits"))
                    # Lo que llegue tarde de un turno anterior no cuenta para este.
                    de = p.get("turnId") or (p.get("turn") or {}).get("id")
                    if turno.id and de and de != turno.id:
                        return None
                    return turno.procesar(e["method"], p)
                if e.get("id") == id_turno:
                    if "error" in e:
                        turno.fin = {"status": "failed", "error": e["error"]}
                    else:
                        turno.id = ((e.get("result") or {}).get("turn") or {}).get("id") or turno.id
                return None

            if s is None or not s.viva:
                corte = "SIN_SESION"
            else:
                while not s.cola.empty():            # avisos llegados entre dos preguntas
                    linea = s.cola.get_nowait()
                    if linea is None:
                        s.cola.put(None)
                        break
                    s.arranque.append(linea)
                s.preguntas += 1
                id_turno = s.pedir("turn/start", {
                    "threadId": s.id, "input": [{"type": "text", "text": pregunta}],
                    "effort": self.esfuerzo, "outputSchema": self._esquema_api()})
                if id_turno is None:
                    s.perder("no se pudo escribir la pregunta en el proceso")
                    corte = "PERDIDA"
            while corte is None and turno.fin is None:
                ahora = time.monotonic()
                if cancelar.is_set():
                    s.perder("cancelado por el motor")
                    corte = "CANCELADO"
                    break
                if interrumpida_en is None and ahora - t0 >= limite_s:
                    interrumpida_en = ahora
                if interrumpida_en is not None and not interrupcion_enviada and turno.id:
                    interrupcion_enviada = True
                    s.pedir("turn/interrupt", {"threadId": s.id, "turnId": turno.id})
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
                motivo = recibir(linea)
                if motivo:
                    s.perder(motivo)
                    corte = motivo
            # Lo que quede en la cola va a esta transcripción: todo, si el proceso ha muerto.
            if s is not None and corte != "SIN_SESION":
                limite_vaciado = time.monotonic() + (5 if not s.viva else 0)
                while True:
                    try:
                        linea = s.cola.get(timeout=max(0.0, limite_vaciado - time.monotonic()))
                    except queue.Empty:
                        break
                    if linea is None:
                        s.viva = False
                        break
                    recibir(linea)

        filtro = _leer_jsonl(self._registro_filtro, filtro_desde) if self._dir_sesion else []
        # El registro del filtro es la lista completa: lo pedido, pasara o no. Codex solo notifica los
        # comandos que llegan a arrancar, y de ahí sale cómo acabó cada uno.
        pendientes = list(turno.comandos)
        comandos = []
        for n, f in enumerate(filtro, 1):
            acabado = next((c for c in pendientes
                            if f.get("permitido") and c["comando"] == f.get("comando")), None)
            if acabado is not None:
                pendientes.remove(acabado)
            comandos.append({
                "n": n, "t_s": round((f.get("t") or 0) - t_inicio.timestamp(), 2),
                "comando": f.get("comando"), "denegado": not f.get("permitido"),
                "error": acabado["error"] if acabado else True,
                "codigo_salida": acabado.get("codigo_salida") if acabado else None,
                **({} if f.get("herramienta") == "Bash" else {"herramienta": f.get("herramienta")})})
        # Segunda comprobación: todo lo que arrancó tiene que haber pasado antes por el filtro.
        sin_filtrar = [c["comando"] for c in pendientes if not c["denegado"]]
        if sin_filtrar and s is not None and not (corte or "").startswith("AISLAMIENTO"):
            corte = f"AISLAMIENTO: comandos que no pasaron por el filtro: {sin_filtrar[:3]}"
            s.perder(corte)

        fin = turno.fin or {}
        error_turno = fin.get("error") or {}
        respuesta = turno.respuesta()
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
            estado = "COMPLETADA" if respuesta is not None else "TIMEOUT"
            if corte == "PERDIDA":
                error = s.motivo_perdida
        elif corte == "PERDIDA":
            estado, error = "ERROR", s.motivo_perdida
        elif fin.get("status") != "completed":
            estado = "ERROR"
            error = f"{fin.get('status')}: {error_turno.get('message')}"
        elif turno.modelo_cambiado:
            estado, error = "ERROR", f"Codex cambió de modelo: {turno.modelo_cambiado}"
        else:
            estado = "COMPLETADA"

        tokens, bruto, coste = self._tokens(s, turno.uso_total) if s is not None else ({}, None, None)
        return {
            "estado": estado, "respuesta": respuesta, "error": error,
            "t_inicio": almacen.iso(t_inicio), "t_fin": almacen.iso(almacen.ahora()),
            "duracion_s": round(time.monotonic() - t0, 2), "pregunta": pregunta,
            "sesion": {"id": s.id if s else None, "pregunta_n": s.preguntas if s else None,
                       "interrumpida": interrumpida, "sigue_abierta": bool(s and s.viva)},
            "n_comandos": len(comandos), "n_denegados": sum(c["denegado"] for c in comandos),
            "comandos": comandos,
            "tokens": tokens, "uso_bruto": bruto,
            "coste_equiv_usd": coste,
            "coste_equiv_usd_acumulado": round(s.coste_acumulado, 6) if s else None,
            "cuota": ({"uso_5h": s.cuota.get(300), "uso_7d": s.cuota.get(10080), "plan": s.plan}
                      if s else None),
            "motivo_fin": fin.get("status"), "info_error": error_turno.get("codexErrorInfo"),
            "errores_intermedios": turno.errores, "avisos": turno.avisos,
            "version_herramienta": self.version,
            "modelo": (s.modelo if s else None) or self.modelo, "esfuerzo": self.esfuerzo,
            "lineas_no_json": turno.lineas_no_json,
        }

    def cerrar(self) -> dict:
        """Al final del run: cierra la sesión y deja constancia de cómo terminó."""
        s, self._sesion = self._sesion, None
        if s is None:
            return {"sesion": None}
        info = s.cerrar()
        d = self._dir_herramienta
        if d is not None:
            if s.err:
                (d / "stderr.log").write_bytes(bytes(s.err))
            if self._registro_filtro.is_file():
                shutil.copyfile(self._registro_filtro, d / "filtro.jsonl")
        info["ficheros_dejados_en_cwd"] = sorted(
            str(p.relative_to(s.cwd)) for p in s.cwd.rglob("*")
            if p.relative_to(s.cwd).parts[0] != ".kube-cache")
        shutil.rmtree(self._dir_sesion, ignore_errors=True)
        self._dir_sesion = None
        return info
