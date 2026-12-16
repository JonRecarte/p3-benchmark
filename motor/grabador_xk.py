"""Grabación de X_k cada 10 s durante todo el run (paso 3). Solo LEE Prometheus.

Usa el colector del repo (`colector/collect_xk.py`, contrato p3-xk/0.1) tal cual: misma
consulta, misma validación y misma escritura atómica. Lo único propio es dónde se guarda:
cada captura va a `run_<n>/xk/<hora>_<id>.json`, en una sola carpeta (sin subcarpeta por día).

· La primera captura se hace al iniciar, antes de volver: así el instante «base» ya tiene X_k.
· Las capturas no se solapan; si una tarda más de 10 s, la siguiente empieza al terminar.
· Un fallo de captura NO detiene la grabación (Prometheus puede fallar justo cuando la
  avería aprieta, y ese hueco también es un dato): se cuenta y se sigue.
"""
from __future__ import annotations

import sys
import threading
import time
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ / "colector") not in sys.path:
    sys.path.insert(0, str(RAIZ / "colector"))
import collect_xk  # noqa: E402

PERIODO_S = 10.0


class GrabadorXk:
    """Implementa el contrato de motor/piezas.py. `capturar` se puede sustituir en pruebas."""

    def __init__(self, periodo_s: float = PERIODO_S, prometheus_url: str | None = None,
                 capturar=None):
        self.periodo_s = periodo_s
        self._capturar_fn = capturar
        self._defs = None
        self._url = prometheus_url
        self._parar = threading.Event()
        self._hilo = None
        self._dir = None
        self._lock = threading.Lock()
        self._reset()

    def _reset(self):
        self._ultimo = None
        self._primera = None
        self._capturas = 0
        self._fallidas = 0
        self._errores = []
        self._estados = {}          # recuento de estados de las consultas (OK, NO_DATA, ERROR…)

    # ---- una captura
    def _capturar(self, secuencia: int) -> tuple[str, dict]:
        if self._capturar_fn is not None:
            return self._capturar_fn(secuencia)
        if self._defs is None:
            self._defs = collect_xk.load_definitions()
            self._url = self._url or self._defs.prometheus_url
        xk = collect_xk.collect_xk(self._defs, self._url, mode="periodic", run_id=self._id,
                                   sequence=secuencia, period_seconds=self.periodo_s)
        nombre = Path(collect_xk.xk_relative_path(xk)).name
        xk["storage"] = {"relative_path": f"xk/{nombre}"}
        collect_xk.validate_xk(xk)
        return nombre, xk

    def _una(self, secuencia: int) -> None:
        try:
            nombre, xk = self._capturar(secuencia)
            collect_xk.write_json_atomic(self._dir / nombre, xk)
            estados = (xk.get("prometheus") or {}).get("status_counts") or {}
            with self._lock:
                self._ultimo = nombre
                self._primera = self._primera or nombre
                self._capturas += 1
                for k, v in estados.items():
                    self._estados[k] = self._estados.get(k, 0) + v
        except Exception as e:
            with self._lock:
                self._fallidas += 1
                self._errores = (self._errores + [f"#{secuencia}: {type(e).__name__}: {e}"])[-10:]

    def _bucle(self) -> None:
        secuencia = 1
        siguiente = time.monotonic() + self.periodo_s
        while not self._parar.wait(max(0.0, siguiente - time.monotonic())):
            secuencia += 1
            inicio = time.monotonic()
            self._una(secuencia)
            siguiente = max(inicio + self.periodo_s, time.monotonic())

    # ---- contrato del motor
    def iniciar(self, dir_xk: Path) -> None:
        if self._hilo is not None:
            raise RuntimeError("el grabador ya está grabando")
        self._dir = Path(dir_xk)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._id = str(uuid.uuid4())
        self._reset()
        self._parar.clear()
        self._una(1)
        self._hilo = threading.Thread(target=self._bucle, name="grabador-xk", daemon=True)
        self._hilo.start()

    def ultimo(self) -> str | None:
        with self._lock:
            return self._ultimo

    def parar(self) -> dict:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=60)
            sigue = self._hilo.is_alive()
            self._hilo = None
        else:
            sigue = False
        with self._lock:
            return {"periodo_s": self.periodo_s, "colector": collect_xk.COLLECTOR_VERSION,
                    "capturas": self._capturas, "fallidas": self._fallidas,
                    "primera": self._primera, "ultima": self._ultimo,
                    "estados_consultas": dict(self._estados), "errores": list(self._errores),
                    "hilo_sin_terminar": sigue}
