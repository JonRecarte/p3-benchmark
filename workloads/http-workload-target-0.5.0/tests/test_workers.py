"""Pruebas de la admisión de workers de la 0.4.0 (`app/workers.py`; no tocan el testbed).

    python3 workloads/http-workload-target-0.4.0/tests/test_workers.py

`fastapi` no está instalado en management: se sustituye su `HTTPException` por una clase mínima.
"""

import sys

sys.dont_write_bytecode = True       # nada de __pycache__ en app/ (va a la imagen)

import asyncio
import importlib.util
import sys
import types
import unittest
from pathlib import Path


class HTTPException(Exception):
    def __init__(self, status_code, detail=None):
        super().__init__(status_code, detail)
        self.status_code, self.detail = status_code, detail


if "fastapi" not in sys.modules:
    sys.modules["fastapi"] = types.SimpleNamespace(HTTPException=HTTPException)
HTTPExc = sys.modules["fastapi"].HTTPException

_P = Path(__file__).resolve().parents[1] / "app" / "workers.py"
_spec = importlib.util.spec_from_file_location("workers_040", _P)
wk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wk)


def run(coro):
    return asyncio.run(coro)


class Libre(unittest.TestCase):
    def test_sin_retener_admite_al_momento(self):
        async def f():
            w = wk.Workers(wait_timeout_s=0.2)
            await asyncio.wait_for(w.admit(), 0.05)
            return w.state()
        s = run(f())
        self.assertIsNone(s["scope"])
        self.assertEqual((s["waiting"], s["timeouts"], s["held_slots"]), (0, 0, 0))

    def test_ambito_desconocido(self):
        async def f():
            w = wk.Workers()
            await w.hold("todo", 10, asyncio.Semaphore(2), 2, {"in_use": 0})
        with self.assertRaises(ValueError):
            run(f())


class Datos(unittest.TestCase):
    def test_retener_datos_espera_y_da_503(self):
        async def f():
            w = wk.Workers(wait_timeout_s=0.2)
            await w.hold("data", 60, asyncio.Semaphore(2), 2, {"in_use": 0})
            t = asyncio.create_task(w.admit())
            await asyncio.sleep(0.05)
            esperando = w.state()["waiting"]
            try:
                await t
            except HTTPExc as e:
                codigo = e.status_code
            await w.release()
            return esperando, codigo, w.state()
        esperando, codigo, s = run(f())
        self.assertEqual(esperando, 1)
        self.assertEqual(codigo, 503)
        self.assertEqual(s["timeouts"], 1)
        self.assertIsNone(s["scope"])

    def test_soltar_deja_pasar_a_los_que_esperan(self):
        async def f():
            w = wk.Workers(wait_timeout_s=5)
            await w.hold("data", 60, asyncio.Semaphore(2), 2, {"in_use": 0})
            ts = [asyncio.create_task(w.admit()) for _ in range(3)]
            await asyncio.sleep(0.05)
            await w.release()
            await asyncio.wait_for(asyncio.gather(*ts), 1)
            await asyncio.wait_for(w.admit(), 0.05)          # y ya no retiene
            return w.state()
        s = run(f())
        self.assertEqual((s["waiting"], s["timeouts"]), (0, 0))

    def test_ttl_suelta_solo(self):
        async def f():
            w = wk.Workers(wait_timeout_s=5)
            await w.hold("data", 0.2, asyncio.Semaphore(2), 2, {"in_use": 0})
            antes = w.state()
            await asyncio.wait_for(w.admit(), 1)
            await asyncio.sleep(0.05)
            return antes, w.state()
        antes, despues = run(f())
        self.assertEqual(antes["scope"], "data")
        self.assertGreater(antes["ttl_remaining_s"], 0)
        self.assertIsNone(despues["scope"])
        self.assertIsNone(despues["ttl_remaining_s"])


class Almacen(unittest.TestCase):
    def test_retener_almacen_toma_todas_las_conexiones_y_las_devuelve(self):
        async def f():
            sem, st = asyncio.Semaphore(8), {"in_use": 0}
            w = wk.Workers()
            await w.hold("store", 60, sem, 8, st)
            await asyncio.sleep(0.05)
            durante = (w.state()["held_slots"], st["in_use"], sem.locked())
            try:
                await asyncio.wait_for(sem.acquire(), 0.1)
                otro = True
            except asyncio.TimeoutError:
                otro = False
            await asyncio.wait_for(w.admit(), 0.05)            # POST /data sin "store": libre
            await w.release()
            despues = (w.state()["held_slots"], st["in_use"], sem.locked())
            await asyncio.wait_for(sem.acquire(), 0.1)
            return durante, otro, despues
        durante, otro, despues = run(f())
        self.assertEqual(durante, (8, 8, True))
        self.assertFalse(otro)
        self.assertEqual(despues, (0, 0, False))

    def test_espera_a_que_se_libere_una_conexion_ocupada(self):
        async def f():
            sem, st = asyncio.Semaphore(2), {"in_use": 0}
            await sem.acquire()                                # una escritura en curso
            w = wk.Workers()
            await w.hold("store", 60, sem, 2, st)
            await asyncio.sleep(0.05)
            parcial = w.state()["held_slots"]
            sem.release()                                      # termina la escritura
            await asyncio.sleep(0.05)
            total = w.state()["held_slots"]
            await w.release()
            return parcial, total, sem.locked()
        self.assertEqual(run(f()), (1, 2, False))

    def test_soltar_antes_de_tomarlas_todas_no_deja_nada_retenido(self):
        async def f():
            sem, st = asyncio.Semaphore(2), {"in_use": 0}
            await sem.acquire()
            await sem.acquire()                                # todas ocupadas por escrituras
            w = wk.Workers()
            await w.hold("store", 60, sem, 2, st)
            await asyncio.sleep(0.05)
            await w.release()
            sem.release()
            sem.release()
            await asyncio.sleep(0.05)
            return w.state()["held_slots"], st["in_use"], sem.locked()
        self.assertEqual(run(f()), (0, 0, False))

    def test_cambiar_de_ambito_suelta_el_anterior(self):
        async def f():
            sem, st = asyncio.Semaphore(4), {"in_use": 0}
            w = wk.Workers(wait_timeout_s=0.1)
            await w.hold("store", 60, sem, 4, st)
            await asyncio.sleep(0.05)
            await w.hold("data", 60, sem, 4, st)
            s = (w.state()["scope"], w.state()["held_slots"], st["in_use"], sem.locked())
            await w.release()
            return s
        self.assertEqual(run(f()), ("data", 0, 0, False))


if __name__ == "__main__":
    unittest.main()
