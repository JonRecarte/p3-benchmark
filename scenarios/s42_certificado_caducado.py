#!/usr/bin/env python3
"""
Avería 42 (fase A) · Dependencias externas y certificados · Certificado caducado.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ALERT_ONLY. Fuentes: Ghosh22; Mutiny24.
Requisito del Excel: «Requiere TLS entre client y target».

QUÉ INYECTA (decidido por el autor el 10-12-2026, «recarga en caliente»; CLAUDE.md §7.1,
averías 40–42)
  Montaje permanente (no lo hace esta avería): la pasarela TLS canónica 1.2.0 en fog (la de la
  avería 33), que vuelve a cargar su certificado cuando cambian los ficheros del Secret montado
  (cada 10 s), y el client de edge entrando por ella en HTTPS, validando con la CA propia.
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (como 26–33).
  2. AVERÍA: el Secret canónico `tls-gateway-cert` pasa a guardar un certificado CADUCADO:
     el mismo sujeto, los mismos nombres, la misma clave y la misma CA que el canónico, válido
     durante un año que terminó hace `caducado_hace_s` (`_tls.crear_certificado_caducado()`).
     Se aplica en fog, cloud y edge; el kubelet de fog lo propaga al volumen del pod (hasta
     ~1 min) y la pasarela lo recarga sola. No cambia ningún Deployment ni hay pods nuevos.
  Efecto esperado (inferencia hasta probarla): el client de edge al 0 % con `connection_error`
  (certificado caducado), la sonda TLS de cloudprober al 0 %; la sonda HTTP de siempre, el
  fondo y el client de cloud, intactos. El arreglo (un certificado vigente) no está en el
  catálogo del orquestador: ALERT_ONLY.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve a poner el certificado
canónico en el Secret (si no lo tiene) y espera a que la pasarela lo sirva.

PRESENTE = el Secret canónico de fog guarda un certificado caducado Y la pasarela sirve un
certificado caducado (leído con un apretón de manos TLS desde management, por el nombre
multicluster) Y la demanda de fondo envía. La sonda TLS y el client de edge, como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s42_certificado_caducado.py estado
  python3 scenarios/s42_certificado_caducado.py probar --base 60 --duracion 300
  python3 scenarios/s42_certificado_caducado.py revert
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

AVERIA_ID = 42
NOMBRE = "Certificado caducado"
GRUPO = "Dependencias externas y certificados"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ALERT_ONLY"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = tls.DEPLOYMENT
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
T_RECARGA_S = 240              # propagación del kubelet (≤ ~1 min) + recarga de la pasarela (10 s)

PARAMS_POR_DEFECTO = {
    "caducado_hace_s": 600,    # fin de la validez antes de inyectar (antes de la guardia)
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s42")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    if not 0 < float(p["caducado_hace_s"]) <= 30 * 86400:
        raise ValueError("caducado_hace_s fuera de rango (0, 30 días]")
    return p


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
            "fondo": ram.lanzar_fondo("s42", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    if not tls.en_canonico(tls.estado())["ok"]:
        raise RuntimeError("la pasarela no está en su estado canónico antes de inyectar")
    cert = tls.certificado_canonico()
    if not cert["ok"]:
        raise RuntimeError(f"la pasarela no sirve el certificado canónico antes de inyectar: "
                           f"{json.dumps(cert, default=str)[:400]}")
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": registro_efecto(), "fondo": ram.fondo_resumen(fondo),
        "certificado_antes": cert["pasarela"], "t_inject": dem.ahora_iso(),
    }
    caducado = tls.crear_certificado_caducado(float(p["caducado_hace_s"]))
    registro["certificado"] = caducado
    registro["secreto"] = tls.aplicar_secreto_canonico(tls.CERT_CADUCADO)
    r = tls.esperar_servido(caducado["huella"], T_RECARGA_S)
    registro["recarga"] = r
    e = tls.estado()
    registro["pods"] = _pods(e)
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"la pasarela no sirvió el certificado caducado en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('servido'), default=str)[:300]}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    sec = tls.certificados_en_secreto()
    srv = tls.certificado_servido()
    fondo = dem.FONDO.presencia()
    en_secreto = (sec.get("fog") or {}).get("caducado") is True
    servido = srv.get("ok") is True and srv.get("caducado") is True
    return {"ok": en_secreto and servido and fondo["presente"],
            "evidencia": {"secretos": sec, "servido": srv, "pods": _pods(tls.estado()),
                          "fondo": ram.fondo_resumen(fondo), **registro_efecto()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y vuelve a poner el certificado canónico. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        r = tls.restaurar_certificado(T_RECARGA_S)
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"certificado canónico repuesto y servido en {r.get('tardo_s')} s" if r.get("cambio")
              else ("certificado ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"CERTIFICADO NO RESTAURADO: "
                      f"{json.dumps(r.get('canonico') or r.get('error'), default=str)[:400]}")
    return "s42: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo, el certificado canónico en el Secret de los tres clusters
    y servido por la pasarela, y la pasarela canónica."""
    a = dem.FONDO.esperar_ausencia()
    cert = tls.certificado_canonico()
    e = tls.estado()
    c = tls.en_canonico(e)
    return {"ok": a["ok"] and cert["ok"] and c["ok"],
            "evidencia": {"fondo": a, "certificado": cert, "pasarela": c, "pods": _pods(e),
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
    return 0 if ram.probar(sys.modules[__name__], {}, args.base, args.duracion, "s42") else 1


if __name__ == "__main__":
    sys.exit(main())
