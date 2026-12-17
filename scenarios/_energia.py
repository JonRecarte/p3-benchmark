#!/usr/bin/env python3
"""
Pieza COMÚN de las averías de ENERGÍA Y COSTE (53–57, 15-12-2026): el servicio de TARIFAS y el
coste de energía por workload.

Diseño aprobado por el autor el 15-12-2026 (CLAUDE.md §7.1, «Averías 53–57»):
  · Kepler no sirve como señal (~147 W en todos los nodos). La señal es el COSTE: potencia
    estimada por workload × tarifa eléctrica de su sitio.
  · TARIFAS: servicio `energy-tariffs` (workloads/energy-tariffs-1.0.0/), un contenedor Docker en
    el host de management, fuera de Kubernetes (como el registro de fuentes de `_externo.py`).
    Precios de contrato en `NORMALES`. Prometheus lo raspa (job `energy-tariffs`,
    manifests/scrapeconfig-energy-tariffs.yaml).
  · POTENCIA: 12 W por núcleo usado + 6 W por núcleo reservado. Valores DECLARADOS, no medidos.
    Los publica el propio servicio y los usa la regla de manifests/prometheusrule-workload-energy.yaml
    (`workload:power_watts:estimated` y `workload:energy_cost_eur_per_hour:estimated`).
  · OBJETIVO de coste (prompt): hay problema si el mismo servicio se puede dar por al menos un
    30 % menos (`UMBRAL_AHORRO_PCT`) durante más de 4 minutos seguidos (`UMBRAL_S`). Por debajo no
    compensa: mover el target corta parte del tráfico ~1 min.

MANDO: `PUT /admin/tariffs` (solo contesta a 127.0.0.1: las herramientas no llegan) con
`ttl_seconds` obligatorio. El precio vuelve solo al de contrato al caducar o si el servicio se
reinicia: la avería se retira aunque el motor muera.

Solo lee, salvo `fijar()`, `normalizar()` y `arrancar()`.

CLI
  python3 scenarios/_energia.py            estado (solo lectura)
  python3 scenarios/_energia.py arrancar   montaje permanente del servicio (TOCA EL TESTBED)
"""

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import _demanda as dem
import _externo as ext
import testbed

CONTENEDOR = "energy-tariffs"
IMAGEN = f"{testbed.REGISTRO_IMAGENES}/energy-tariffs:1.0.0"
PUERTO = 8098
URL = f"http://127.0.0.1:{PUERTO}"               # el mando solo contesta en el propio host
NORMALES = {"edge": 0.16, "fog": 0.15, "cloud": 0.14}        # EUR/kWh
VATIOS_NUCLEO_USADO = 12
VATIOS_NUCLEO_RESERVADO = 6
UMBRAL_AHORRO_PCT = 30
UMBRAL_S = 240

TTL_S = 1200                     # > T_MAX_SEGURIDAD_S (900): como el dead-man de 43–52
ESPERA_PROM_S = 90               # raspado cada 15 s + regla cada 15 s, con margen
INTENTOS = 3
PAUSA_S = 2
FICHERO_REGISTRO = "inyecciones.jsonl"

Q_TARIFA = 'energy_tariff_eur_per_kwh{{job="energy-tariffs",cluster="{c}"}}'
_SEL = f'namespace="{dem.NAMESPACE}",workload="{dem.WORKLOAD}"'
Q_VATIOS = f"sum(workload:power_watts:estimated{{{_SEL}}})"
Q_COSTE = f"sum(workload:energy_cost_eur_per_hour:estimated{{{_SEL}}})"


