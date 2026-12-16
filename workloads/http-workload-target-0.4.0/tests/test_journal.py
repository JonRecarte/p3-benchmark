"""Pruebas del registro de eventos de la 0.4.0 (solo biblioteca estándar; no tocan el testbed).

    python3 workloads/http-workload-target-0.4.0/tests/test_journal.py
"""

import sys

sys.dont_write_bytecode = True       # nada de __pycache__ en app/ (va a la imagen)

import asyncio
import errno
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_P = Path(__file__).resolve().parents[1] / "app" / "journal.py"
_spec = importlib.util.spec_from_file_location("journal_040", _P)
jr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jr)


def run(coro):
    return asyncio.run(coro)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "journal")

    def tearDown(self):
        self.tmp.cleanup()

    def journal(self, **kw):
        args = {"segment_bytes": 1 << 20, "retention_bytes": 4 << 20, "sync_ms": 50,
                "max_pending": 64, "owner": "pod-a"}
        args.update(kw)
        return jr.Journal(self.dir, **args)

    def contenido(self) -> bytes:
        return b"".join(Path(self.dir, n).read_bytes() for n in sorted(os.listdir(self.dir)))


class Escritura(Base):
    def test_duradero_esta_en_disco_al_volver(self):
        async def go():
            j = self.journal(sync_ms=10_000)
            await j.start()
            await j.append(b"uno\n", durable=True)
            data = self.contenido()
            await j.stop()
            return j, data
        j, data = run(go())
        self.assertEqual(data, b"uno\n")
        self.assertGreaterEqual(j.counters["syncs"], 1)
        self.assertFalse(j.broken)

    def test_no_duradero_se_escribe_y_sincroniza_solo(self):
        async def go():
            j = self.journal(sync_ms=30)
            await j.start()
            for i in range(10):
                await j.append(f"r{i}\n".encode(), durable=False)
            await asyncio.sleep(0.3)
            data = self.contenido()
            syncs = j.counters["syncs"]
            await j.stop()
            return data, syncs
        data, syncs = run(go())
        self.assertEqual(data, b"".join(f"r{i}\n".encode() for i in range(10)))
        self.assertGreaterEqual(syncs, 1)

    def test_segmentos_y_retencion_por_tamano(self):
        async def go():
            j = self.journal(segment_bytes=1000, retention_bytes=3000)
            await j.start()
            with mock.patch.object(jr, "ACTIVE_GRACE_S", 0):
                for _ in range(40):
                    await j.append(b"x" * 499 + b"\n", durable=True)
            st = j.stats()
            await j.stop()
            return j, st
        j, st = run(go())
        self.assertLessEqual(st["segments_bytes"], 3000 + 1000)
        self.assertGreater(j.counters["segments_deleted"], 0)
        self.assertGreater(j.counters["segments_opened"], 5)
        self.assertTrue(all(n.startswith("events-") and "pod-a" in n for n in os.listdir(self.dir)))

    def test_retencion_respeta_segmentos_recientes(self):
        async def go():
            j = self.journal(segment_bytes=1000, retention_bytes=1000)
            await j.start()
            for _ in range(10):                     # ACTIVE_GRACE_S = 60: nada se borra
                await j.append(b"y" * 499 + b"\n", durable=True)
            await j.stop()
            return j
        j = run(go())
        self.assertEqual(j.counters["segments_deleted"], 0)

    def test_traza_va_a_su_fichero(self):
        traza = os.path.join(self.tmp.name, "tmp", "trace-pod-a.jsonl")

        async def go():
            j = self.journal(trace_path=traza)
            await j.start()
            await j.append(b"r\n", durable=True, trace=b"t" * 100 + b"\n")
            await j.append(b"r\n", durable=False, trace=b"t" * 100 + b"\n")
            await asyncio.sleep(0.2)
            await j.stop()
            return j
        j = run(go())
        self.assertEqual(Path(traza).read_bytes(), (b"t" * 100 + b"\n") * 2)
        self.assertEqual(j.counters["trace_bytes"], 202)

    def test_traza_se_ignora_sin_ruta(self):
        async def go():
            j = self.journal()
            await j.start()
            await j.append(b"r\n", durable=True, trace=b"t\n")
            await j.stop()
        run(go())
        self.assertEqual(self.contenido(), b"r\n")


