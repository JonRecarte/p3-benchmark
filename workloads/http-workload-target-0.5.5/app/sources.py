"""Source validation against the source registry (`SOURCE_REGISTRY_URL`).

The source registry is run by another team: it says whether a data source (an ingest gateway or
a client) is registered and active (`GET /v1/sources/<source_id>`). Every `POST /data` with a
`source_id` is validated before it is accepted:

  · Answers are cached for `SOURCE_REGISTRY_CACHE_SECONDS` per source.
  · One lookup per source at a time: the other requests of that source wait for it.
  · If the registry cannot be reached, does not answer within `SOURCE_REGISTRY_TIMEOUT_SECONDS`
    or answers with an error, the event cannot be validated and the request gets 503
    ("source registry unavailable"): unvalidated events are never accepted. Failures are not
    cached, so the next request tries again.
  · A source the registry does not know, or not active, gets 403 ("unknown source").
  · Without `SOURCE_REGISTRY_URL` the validation is off.

`/health` and `/ready` do not depend on the registry.
"""
import asyncio
import json
import logging
import os
import time
from typing import Optional
from urllib.parse import quote, urlsplit

from fastapi import HTTPException

REGISTRY_URL = os.getenv("SOURCE_REGISTRY_URL", "")
CACHE_S = float(os.getenv("SOURCE_REGISTRY_CACHE_SECONDS", "20"))
TIMEOUT_S = float(os.getenv("SOURCE_REGISTRY_TIMEOUT_SECONDS", "2"))
WARN_EVERY_S = 10.0
MAX_ENTRIES = 10000
_MAX_RESPONSE = 64 * 1024

log = logging.getLogger("uvicorn.error")


class RegistryError(Exception):
    pass


class Sources:
    def __init__(self, url: str = REGISTRY_URL, cache_s: float = CACHE_S,
                 timeout_s: float = TIMEOUT_S):
        self.url = url.rstrip("/")
        self.cache_s = cache_s
        self.timeout_s = timeout_s
        u = urlsplit(self.url) if self.url else None
        self._host = u.hostname if u else None
        self._port = (u.port or 80) if u else None
        self._base = (u.path.rstrip("/") if u else "")
        self._cache: dict[str, tuple[float, bool]] = {}      # source -> (expires, active)
        self._inflight: dict[str, asyncio.Future] = {}
        self.lookups = 0
        self.failures = 0
        self.rejected = 0
        self.last_error: Optional[str] = None
        self.last_ok: Optional[float] = None
        self._warned_at = 0.0
        self._failed_since_warn = 0

    @property
    def enabled(self) -> bool:
        return bool(self._host)

    # ---------------------------------------------------------------- request path

    async def check(self, source_id: Optional[str]) -> None:
        """Called by `POST /data`. Raises 503 if the source cannot be validated, 403 if unknown."""
        if not self.enabled or source_id is None:
            return
        hit = self._cache.get(source_id)
        now = time.monotonic()
        if hit is not None and hit[0] > now:
            active = hit[1]
        else:
            fut = self._inflight.get(source_id)
            if fut is None:
                fut = asyncio.get_running_loop().create_future()
                self._inflight[source_id] = fut
                asyncio.ensure_future(self._resolve(source_id, fut))
            try:
                active = await asyncio.shield(fut)
            except RegistryError:
                raise HTTPException(status_code=503, detail="source registry unavailable")
        if not active:
            self.rejected += 1
            raise HTTPException(status_code=403, detail="unknown source")

    async def _resolve(self, source_id: str, fut: asyncio.Future) -> None:
        self.lookups += 1
        try:
            active = await asyncio.wait_for(self._lookup(source_id), self.timeout_s)
        except Exception as exc:  # noqa: BLE001 — any failure means "cannot validate"
            self.failures += 1
            reason = (f"timed out after {self.timeout_s:g}s"
                      if isinstance(exc, (asyncio.TimeoutError, TimeoutError))
                      else (str(exc) or type(exc).__name__))
            self.last_error = reason
            self._warn(source_id, reason)
            if not fut.done():
                fut.set_exception(RegistryError(reason))
                fut.exception()           # mark retrieved: nobody may be waiting
        else:
            self.last_ok = time.time()
            if len(self._cache) >= MAX_ENTRIES:
                self._purge()
            self._cache[source_id] = (time.monotonic() + self.cache_s, active)
            if not fut.done():
                fut.set_result(active)
        finally:
            self._inflight.pop(source_id, None)

    async def _lookup(self, source_id: str) -> bool:
        reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            path = f"{self._base}/v1/sources/{quote(source_id, safe='')}"
            writer.write(f"GET {path} HTTP/1.1\r\nHost: {self._host}:{self._port}\r\n"
                         f"Accept: application/json\r\nConnection: close\r\n\r\n".encode())
            await writer.drain()
            raw = b""
            while b"\r\n\r\n" not in raw and len(raw) < _MAX_RESPONSE:
                more = await reader.read(_MAX_RESPONSE)
                if not more:
                    break
                raw += more
            head, _, body = raw.partition(b"\r\n\r\n")
            length = None
            for line in head.split(b"\r\n")[1:]:
                name, _, value = line.partition(b":")
                if name.strip().lower() == b"content-length":
                    try:
                        length = int(value.strip())
                    except ValueError:
                        pass
            while (length is None or len(body) < length) and len(body) < _MAX_RESPONSE:
                more = await reader.read(_MAX_RESPONSE)    # until Content-Length or EOF
                if not more:
                    break
                body += more
        finally:
            writer.close()
        try:
            status = int(head.split(b" ", 2)[1])
        except (IndexError, ValueError):
            raise RegistryError("malformed response from the registry")
        if status == 404:
            return False
        if status != 200:
            raise RegistryError(f"registry answered HTTP {status}")
        try:
            return json.loads(body or b"{}").get("status") == "active"
        except ValueError:
            return False

    def _purge(self) -> None:
        now = time.monotonic()
        for k in [k for k, (exp, _) in self._cache.items() if exp <= now]:
            del self._cache[k]

    def _warn(self, source_id: str, reason: str) -> None:
        self._failed_since_warn += 1
        now = time.monotonic()
        if now - self._warned_at >= WARN_EVERY_S:
            log.warning("source registry lookup for %r failed: %s (%d failed lookups since the "
                        "last warning; registry %s)", source_id, reason, self._failed_since_warn,
                        self.url)
            self._warned_at, self._failed_since_warn = now, 0

    # ---------------------------------------------------------------- state

    def state(self) -> dict:
        return {"registry": self.url or None, "enabled": self.enabled, "cache_s": self.cache_s,
                "timeout_s": self.timeout_s, "cached": len(self._cache),
                "inflight": len(self._inflight), "lookups": self.lookups,
                "failures": self.failures, "rejected": self.rejected,
                "last_error": self.last_error,
                "last_ok_age_s": (round(time.time() - self.last_ok, 1)
                                  if self.last_ok is not None else None)}