def igual(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < 1e-6


def ahorro_pct(actual: float, alternativa: float) -> float:
    """Cuánto menos cuesta la alternativa, en % del coste actual."""
    return round(100 * (1 - alternativa / actual), 1)


# ============================================================
# Lecturas
# ============================================================

def _pedir(ruta: str, metodo: str = "GET", cuerpo: dict | None = None, timeout: float = 5) -> dict:
    """Petición al servicio. `error` si no contesta o no es un 200. Nunca lanza."""
    r = urllib.request.Request(URL + ruta, method=metodo,
                               data=None if cuerpo is None else json.dumps(cuerpo).encode())
    err = None
    for i in range(INTENTOS):
        if i:
            time.sleep(PAUSA_S)
        try:
            with urllib.request.urlopen(r, timeout=timeout) as x:
                return json.loads(x.read())
        except urllib.error.HTTPError as e:
            with e:
                return {"error": f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}"}
        except (OSError, ValueError) as e:
            err = repr(getattr(e, "reason", e))[:200]
    return {"error": err}


def servicio() -> dict:
    """`contract`, `current` y `temporary` (precios puestos por el motor y lo que les queda)."""
    return _pedir("/admin/tariffs")


def en_prometheus() -> dict:
    """Tarifa de cada sitio tal como la ve Prometheus (lo que verán las herramientas)."""
    return {c: dem.prom(Q_TARIFA.format(c=c)) for c in NORMALES}


def coste() -> dict:
    """Potencia estimada y coste del target según la regla de Prometheus."""
    w, e = dem.prom(Q_VATIOS), dem.prom(Q_COSTE)
    return {"vatios": None if w is None else round(w, 3),
            "eur_por_hora": None if e is None else round(e, 8)}


def son_normales(precios: dict | None) -> bool:
    return bool(precios) and all(igual(precios.get(c), v) for c, v in NORMALES.items())


def en_canonico(s: dict | None = None, p: dict | None = None) -> dict:
    """Canónico = el servicio contesta con los precios de contrato, sin ningún precio temporal, y
    Prometheus ve esos mismos precios."""
    s = s if s is not None else servicio()
    p = p if p is not None else en_prometheus()
    serv = son_normales(s.get("current")) and not s.get("temporary")
    prom = son_normales(p)
    return {"ok": serv and prom, "servicio_normal": serv, "prometheus_normal": prom,
            "servicio": s, "prometheus": p}


def lectura() -> dict:
    """Registro: sonda, CPU y réplicas del target, tarifas y coste."""
    return {**dem.efecto_cpu(), "tarifas": en_prometheus(), "coste": coste()}


def exigir_senal() -> dict:
    """La señal de coste tiene que estar sana ANTES de la avería: servicio y Prometheus con los
    precios de contrato y la regla dando el coste del target. Si no, excepción (el motor aborta)."""
    c = en_canonico()
    k = coste()
    if not c["ok"] or k["vatios"] is None or k["eur_por_hora"] is None:
        raise RuntimeError(f"la señal de coste de energía no está sana antes de inyectar: "
                           f"{json.dumps({**c, 'coste': k}, ensure_ascii=False)[:600]}")
    return {"tarifas": c["prometheus"], "coste": k}


# ============================================================
# Cambios (TOCAN EL TESTBED: el servicio de tarifas en management)
# ============================================================

def fijar(cluster: str, precio: float, ttl_s: float) -> dict:
    """Precio temporal de un sitio. Lanza si el servicio no lo acepta."""
    s = _pedir("/admin/tariffs", "PUT", {"cluster": cluster, "eur_per_kwh": float(precio),
                                         "ttl_seconds": float(ttl_s)})
    if "error" in s or not igual((s.get("current") or {}).get(cluster), precio):
        raise RuntimeError(f"no se pudo fijar la tarifa de {cluster}: {json.dumps(s)[:300]}")
    return {"t": dem.ahora_iso(), **s}


def normalizar() -> dict:
    """Vuelve a los precios de contrato. Idempotente. Si el servicio no contesta, lo rearranca:
    los precios temporales viven en el proceso, así que arranca con los de contrato."""
    s = _pedir("/admin/tariffs", "DELETE")
    if "error" not in s:
        return {"rearrancado": False, **s}
    a = arrancar(reiniciar=True)
    return {"rearrancado": True, "motivo": s["error"], "arranque": a, **servicio()}


def esperar_prometheus(esperados: dict, max_s: float | None = None, cada_s: float = 3) -> dict:
    """Espera a que Prometheus vea esos precios ({cluster: precio}), como mucho `max_s`
    (`ESPERA_PROM_S`). No lanza."""
    max_s = ESPERA_PROM_S if max_s is None else max_s
    t0 = time.monotonic()
    while True:
        p = en_prometheus()
        ok = all(igual(p.get(c), v) for c, v in esperados.items())
        tardo = round(time.monotonic() - t0, 1)
        if ok or tardo >= max_s:
            return {"ok": ok, "tardo_s": tardo, "prometheus": p}
        time.sleep(cada_s)


def contenedor() -> dict:
    r = ext._docker("inspect", CONTENEDOR)
    if r.returncode != 0:
        no = "no such" in (r.stderr or "").lower()
        return {"existe": False if no else None, "corriendo": None,
                **({} if no else {"error": (r.stderr or "").strip()[:200]})}
    info = json.loads(r.stdout)[0]
    return {"existe": True, "corriendo": bool(info.get("State", {}).get("Running")),
            "imagen": info.get("Config", {}).get("Image"),
            "politica": info.get("HostConfig", {}).get("RestartPolicy", {}).get("Name")}


def arrancar(reiniciar: bool = False) -> dict:
    """Montaje permanente: arranca el servicio si no existe o está parado (`unless-stopped`:
    vuelve solo tras reiniciar management). Con `reiniciar`, reinicia el que ya corre."""
    e = contenedor()
    if e.get("corriendo") and not reiniciar:
        return {"cambio": False, "contenedor": e}
    if e.get("existe"):
        r = ext._docker("restart" if e.get("corriendo") else "start", CONTENEDOR, timeout=60)
    else:
        r = ext._docker("run", "-d", "--name", CONTENEDOR, "--network", "host",
                        "--restart", "unless-stopped", "-e", f"PORT={PUERTO}", IMAGEN, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo arrancar {CONTENEDOR}: {(r.stderr or '').strip()[:300]}")
    return {"cambio": True, "contenedor": contenedor()}


# ============================================================
# Averías de tarifa (53, 54 y 57): solo cambia el precio de un sitio
# ============================================================

def inyectar_tarifa(averia: tuple, run_id: str, p: dict, d: Path, ttl_s: float) -> dict:
    """Pone el precio y espera a que Prometheus lo vea (la señal llega a las herramientas)."""
    aid, nombre = averia
    antes = exigir_senal()
    registro = {"run_id": run_id, "averia_id": aid, "nombre": nombre, "params": p,
                "cluster": p["cluster"], "namespace": dem.NAMESPACE, "workload": dem.WORKLOAD,
                "antes": {**dem.efecto_en_target(), **antes}, "t_inject": dem.ahora_iso()}
    registro["tarifa"] = fijar(p["cluster"], p["eur_kwh"], ttl_s)
    registro["prometheus"] = esperar_prometheus({p["cluster"]: p["eur_kwh"]})
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not registro["prometheus"]["ok"]:
        raise RuntimeError(f"Prometheus no ve la tarifa nueva en {ESPERA_PROM_S} s: "
                           f"{registro['prometheus']}")
    return registro


def presencia_tarifa(p: dict) -> dict:
    """Presente = el servicio tiene ese precio puesto (sin caducar) y Prometheus no lo desmiente.
    Una lectura fallida de Prometheus (None) queda en la evidencia y no cuenta como ausencia."""
    s = servicio()
    c = p["cluster"]
    puesto = igual((s.get("current") or {}).get(c), p["eur_kwh"]) and c in (s.get("temporary") or {})
    ve = None
    for i in range(INTENTOS):
        if i:
            time.sleep(PAUSA_S)
        prom = en_prometheus()
        ve = None if prom.get(c) is None else igual(prom[c], p["eur_kwh"])
        if ve is not None:
            break
    return {"ok": puesto and ve is not False,
            "evidencia": {"puesto": puesto, "prometheus_lo_ve": ve, "servicio": s, **lectura()}}


def retirar_tarifa(clave: str) -> str:
    s = normalizar()
    return (f"{clave}: tarifas de contrato " + ("restauradas" if son_normales(s.get("current"))
                                                else f"NO RESTAURADAS: {json.dumps(s)[:200]}")
            + (" (servicio rearrancado)" if s.get("rearrancado") else ""))


def retirada_tarifa() -> dict:
    """Retirada = precios de contrato en el servicio y en Prometheus (que la base del run
    siguiente no vea el precio de este)."""
    e = esperar_prometheus(NORMALES)
    c = en_canonico()
    return {"ok": c["ok"], "evidencia": {"espera": {k: e[k] for k in ("ok", "tardo_s")}, **c,
                                         "coste": coste()}}


# ============================================================
# CLI común de los módulos s53–s57
# ============================================================

def cli(mod, argv=None) -> int:
    """`estado` (solo lectura), `probar` y `revert` (TOCAN EL TESTBED)."""
    import argparse

    import _red as red
    ap = argparse.ArgumentParser(description=mod.__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    p.add_argument("--cada", type=int, default=15)
    p.add_argument("--params", type=json.loads, default=None, help="JSON, como en el motor")
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"activa": mod.verificar_activa(), "retirada": mod.verificar_retirada()},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(mod.revert())
        res = mod.verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if red.probar(mod, args.params, args.base, args.observar, args.cada) else 1



if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "arrancar":
        print(json.dumps(arrancar(), indent=2, default=str))
    else:
        print(json.dumps({"contenedor": contenedor(), "canonico": en_canonico(), "coste": coste()},
                         indent=2, default=str))