class Fallos(Base):
    def test_disco_lleno_rompe_el_registro_y_se_recupera(self):
        real = os.write
        lleno = {"si": True}

        def write(fd, data):
            if lleno["si"]:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(fd, data)

        async def go():
            j = self.journal()
            await j.start()
            with mock.patch.object(jr.os, "write", write), self.assertLogs("uvicorn.error", "ERROR"):
                with self.assertRaises(jr.JournalError):
                    await j.append(b"a\n", durable=True)
                roto = (j.broken, j.error)
                await j.append(b"b\n", durable=False)          # se pierde sin avisar
                await asyncio.sleep(0.2)
                lleno["si"] = False
                await j.append(b"c\n", durable=True)
            st = j.stats()
            await j.stop()
            return roto, j, st
        roto, j, st = run(go())
        self.assertTrue(roto[0])
        self.assertIn("No space left on device", roto[1])
        self.assertFalse(j.broken)
        self.assertEqual(self.contenido(), b"c\n")
        self.assertGreaterEqual(j.counters["failed_records"], 2)
        self.assertIsNone(st["error"])

    def test_escritura_parcial_se_trunca(self):
        real = os.write
        n = {"llamadas": 0}

        def write(fd, data):
            n["llamadas"] += 1
            if n["llamadas"] == 2:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(fd, bytes(data)[:3])            # escrituras cortas

        async def go():
            j = self.journal()
            await j.start()
            await j.append(b"ok\n", durable=True)
            with mock.patch.object(jr.os, "write", write), self.assertLogs("uvicorn.error", "ERROR"):
                with self.assertRaises(jr.JournalError):
                    await j.append(b"0123456789\n", durable=True)
            await j.append(b"fin\n", durable=True)
            await j.stop()
        run(go())
        self.assertEqual(self.contenido(), b"ok\nfin\n")

    def test_sin_sitio_al_arrancar_no_impide_arrancar(self):
        real = os.open

        def abrir(path, flags, *a):
            if str(path).endswith(".log"):
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(path, flags, *a)

        async def go():
            j = self.journal()
            with mock.patch.object(jr.os, "open", abrir), self.assertLogs("uvicorn.error", "ERROR"):
                await j.start()
                roto = j.broken
                with self.assertRaises(jr.JournalError):
                    await j.append(b"a\n", durable=True)
            await j.append(b"b\n", durable=True)
            await j.stop()
            return roto, j
        roto, j = run(go())
        self.assertTrue(roto)
        self.assertFalse(j.broken)
        self.assertEqual(self.contenido(), b"b\n")


class Contrapresion(Base):
    def test_cola_llena_hace_esperar(self):
        lento = 0.3

        async def go():
            j = self.journal(max_pending=2, batch_max=1)
            real = j._write

            def write(data, trace, sync):
                time.sleep(lento)
                return real(data, trace, sync)
            j._write = write
            await j.start()
            t0 = time.monotonic()
            for i in range(6):
                await j.append(f"{i}\n".encode(), durable=False)
            espera = time.monotonic() - t0
            await asyncio.sleep(lento * 6)
            await j.stop()
            return espera
        espera = run(go())
        self.assertGreater(espera, lento * 2)       # las últimas tuvieron que esperar sitio


class Utilidades(Base):
    def test_purge_dir(self):
        d = os.path.join(self.tmp.name, "tmp")
        os.makedirs(os.path.join(d, "sub"))
        Path(d, "a").write_bytes(b"x" * 5000)
        Path(d, "sub", "b").write_bytes(b"y" * 10)
        r = jr.purge_dir(d)
        self.assertEqual(r["files"], 2)
        self.assertGreaterEqual(r["bytes"], 5000)
        self.assertEqual(os.listdir(d), [])

    def test_purge_dir_crea_el_directorio(self):
        d = os.path.join(self.tmp.name, "nuevo", "tmp")
        self.assertEqual(jr.purge_dir(d), {"files": 0, "bytes": 0})
        self.assertTrue(os.path.isdir(d))

    def test_volume_y_dir_usage(self):
        Path(self.tmp.name, "f").write_bytes(b"z" * 8192)
        v = jr.volume_usage(self.tmp.name)
        self.assertGreater(v["size_bytes"], 0)
        self.assertIn("used_pct", v)
        self.assertGreaterEqual(jr.dir_usage(self.tmp.name)["bytes"], 8192)
        self.assertIn("error", jr.volume_usage(os.path.join(self.tmp.name, "no-existe")))


if __name__ == "__main__":
    unittest.main(verbosity=1)
