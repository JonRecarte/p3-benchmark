"""telemetry-compactor 1.5.0

Compacts the raw telemetry backlog of the pipeline. Since 1.5.0 the raw segments are fetched from
the upstream raw store (compressed) instead of being rebuilt locally, and the decompressed
segments are kept in a SEGMENT CACHE so that the hourly cross-source rollups can reuse them
without fetching again. Work is split across WORKERS processes (fetch concurrency); progress is
logged every REPORT_EVERY_S.

Environment:
  WORKERS          number of worker processes, or "auto" (one per CPU)       default: auto
  BACKLOG_HOURS    hours of backlog to compact                                default: 72
  SOURCES          number of telemetry sources                                default: 24
  SAMPLES          samples per segment                                        default: 6000
  CACHE_MB         segment cache size in MB, shared by the workers; 0 = no limit
                                                                              default: 256
  REPORT_EVERY_S   progress log period                                        default: 30
"""

import json
import logging
import multiprocessing as mp
import os
import queue
import random
import signal
import sys
import time
import zlib
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

VERSION = "1.5.0"
METRICS = ("cpu_util", "mem_used_mb", "rx_kbps", "tx_kbps", "temp_c", "queue_depth")
FETCH_LATENCY_S = 0.25          # upstream raw store round trip (object storage GET)
UPSTREAM_POOL = 16              # distinct segment bodies served by the upstream stub

log = logging.getLogger("compactor")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def workers_from_env() -> int:
    v = os.getenv("WORKERS", "auto").strip().lower()
    if v in ("", "auto"):
        return os.cpu_count() or 1
    return max(1, int(v))


def segment(source: int, minute: datetime, samples: int, rnd: random.Random) -> bytes:
    base = {m: rnd.uniform(10, 90) for m in METRICS}
    lines = []
    for i in range(samples):
        ts = minute + timedelta(milliseconds=i * 60000 // samples)
        m = METRICS[i % len(METRICS)]
        base[m] = max(0.0, base[m] + rnd.gauss(0, 1.5))
        lines.append(json.dumps({"ts": ts.isoformat(), "source": f"src-{source:03d}",
                                 "metric": m, "value": round(base[m], 3)}))
    return ("\n".join(lines)).encode()


class Upstream:
    """Raw store client. The stub serves UPSTREAM_POOL pre-built compressed bodies."""

    def __init__(self, idx: int, samples: int):
        rnd = random.Random(1000 + idx)
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        self.pool = [zlib.compress(segment(k, now, samples, rnd), 1) for k in range(UPSTREAM_POOL)]

    def fetch(self, source: int, minute: datetime) -> bytes:
        time.sleep(FETCH_LATENCY_S)
        return self.pool[(source * 7919 + int(minute.timestamp() // 60)) % UPSTREAM_POOL]


class SegmentCache:
    """LRU of decompressed segments, bounded in bytes (limit 0 = no limit)."""

    def __init__(self, limit_bytes: int):
        self.limit = limit_bytes
        self.items: OrderedDict = OrderedDict()
        self.bytes = 0

    def put(self, key, raw: bytes) -> None:
        self.items[key] = raw
        self.bytes += len(raw)
        while self.limit and self.bytes > self.limit and len(self.items) > 1:
            _, old = self.items.popitem(last=False)
            self.bytes -= len(old)


def rollup(raw: bytes) -> dict:
    return {m: raw.count(f'"metric": "{m}"'.encode()) for m in METRICS}


def worker(idx: int, n: int, tasks: list, samples: int, cache_bytes: int, stats) -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    upstream = Upstream(idx, samples)
    cache = SegmentCache(cache_bytes)
    done = raw_b = comp_b = 0
    last = time.monotonic()
    for k in range(idx, len(tasks), n):
        source, minute = tasks[k]
        comp = upstream.fetch(source, minute)
        raw = zlib.decompress(comp)
        rollup(raw)
        cache.put((source, minute), raw)
        done += 1
        raw_b += len(raw)
        comp_b += len(comp)
        if time.monotonic() - last >= 5:
            stats.put((idx, done, raw_b, comp_b, len(cache.items), cache.bytes))
            done = raw_b = comp_b = 0
            last = time.monotonic()
    stats.put((idx, done, raw_b, comp_b, len(cache.items), cache.bytes))


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    n = workers_from_env()
    hours = _env_int("BACKLOG_HOURS", 72)
    sources = _env_int("SOURCES", 24)
    samples = _env_int("SAMPLES", 6000)
    cache_mb = max(0, _env_int("CACHE_MB", 256))
    every = _env_int("REPORT_EVERY_S", 30)

    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    tasks = [(s, start + timedelta(minutes=m)) for m in range(hours * 60) for s in range(sources)]
    log.info("telemetry-compactor %s: %d segments (%dh x %d sources) from %s, %d workers, "
             "segment cache %s", VERSION, len(tasks), hours, sources, start.isoformat(), n,
             f"{cache_mb} MB" if cache_mb else "without size limit")

    stats = mp.Queue()
    per_worker = cache_mb * 1024 * 1024 // n
    procs = [mp.Process(target=worker, args=(i, n, tasks, samples, per_worker, stats), daemon=True)
             for i in range(n)]
    for p in procs:
        p.start()

    def stop(*_):
        for p in procs:
            if p.is_alive():
                p.terminate()
        log.info("terminated")
        sys.exit(143)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    total = 0
    win = [0, 0, 0]
    cached = {}
    t0 = last = time.monotonic()
    while any(p.is_alive() for p in procs) or not stats.empty():
        try:
            i, d, r, c, items, b = stats.get(timeout=1)
            win = [win[0] + d, win[1] + r, win[2] + c]
            cached[i] = (items, b)
        except queue.Empty:
            pass
        if time.monotonic() - last >= every:
            total += win[0]
            log.info("compacted %d segments in %.0fs (%.1f MB fetched, %.1f MB raw); "
                     "segment cache %d segments, %.0f MB; progress %d/%d (%.1f%%)",
                     win[0], time.monotonic() - last, win[2] / 1e6, win[1] / 1e6,
                     sum(v[0] for v in cached.values()), sum(v[1] for v in cached.values()) / 1e6,
                     total, len(tasks), 100 * total / len(tasks))
            win = [0, 0, 0]
            last = time.monotonic()
    total += win[0]
    log.info("backlog compacted: %d segments in %.0fs", total, time.monotonic() - t0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
