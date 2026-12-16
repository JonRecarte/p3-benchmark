#!/usr/bin/env python3
"""
Avería 33 (fase A) · Versión nueva defectuosa · Certificado erróneo en la versión nueva.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE. Fuente: Ghosh22.
Requisito del Excel: «Versiones sana y defectuosa registradas con hash; requiere TLS entre client
y target».

QUÉ INYECTA (diseño aprobado por el autor el 10-12-2026, decisiones T1–T7; CLAUDE.md §7.1)
  Montaje permanente (no lo hace esta avería): la pasarela TLS `tls-gateway` en fog delante del
  target (canónica 1.2.0 desde el 10-12-2026; antes 1.0.0), y el client de edge (0.2.3) entrando por ella en HTTPS y validando el certificado
  con la CA propia. El client de cloud y la demanda de fondo siguen por HTTP directo al target.
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (T7, como 26–32).
  2. AVERÍA: un RELEASE de la pasarela (T5): imagen 1.3.0 (antes 1.1.0; un cambio inofensivo:
     un resumen periódico en el log) y, en la misma plantilla, la rotación del certificado al Secret
     `tls-gateway-cert-v2`, emitido por la misma CA pero solo para los nombres internos del
     cluster (`…svc.cluster.local`), no para el nombre multicluster por el que entran los
     consumidores (`…svc.clusterset.local`) (T4). `inject()` crea antes ese Secret en fog, cloud y
     edge (T6) y parchea la pasarela en Karmada; el rolling update termina con normalidad (la
     pasarela arranca y está lista). Es una revisión nueva del Deployment.
  Efecto esperado (inferencia hasta R23): el client de edge al 0 % con `connection_error`
  (verificación del nombre), la sonda TLS de cloudprober al 0 %; la sonda HTTP de siempre, el
  fondo y el client de cloud, intactos.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y devuelve la pasarela a su estado
canónico (`IMAGEN_SANA` con `tls-gateway-cert`) y, después, borra el Secret nuevo.

PRESENTE = la release nueva (1.3.0 + Secret nuevo) EN VIGOR en la pasarela (Karmada, fog y todos
sus pods vivos) Y el Secret nuevo existe en fog Y la demanda de fondo envía. La sonda TLS y el
client de edge se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s33_certificado_erroneo.py estado
  python3 scenarios/s33_certificado_erroneo.py probar --base 60 --duracion 300
  python3 scenarios/s33_certificado_erroneo.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _ram as ram  # noqa: E402
import _tls as tls  # noqa: E402

AVERIA_ID = 33
NOMBRE = "Certificado erróneo en la versión nueva"
GRUPO = "Versión nueva defectuosa"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = tls.DEPLOYMENT
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
T_DESPLIEGUE_S = 240           # la pasarela arranca en segundos; el rolling update termina solo

PARAMS_POR_DEFECTO = {
    "imagen": tls.IMAGEN_NUEVA,
    "secret": tls.SECRET_NUEVO,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s33")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _coincide(e: dict, p: dict) -> dict:
    return tls.coincide(e, p["imagen"], p["secret"])


def _pods(e: dict) -> list[dict]:
    return [{k: x.get(k) for k in ("pod", "fase", "listo", "reinicios", "imagen", "secret")}
            for x in e.get("pods") or [] if tls.vivo(x)]


def registro_efecto() -> dict:
    """Lo que se ve: sonda TLS, client de edge (métricas y entrega) y el target."""
    return {"tls": tls.metricas(), "client_edge": ctl.metricas_client("edge"),
            "target": dem.efecto_en_target()}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s33", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    if p["imagen"] == tls.IMAGEN_SANA and p["secret"] == tls.SECRET_CANONICO:
        raise ValueError("la release nueva tiene que ser distinta de la canónica")
    fondo = ram.exigir_fondo()
    if not tls.en_canonico(tls.estado())["ok"]:
        raise RuntimeError("la pasarela no está en su estado canónico antes de inyectar")
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": registro_efecto(), "fondo": ram.fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(),
    }
    if p["secret"] == tls.SECRET_NUEVO:
        registro["secreto"] = tls.crear_secreto_nuevo()
    registro["parche"] = tls.parchear(p["imagen"], p["secret"])
    r = tls.esperar_en_vigor(lambda e: _coincide(e, p), T_DESPLIEGUE_S)
    registro["despliegue"] = {k: r.get(k) for k in ("ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    registro["pods"] = _pods(r.get("estado") or {})
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"la release nueva de la pasarela no quedó en vigor en "
                           f"{r['tardo_s']} s: {json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = tls.estado()
    c = _coincide(e, p)
    s = tls.secretos(p["secret"]) if p["secret"] == tls.SECRET_NUEVO else {"fog": True}
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and s.get("fog") is True and fondo["presente"],
            "evidencia": {"pasarela": c, "pods": _pods(e), "secretos": s,
                          "fondo": ram.fondo_resumen(fondo), **registro_efecto()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo, devuelve la pasarela a su estado canónico y borra el Secret
    nuevo. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        r = tls.restaurar()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"pasarela devuelta al estado canónico en {r.get('tardo_s')} s" if r.get("cambio")
              else ("pasarela ya canónica" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"PASARELA NO RESTAURADA: {json.dumps(r.get('canonico'))}")
    return "s33: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo, la pasarela canónica y sin el Secret nuevo en ningún
    cluster."""
    a = dem.FONDO.esperar_ausencia()
    e = tls.estado()
    c = tls.en_canonico(e)
    s = tls.secretos(tls.SECRET_NUEVO)
    return {"ok": a["ok"] and c["ok"] and all(v is False for v in s.values()),
            "evidencia": {"fondo": a, "pasarela": c, "pods": _pods(e), "secretos": s,
                          **registro_efecto()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--duracion", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)

    if args.modo == "estado":
        print(json.dumps({"activa": verificar_activa(), "retirada": verificar_retirada()},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if ram.probar(sys.modules[__name__], {}, args.base, args.duracion, "s33") else 1


if __name__ == "__main__":
    sys.exit(main())
