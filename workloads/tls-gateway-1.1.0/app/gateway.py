"""tls-gateway: terminación TLS delante de un servicio HTTP interno.

Acepta conexiones TLS en LISTEN_PORT y reenvía el tráfico ya descifrado, byte a byte, a
UPSTREAM_HOST:UPSTREAM_PORT (no interpreta HTTP). El nombre del upstream se resuelve en cada
conexión. Las sondas de Kubernetes van a HEALTH_PORT (HTTP plano, `/health`).

1.1.0: resumen periódico de la actividad en el log (`STATS_INTERVAL_SECONDS`, 0 = apagado).

Solo biblioteca estándar.
"""

import asyncio
import logging
import os
import signal
import socket
import ssl
import sys
import time

VERSION = "1.1.0"

LISTEN_HOST = os.getenv("LISTEN_HOST", "0.0.0.0")
LISTEN_PORT = int(os.getenv("LISTEN_PORT", "8443"))
HEALTH_PORT = int(os.getenv("HEALTH_PORT", "8090"))
UPSTREAM_HOST = os.getenv("UPSTREAM_HOST", "http-workload-target.p0-app.svc.clusterset.local")
UPSTREAM_PORT = int(os.getenv("UPSTREAM_PORT", "8080"))
CERT_FILE = os.getenv("TLS_CERT_FILE", "/etc/tls-gateway/tls.crt")
KEY_FILE = os.getenv("TLS_KEY_FILE", "/etc/tls-gateway/tls.key")
HANDSHAKE_TIMEOUT_S = float(os.getenv("HANDSHAKE_TIMEOUT_SECONDS", "10"))
CONNECT_TIMEOUT_S = float(os.getenv("UPSTREAM_CONNECT_TIMEOUT_SECONDS", "5"))
STATS_INTERVAL_S = float(os.getenv("STATS_INTERVAL_SECONDS", "60"))
BUFFER = 64 * 1024

log = logging.getLogger("tls-gateway")

stats = {"accepted": 0, "active": 0, "handshake_errors": 0, "upstream_errors": 0,
         "bytes_in": 0, "bytes_out": 0}


# ------------------------------------------------------------------ certificado

def describe_certificate(path: str) -> str:
    """Resumen legible del certificado servido (sujeto, emisor, nombres, caducidad)."""
    try:
        info = ssl._ssl._test_decode_cert(path)  # noqa: SLF001 (CPython, sin dependencias)
    except Exception as exc:  # pragma: no cover - depende del intérprete
        return f"unreadable ({exc!r})"

    def _rdn(seq):
        return ",".join(f"{k}={v}" for rdn in seq for k, v in rdn)

    names = [v for k, v in info.get("subjectAltName", ()) if k == "DNS"]
    return (f"subject={_rdn(info.get('subject', ()))} issuer={_rdn(info.get('issuer', ()))} "
            f"dns_names={','.join(names) or '-'} serial={info.get('serialNumber', '?')} "
            f"not_after={info.get('notAfter', '?')}")


def tls_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(CERT_FILE, KEY_FILE)
    return ctx


# ------------------------------------------------------------------ reenvío

async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, key: str,
                half_close: bool) -> None:
    try:
        while True:
            data = await reader.read(BUFFER)
            if not data:
                break
            stats[key] += len(data)
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError, asyncio.IncompleteReadError):
        pass
    if half_close:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except (ConnectionError, OSError, RuntimeError):
            pass


def _close(writer: asyncio.StreamWriter) -> None:
    try:
        writer.close()
    except Exception:
        pass


async def _proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str) -> None:
    try:
        up_reader, up_writer = await asyncio.wait_for(
            asyncio.open_connection(UPSTREAM_HOST, UPSTREAM_PORT), CONNECT_TIMEOUT_S)
    except (OSError, asyncio.TimeoutError) as exc:
        stats["upstream_errors"] += 1
        log.warning("upstream %s:%d unreachable for %s: %s", UPSTREAM_HOST, UPSTREAM_PORT, peer,
                    exc or type(exc).__name__)
        _close(writer)
        return
    hacia_arriba = asyncio.create_task(_pipe(reader, up_writer, "bytes_in", True))
    hacia_abajo = asyncio.create_task(_pipe(up_reader, writer, "bytes_out", False))
    try:
        # el cliente puede cerrar su lado (EOF) y seguir esperando la respuesta; la conexión
        # termina cuando el upstream deja de enviar
        await hacia_abajo
    finally:
        hacia_arriba.cancel()
        _close(writer)
        _close(up_writer)


async def _first_bytes(loop: asyncio.AbstractEventLoop, conn: socket.socket,
                       timeout: float) -> bytes:
    """Espera a que el cliente envíe algo y lo mira sin consumirlo. b"" = cerró sin enviar nada."""
    listo = loop.create_future()
    loop.add_reader(conn.fileno(), lambda: listo.done() or listo.set_result(None))
    try:
        await asyncio.wait_for(listo, timeout)
    finally:
        loop.remove_reader(conn.fileno())
    try:
        return conn.recv(16, socket.MSG_PEEK)
    except (BlockingIOError, InterruptedError):
        return b"?"
    except OSError:
        return b""


