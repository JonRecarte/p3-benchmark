"""Filtro de comandos de Codex: la MISMA lista que Claude Code (claude_code.patrones_permitidos).

Codex no tiene una lista de comandos como `--permission-mode dontAsk` de Claude Code. Tiene
hooks: antes de cada comando ejecuta este programa, le pasa el comando por stdin y, si contesta
«deny», el comando no se ejecuta y Codex recibe el motivo.

QUÉ DEJA PASAR (medido el 15-12-2026 sobre los 10 252 comandos de Claude en campaigns/)
  · kubectl --context <edge|fog|cloud> <get|describe|logs|top> …   (el verbo va detrás del contexto:
    a Claude también se le rechaza `kubectl --context fog -n p0-app get …`)
  · curl -s|-sG|-s -G|-G -s  http://192.168.0.65:9090/api/v1/…
  · detrás de una tubería, filtros de texto: grep, head, tail, sort, uniq, cut, tr, wc, jq, paste y
    `sed` solo para sustituir; `echo` y `date` en cualquier sitio
  · varios de los anteriores encadenados con | ; && || o salto de línea
  · redirecciones solo a /dev/null o entre descriptores (2>&1)
QUÉ RECHAZA, como a Claude: bucles, variables, $(…), comillas invertidas, awk, python, ficheros.

OJO: el kubeconfig de las herramientas es de administrador (medido el 15-12-2026). Contra una
escritura en el cluster, este filtro es la barrera; las demás solo limitan ficheros y red.

NO ES LA ÚNICA BARRERA. OpenAI avisa de que un hook que falla deja pasar el comando. Por eso:
  · los comandos corren además en el sandbox de Codex (sin repositorio, y red solo al testbed);
  · el adaptador vuelve a pasar este filtro a cada comando que Codex dice haber ejecutado, y cierra
    la sesión si alguno no debía haber pasado.

Como programa (lo llama Codex):  codex_filtro.py <registro.jsonl>
Sin dependencias del proyecto: se ejecuta con `python3 -I`.
"""
from __future__ import annotations

import json
import re
import shlex
import sys
import time

PROMETHEUS_API = "http://192.168.0.65:9090/api/v1/"
CONTEXTOS = ("edge", "fog", "cloud")
VERBOS_KUBECTL = ("get", "describe", "logs", "top")
OPCIONES_CURL = (("-s",), ("-sG",), ("-s", "-G"), ("-G", "-s"))
FILTROS_TEXTO = ("grep", "head", "tail", "sort", "uniq", "cut", "tr", "wc", "jq", "paste", "sed")
SIN_ENTRADA = ("echo", "date")
MOTIVO = ("Comando rechazado: solo se permiten los comandos indicados en tus instrucciones "
          "(sin bucles, variables ni ficheros).")

_OPERADORES = ("&&", "||", "|&", ";", "|", "\n")
_SUSTITUCION_SED = re.compile(r"s([/|#,:]).*\1.*\1[gpI0-9]*", re.S)


class _NoPermitido(Exception):
    pass


def _trocear(orden: str) -> list[tuple[str, list[str]]]:
    """[(operador que lo precede, palabras)] de cada comando simple.

    Recorre el texto respetando las comillas. Todo lo que el shell expandiría o redirigiría y no
    esté permitido levanta _NoPermitido.
    """
    trozos: list[tuple[str, list[str]]] = []
    operador, palabras, actual, abierta = "", [], "", False
    i, n = 0, len(orden)

    def cerrar_palabra():
        nonlocal actual, abierta
        if abierta:
            palabras.append(actual)
        actual, abierta = "", False

    while i < n:
        c = orden[i]
        if c == "'":
            fin = orden.find("'", i + 1)
            if fin < 0:
                raise _NoPermitido("comilla sin cerrar")
            actual, abierta, i = actual + orden[i + 1:fin], True, fin + 1
        elif c == '"':
            i, abierta = i + 1, True
            while True:
                if i >= n:
                    raise _NoPermitido("comilla sin cerrar")
                d = orden[i]
                if d == '"':
                    i += 1
                    break
                if d == "\\" and i + 1 < n and orden[i + 1] in '"\\$`\n':
                    actual += "" if orden[i + 1] == "\n" else orden[i + 1]
                    i += 2
                    continue
                if d == "`" or (d == "$" and re.match(r"[A-Za-z0-9_{(@*#?$!-]", orden[i + 1:i + 2])):
                    raise _NoPermitido("expansión")
                actual, i = actual + d, i + 1
        elif c == "\\":
            if i + 1 >= n:
                raise _NoPermitido("barra al final")
            if orden[i + 1] != "\n":
                actual, abierta = actual + orden[i + 1], True
            i += 2
        elif c in "`()" or (c == "$" and re.match(r"[A-Za-z0-9_{('\"@*#?$!-]", orden[i + 1:i + 2])):
            raise _NoPermitido("expansión o subshell")
        elif c in "{}" and not abierta and orden[i + 1:i + 2] in ("", " ", "\t", "\n", ";"):
            raise _NoPermitido("grupo de comandos")
        elif c == "#" and not abierta:
            raise _NoPermitido("comentario")
        elif c in "<>" or orden.startswith("&>", i):
            m = re.match(r"(?:&>>?|>>?)\s*/dev/null(?=$|[\s;|&])|>&[12](?=$|[\s;|&])", orden[i:])
            if not m or (abierta and not actual.isdigit()):
                raise _NoPermitido("redirección")
            actual, abierta = "", False         # el descriptor (2>) no es una palabra
            i += m.end()
        elif (op := next((o for o in _OPERADORES if orden.startswith(o, i)), None)):
            cerrar_palabra()
            if palabras:
                trozos.append((operador, palabras))
                operador, palabras = op, []
            elif op != "\n":
                raise _NoPermitido("operador suelto")
            i += len(op)
        elif c == "&":
            raise _NoPermitido("segundo plano")
        elif c in " \t\r":
            cerrar_palabra()
            i += 1
        else:
            actual, abierta, i = actual + c, True, i + 1
    cerrar_palabra()
    if palabras:
        trozos.append((operador, palabras))
    elif operador not in ("", ";", "\n"):
        raise _NoPermitido("operador suelto")
    return trozos


