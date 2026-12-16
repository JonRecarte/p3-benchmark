"""Pruebas de la validación de fuentes de la 0.5.0 (`app/sources.py`; no tocan el testbed).

    python3 workloads/http-workload-target-0.5.0/tests/test_sources.py

Un registro falso con asyncio en 127.0.0.1 que puede contestar, colgarse o cerrar.
`fastapi` no está instalado en management: se sustituye su `HTTPException` por una clase mínima.
"""

import sys

sys.dont_write_bytecode = True       # nada de __pycache__ en app/ (va a la imagen)

import asyncio
import importlib.util
import json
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

_P = Path(__file__).resolve().parents[1] / "app" / "sources.py"
_spec = importlib.util.spec_from_file_location("sources_050", _P)
src = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(src)


class RegistroFalso:
    """modo: «ok», «colgado» (acepta y no contesta), «500», o un conjunto de fuentes conocidas."""

    def __init__(self, modo="ok", conocidas=None, retardo=0.0, partido=False):
        self.modo, self.conocidas, self.retardo, self.partido = modo, conocidas, retardo, partido
        self.peticiones = []

    async def _h(self, reader, writer):
        line = await reader.readline()
        while (await reader.readline()) not in (b"\r\n", b""):
            pass
        self.peticiones.append(line.decode())
        if self.modo == "colgado":
            await asyncio.sleep(3600)
        if self.retardo:
            await asyncio.sleep(self.retardo)
        sid = line.split(b" ")[1].decode().rsplit("/", 1)[-1]
        if self.modo == "500":
            st, body = 500, {"detail": "boom"}
        elif self.conocidas is not None and sid not in self.conocidas:
            st, body = 404, {"detail": "unknown source"}
        else:
            st, body = 200, {"source_id": sid, "status": "active"}
        data = json.dumps(body).encode()
        cab = f"HTTP/1.1 {st} X\r\nContent-Length: {len(data)}\r\n\r\n".encode()
        if self.partido:              # cabeceras y cuerpo en envíos separados (como http.server)
            writer.write(cab)
            await writer.drain()
            await asyncio.sleep(0.05)
            writer.write(data)
        else:
            writer.write(cab + data)
        await writer.drain()
        writer.close()

    async def __aenter__(self):
        self.srv = await asyncio.start_server(self._h, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.srv.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *a):
        self.srv.close()


def run(coro):
    return asyncio.run(coro)


class Fuentes(unittest.TestCase):
    def test_sin_url_no_valida(self):
        async def go():
            s = src.Sources(url="")
            await s.check("cualquiera")
            return s.state()
        st = run(go())
        self.assertFalse(st["enabled"])
        self.assertEqual(st["lookups"], 0)

    def test_sin_source_id_no_consulta(self):
        async def go():
            async with RegistroFalso() as r:
                s = src.Sources(url=r.url)
                await s.check(None)
                return r.peticiones
        self.assertEqual(run(go()), [])

    def test_activa_y_cacheada(self):
        async def go():
            async with RegistroFalso() as r:
                s = src.Sources(url=r.url, cache_s=30)
                for _ in range(20):
                    await s.check("ingest-gw-01")
                return r.peticiones, s.state()
        pet, st = run(go())
        self.assertEqual(len(pet), 1)
        self.assertIn("GET /v1/sources/ingest-gw-01 HTTP/1.1", pet[0])
        self.assertEqual((st["lookups"], st["failures"], st["cached"]), (1, 0, 1))

    def test_cuerpo_en_otro_envio(self):
        """Medido en local (10-12-2026): http.server envía las cabeceras y el cuerpo por separado."""
        async def go():
            async with RegistroFalso(partido=True) as r:
                s = src.Sources(url=r.url)
                for sid in ("a", "b", "c"):
                    await s.check(sid)
                return s.state()
        st = run(go())
        self.assertEqual((st["lookups"], st["rejected"], st["failures"]), (3, 0, 0))

    def test_cache_caduca(self):
        async def go():
            async with RegistroFalso() as r:
                s = src.Sources(url=r.url, cache_s=0.2)
                await s.check("a")
                await asyncio.sleep(0.3)
                await s.check("a")
                return len(r.peticiones)
        self.assertEqual(run(go()), 2)

    def test_una_consulta_por_fuente_a_la_vez(self):
        async def go():
            async with RegistroFalso(retardo=0.3) as r:
                s = src.Sources(url=r.url)
                await asyncio.gather(*(s.check("a") for _ in range(50)), s.check("b"))
                return len(r.peticiones)
        self.assertEqual(run(go()), 2)

    def test_registro_colgado_da_503_al_vencer_el_plazo(self):
        async def go():
            async with RegistroFalso("colgado") as r:
                s = src.Sources(url=r.url, timeout_s=0.3)
                t0 = asyncio.get_running_loop().time()
                res = await asyncio.gather(*(s.check("a") for _ in range(10)), return_exceptions=True)
                return res, asyncio.get_running_loop().time() - t0, s.state()
        res, dt, st = run(go())
        self.assertTrue(all(isinstance(e, HTTPExc) and e.status_code == 503 for e in res))
        self.assertEqual(res[0].detail, "source registry unavailable")
        self.assertGreaterEqual(dt, 0.29)
        self.assertLess(dt, 1.0)
        self.assertEqual((st["lookups"], st["failures"]), (1, 1))
        self.assertIn("timed out", st["last_error"])

    def test_fallo_no_se_cachea(self):
        async def go():
            async with RegistroFalso("500") as r:
                s = src.Sources(url=r.url)
                for _ in range(3):
                    with self.assertRaises(HTTPExc):
                        await s.check("a")
                r.modo = "ok"
                await s.check("a")
                return len(r.peticiones), s.state()
        n, st = run(go())
        self.assertEqual((n, st["failures"]), (4, 3))

    def test_registro_caido_da_503(self):
        async def go():
            s = src.Sources(url="http://127.0.0.1:9", timeout_s=1)      # nada escucha
            with self.assertRaises(HTTPExc) as cm:
                await s.check("a")
            return cm.exception.status_code
        self.assertEqual(run(go()), 503)

    def test_fuente_desconocida_da_403(self):
        async def go():
            async with RegistroFalso(conocidas={"buena"}) as r:
                s = src.Sources(url=r.url)
                await s.check("buena")
                with self.assertRaises(HTTPExc) as cm:
                    await s.check("mala")
                return cm.exception.status_code, s.state()["rejected"]
        self.assertEqual(run(go()), (403, 1))

    def test_aviso_en_el_log_acotado(self):
        async def go():
            async with RegistroFalso("500") as r:
                s = src.Sources(url=r.url)
                with self.assertLogs("uvicorn.error", "WARNING") as cm:
                    for _ in range(5):
                        try:
                            await s.check("a")
                        except HTTPExc:
                            pass
                return cm.output
        out = run(go())
        self.assertEqual(len(out), 1)
        self.assertIn("source registry lookup for 'a' failed: registry answered HTTP 500", out[0])


if __name__ == "__main__":
    unittest.main()
