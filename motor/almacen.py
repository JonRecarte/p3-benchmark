"""Guardado de las campañas: carpetas, ficheros de escritura única, resumen.csv y diario.

Estructura aprobada el 02-12-2026 (CLAUDE.md §9):

    campaigns/<escenario>/
      resumen.csv            1 fila por run × herramienta × instante
      diario.log             todas las campañas del escenario, una tras otra
      run_<nnn>/
        run.json
        averia/              la verdad (la escribe el módulo de la avería + averia.json)
        xk/                  X_k cada 10 s
        <herramienta>/
          herramienta.json, contexto_sistema.md
          <instante>/respuesta.json, transcripcion.jsonl, meta.json
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DIR_CAMPANAS = RAIZ / "campaigns"

PATRON_RUN = re.compile(r"^run_(\d{3,})$")

COLUMNAS_RESUMEN = [
    "lanzamiento", "run", "escenario", "averia_id", "sin_averia", "estado_run",
    "herramienta", "instante", "offset_s", "hora_prevista", "hora_real", "retraso_s",
    "averia_activa", "xk_ref",
    "estado", "validacion_ok",
    "hay_problema", "gravedad", "confianza",
    "cluster", "namespace", "tipo", "nombre",
    "n_comandos_propuestos", "n_pasos",
    "n_comandos", "n_denegados", "duracion_s",
    "tokens_entrada", "tokens_salida", "tokens_cache_creacion", "tokens_cache_lectura",
    "coste_equiv_usd", "uso_5h", "uso_7d",
    "version_herramienta", "modelo",
]


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z") if dt else None


def escribir_json(ruta: Path, obj) -> None:
    """Escritura ÚNICA: si el fichero ya existe, falla (FileExistsError). Nada se reescribe."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=str)
        f.write("\n")


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def huellas(directorio: Path) -> dict:
    """sha256 de cada fichero de una carpeta (sin entrar en subcarpetas)."""
    return {p.name: sha256(p) for p in sorted(directorio.iterdir()) if p.is_file()}


def dir_escenario(nombre: str, base: Path | None = None) -> Path:
    d = (base or DIR_CAMPANAS) / nombre
    d.mkdir(parents=True, exist_ok=True)
    return d


def nuevo_run(dir_esc: Path) -> Path:
    """Crea run_<n+1>. La numeración sigue aunque sea otra campaña del mismo escenario."""
    while True:
        usados = [int(m.group(1)) for p in dir_esc.iterdir()
                  if p.is_dir() and (m := PATRON_RUN.match(p.name))]
        ruta = dir_esc / f"run_{max(usados, default=0) + 1:03d}"
        try:
            ruta.mkdir()            # atómico: si otro proceso lo creó, se prueba el siguiente
            return ruta
        except FileExistsError:
            continue


def anadir_resumen(ruta_csv: Path, filas: list[dict]) -> None:
    """Añade filas a resumen.csv (solo añade; escribe la cabecera si el fichero es nuevo)."""
    if not filas:
        return
    nuevo = not ruta_csv.exists()
    with open(ruta_csv, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNAS_RESUMEN, extrasaction="ignore")
        if nuevo:
            w.writeheader()
        for fila in filas:
            w.writerow({k: ("" if v is None else v) for k, v in fila.items()})


class Diario:
    """Cada línea va a la salida estándar y, añadida, a diario.log del escenario."""

    def __init__(self, ruta: Path):
        self.ruta = ruta

    def log(self, msg: str) -> None:
        linea = f"[{ahora():%Y-%m-%d %H:%M:%S}Z] {msg}"
        print(linea, flush=True)
        try:
            with open(self.ruta, "a", encoding="utf-8") as f:
                f.write(linea + "\n")
        except OSError:
            pass


def escribir_aparte(ruta: Path, texto: str) -> None:
    """Escribe un fichero de texto de forma atómica (para BLOQUEADO y el cerrojo)."""
    tmp = ruta.with_suffix(ruta.suffix + f".tmp{os.getpid()}")
    tmp.write_text(texto, encoding="utf-8")
    os.replace(tmp, ruta)