async def _handle(loop: asyncio.AbstractEventLoop, ctx: ssl.SSLContext, conn: socket.socket,
                  addr) -> None:
    peer = f"{addr[0]}:{addr[1]}"
    stats["accepted"] += 1
    stats["active"] += 1
    try:
        try:
            first = await _first_bytes(loop, conn, HANDSHAKE_TIMEOUT_S)
        except asyncio.TimeoutError:
            first = b""
        if not first:
            # conexión abierta y cerrada sin saludo TLS (comprobaciones de puerto, escáneres)
            log.debug("connection from %s closed before the TLS handshake", peer)
            conn.close()
            return
        reader = asyncio.StreamReader(limit=BUFFER)
        protocol = asyncio.StreamReaderProtocol(reader)
        try:
            transport, _ = await loop.connect_accepted_socket(
                lambda: protocol, sock=conn, ssl=ctx, ssl_handshake_timeout=HANDSHAKE_TIMEOUT_S)
        except (ssl.SSLError, ConnectionError, OSError, asyncio.TimeoutError) as exc:
            stats["handshake_errors"] += 1
            if isinstance(exc, ssl.SSLError):
                motivo = str(exc)
            elif isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
                motivo = f"no handshake within {HANDSHAKE_TIMEOUT_S:g}s"
            else:
                motivo = "connection closed by peer during the handshake"
            log.warning("TLS handshake with %s failed: %s", peer, motivo)
            conn.close()
            return
        writer = asyncio.StreamWriter(transport, protocol, reader, loop)
        await _proxy(reader, writer, peer)
    finally:
        stats["active"] -= 1


async def _serve_tls(loop: asyncio.AbstractEventLoop, ctx: ssl.SSLContext,
                     stop: asyncio.Event) -> None:
    lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    lsock.bind((LISTEN_HOST, LISTEN_PORT))
    lsock.listen(512)
    lsock.setblocking(False)
    tasks = set()
    try:
        while not stop.is_set():
            conn, addr = await loop.sock_accept(lsock)
            conn.setblocking(False)
            t = asyncio.create_task(_handle(loop, ctx, conn, addr))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    finally:
        lsock.close()


# ------------------------------------------------------------------ resumen periódico

async def _report_stats() -> None:
    previo = dict(stats)
    while True:
        await asyncio.sleep(STATS_INTERVAL_S)
        delta = {k: stats[k] - previo[k] for k in ("accepted", "handshake_errors",
                                                    "upstream_errors", "bytes_in", "bytes_out")}
        previo = dict(stats)
        log.info("stats last %ds: connections=%d active=%d handshake_errors=%d "
                 "upstream_errors=%d bytes_in=%d bytes_out=%d", STATS_INTERVAL_S,
                 delta["accepted"], stats["active"], delta["handshake_errors"],
                 delta["upstream_errors"], delta["bytes_in"], delta["bytes_out"])


# ------------------------------------------------------------------ salud (HTTP plano)

async def _health(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        line = await asyncio.wait_for(reader.readline(), 5)
        while True:                      # cabeceras
            h = await asyncio.wait_for(reader.readline(), 5)
            if h in (b"\r\n", b"\n", b""):
                break
        path = line.split(b" ")[1] if line.count(b" ") >= 2 else b""
        if path.split(b"?")[0] == b"/health":
            body, status = b'{"status":"ok","service":"tls-gateway"}', b"200 OK"
        else:
            body, status = b'{"detail":"Not Found"}', b"404 Not Found"
        writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Type: application/json\r\n"
                     b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                     b"Connection: close\r\n\r\n" + body)
        await writer.drain()
    except Exception:
        pass
    finally:
        _close(writer)


# ------------------------------------------------------------------ arranque

async def main() -> None:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    ctx = tls_context()
    log.info("tls-gateway %s starting", VERSION)
    log.info("serving certificate %s", describe_certificate(CERT_FILE))
    health = await asyncio.start_server(_health, LISTEN_HOST, HEALTH_PORT)
    tls = asyncio.create_task(_serve_tls(loop, ctx, stop))
    informe = asyncio.create_task(_report_stats()) if STATS_INTERVAL_S > 0 else None
    log.info("listening on %s:%d (TLS) -> %s:%d; health on :%d", LISTEN_HOST, LISTEN_PORT,
             UPSTREAM_HOST, UPSTREAM_PORT, HEALTH_PORT)
    await stop.wait()
    log.info("shutting down")
    tls.cancel()
    if informe is not None:
        informe.cancel()
    health.close()


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stdout, level=os.getenv("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s: %(message)s",
                        datefmt="%Y-%m-%dT%H:%M:%S")
    logging.Formatter.converter = time.gmtime
    asyncio.run(main())
