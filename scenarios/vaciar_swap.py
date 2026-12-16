#!/usr/bin/env python3
"""
Vaciar el swap de un nodo (08-12-2026; decidido por el autor: vaciar el de fog antes de cada
campaña de 18, 19 y 20). TOCA EL TESTBED con `--si` y necesita su autorización expresa cada vez.

POR QUÉ (CLAUDE.md §7.1, averías 15–20): cada prueba con presión de RAM deja páginas en el swap de
fog (+50 a +350 MB) que solo vuelven a memoria cuando se tocan; el portón de salud corta con más de
900 MB (`motor/salud.py`, `UMBRAL_SWAP_MB`) y una campaña de 18–20 lo cruzaría a mitad.

QUÉ HACE: `swapoff` y `swapon` de los mismos dispositivos que estén activos (los de
`swapon --show`, no `-a`, por si alguno no está en fstab), con sudo; la contraseña va por la
entrada estándar de `sudo -S`, nunca en la línea de órdenes ni en la salida.

SALVAGUARDAS (sin `--si` solo informa):
  · no se ejecuta con una campaña en marcha en management (`motor/run_campaign.py`);
  · al volver las páginas a memoria, la memoria disponible del nodo baja lo que ocupe el swap:
    se exige que quede al menos `--suelo-mi` (500 MiB por defecto; fog deja de responder con
    ~250 MiB disponibles: R3 de s18 con 800 MiB, 08-12-2026). Si no, no hace nada y lo dice
    (la alternativa sería reiniciar la VM, que no hace esta herramienta).

  python3 scenarios/vaciar_swap.py fog            # solo informa (SSH de lectura)
  python3 scenarios/vaciar_swap.py fog --si       # vacía si es seguro
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _nodo as nodo  # noqa: E402

SUELO_MI = 500
T_VACIAR_S = 900               # swapoff de ~0,8 GB puede tardar minutos con el disco ocupado


def memoria(n: str) -> dict:
    """MemAvailable, swap usado y dispositivos de swap del nodo (SSH, sin sudo)."""
    r = nodo.ssh(n, "grep -E '^(MemAvailable|SwapTotal|SwapFree):' /proc/meminfo; "
                    "swapon --show=NAME --noheadings", timeout=30)
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200], "codigo": r.returncode}
    kb = {m[1]: int(m[2]) for m in re.finditer(r"^(\w+):\s+(\d+) kB", r.stdout, re.M)}
    disp = [x.strip() for x in r.stdout.splitlines() if x.strip().startswith("/")]
    return {"disponible_mi": round(kb["MemAvailable"] / 1024),
            "swap_usado_mi": round((kb["SwapTotal"] - kb["SwapFree"]) / 1024),
            "swap_total_mi": round(kb["SwapTotal"] / 1024), "dispositivos": disp}


def campana_en_marcha() -> list[str]:
    r = subprocess.run(["pgrep", "-af", "motor/run_campaign.py"], capture_output=True, text=True)
    return [l for l in r.stdout.splitlines() if "pgrep" not in l]


def decision(m: dict, suelo_mi: int) -> dict:
    """¿Se puede vaciar? Queda `disponible - swap usado`."""
    if "error" in m:
        return {"ok": False, "motivo": f"no se pudo leer la memoria del nodo: {m['error']}"}
    if not m["dispositivos"]:
        return {"ok": False, "motivo": "el nodo no tiene swap activo"}
    queda = m["disponible_mi"] - m["swap_usado_mi"]
    if queda < suelo_mi:
        return {"ok": False, "queda_mi": queda,
                "motivo": f"quedarían {queda} MiB disponibles (< {suelo_mi}): no es seguro"}
    return {"ok": True, "queda_mi": queda}


def vaciar(n: str, dispositivos: list[str]) -> subprocess.CompletedProcess:
    destino, clave = nodo._credenciales()[n]
    devs = " ".join(dispositivos)
    orden = f"sudo -S -p '' sh -c 'swapoff {devs} && swapon {devs}'"
    cmd = ["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
           destino, orden]
    try:
        return subprocess.run(cmd, input=clave + "\n", capture_output=True, text=True,
                              timeout=T_VACIAR_S, env={**os.environ, "SSHPASS": clave})
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd[:3], 124, "", f"timeout ({T_VACIAR_S}s)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("nodo", choices=["fog", "cloud", "edge"])
    ap.add_argument("--si", action="store_true", help="vaciar de verdad (TOCA EL TESTBED)")
    ap.add_argument("--suelo-mi", type=int, default=SUELO_MI)
    args = ap.parse_args(argv)

    en_marcha = campana_en_marcha()
    m = memoria(args.nodo)
    d = decision(m, args.suelo_mi)
    print(json.dumps({"nodo": args.nodo, "antes": m, "decision": d,
                      "campana_en_marcha": en_marcha}, ensure_ascii=False, indent=2))
    if not args.si:
        return 0 if d["ok"] else 1
    if en_marcha:
        print("NO SE VACÍA: hay una campaña en marcha", file=sys.stderr)
        return 2
    if not d["ok"]:
        print(f"NO SE VACÍA: {d['motivo']}", file=sys.stderr)
        return 1
    r = vaciar(args.nodo, m["dispositivos"])
    despues = memoria(args.nodo)
    err = (r.stderr or "").strip()
    print(json.dumps({"codigo": r.returncode, "error": err[:300] if r.returncode else None,
                      "despues": despues}, ensure_ascii=False, indent=2))
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