def _kubectl(p: list[str]) -> bool:
    if len(p) >= 2 and p[1].startswith("--context="):
        contexto, resto = p[1].split("=", 1)[1], p[2:]
    elif len(p) >= 3 and p[1] == "--context":
        contexto, resto = p[2], p[3:]
    else:
        return False
    if contexto not in CONTEXTOS or not resto or resto[0] not in VERBOS_KUBECTL:
        return False
    # El contexto y las credenciales no se pueden cambiar más adelante en la misma orden.
    return not any(re.match(r"--(context|kubeconfig|server|token|user|cluster|as)(=|$)|-s(=|$|http)", x)
                   for x in resto[1:])


def _curl(p: list[str]) -> bool:
    for opciones in OPCIONES_CURL:
        k = len(opciones)
        if tuple(p[1:1 + k]) == opciones and len(p) > 1 + k and p[1 + k].startswith(PROMETHEUS_API):
            resto = p[2 + k:]
            # Una sola URL, y nada que escriba o lea ficheros ni cambie de destino.
            if any(re.match(r"-(o|O|T|K|x|d|F|X)|--(output|remote|upload|config|proxy|data-binary|"
                            r"data-raw|data$|form|request|next|url|connect-to|resolve)", x)
                   or re.match(r"[a-z]+://", x) for x in resto):
                return False
            return not any(re.match(r"[^=]*@", v) for o, v in zip(resto, resto[1:])
                           if o == "--data-urlencode")
    return False


def _sed(p: list[str]) -> bool:
    guiones = [x for x in p[1:] if x not in ("-E", "-r", "-n", "-e")]
    return bool(guiones) and all(_SUSTITUCION_SED.fullmatch(x) for x in guiones)


def evaluar(orden: str) -> bool:
    """True si el comando se puede ejecutar."""
    if not isinstance(orden, str) or not orden.strip():
        return False
    try:
        trozos = _trocear(orden)
    except _NoPermitido:
        return False
    for operador, p in trozos:
        programa = p[0]
        if programa == "kubectl":
            bien = _kubectl(p)
        elif programa == "curl":
            bien = _curl(p)
        elif programa in SIN_ENTRADA:
            bien = True
        elif programa in FILTROS_TEXTO:
            bien = operador in ("|", "|&") and (programa != "sed" or _sed(p))
        else:
            bien = False
        if not bien:
            return False
    return bool(trozos)


def desenvolver(orden: str) -> str:
    """El comando que pidió la herramienta, sin el `/bin/bash -c '…'` que le pone Codex."""
    try:
        p = shlex.split(orden)
    except ValueError:
        return orden
    if len(p) == 3 and re.fullmatch(r"(/usr)?(/bin/)?(ba|z)?sh", p[0]) and p[1] in ("-c", "-lc"):
        return p[2]
    return orden


def main(argv: list[str]) -> int:
    """Lo que ejecuta Codex antes de cada herramienta. Ante cualquier duda, rechaza."""
    nombre = orden = None
    try:
        entrada = json.load(sys.stdin)
        nombre = entrada.get("tool_name")
        datos = entrada.get("tool_input")
        orden = datos.get("command") if isinstance(datos, dict) else None
        permitido = nombre == "Bash" and evaluar(orden)
    except Exception:                                                   # noqa: BLE001
        permitido = False
    try:
        with open(argv[1], "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 3), "herramienta": nombre, "comando": orden,
                                "permitido": permitido}, ensure_ascii=False) + "\n")
    except (OSError, IndexError):
        permitido = False                    # sin registro no hay auditoría: no se ejecuta
    if not permitido:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": MOTIVO}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
