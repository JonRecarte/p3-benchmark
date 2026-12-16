"""telemetry-compactor 1.7.0

Compacts the raw telemetry backlog of the pipeline. Since 1.5.0 the raw segments are fetched from
the upstream raw store (compressed) instead of being rebuilt locally, and the decompressed
segments are kept in a SEGMENT CACHE so that the hourly cross-source rollups can reuse them
without fetching again. Work is split across WORKERS processes (fetch concurrency); progress is
logged every REPORT_EVERY_S.

Since 1.6.0 the segment cache can SPILL TO LOCAL DISK instead of memory (SPILL_DIR): every
decompressed segment is appended to the worker's spill file and, when the spill reaches its share
of SPILL_MB, the worker MERGES it into its rollup file (sequential read of the spill, rewrite of
the rollup) and starts a new spill. Spill and merge use direct I/O when the filesystem supports
it (they must not evict the page cache of the node). IO_LIMIT_MBS caps the spill + merge traffic
of each worker; 0 = no cap.

Since 1.7.0 the rollup of each worker is kept as ONE ordered file: every merge reads the current
rollup and the spill and writes a new rollup (then renames it over the old one), so readers never
see a partial rollup. When the rollup reaches its share of ROLLUP_MB it is sealed (closed for
shipping and removed) and the next merge starts a new one. Disk use stays below
2 x (ROLLUP_MB + SPILL_MB).

Environment:
  WORKERS          number of worker processes, or "auto" (one per CPU)       default: auto
  BACKLOG_HOURS    hours of backlog to compact                                default: 72
  SOURCES          number of telemetry sources                                default: 24
  SAMPLES          samples per segment                                        default: 6000
  CACHE_MB         segment cache size in MB, shared by the workers; 0 = no limit
                                                                              default: 256
  REPORT_EVERY_S   progress log period                                        default: 30
  SPILL_DIR        spill the segment cache to this directory instead of memory
                   (CACHE_MB is then ignored); empty = in-memory cache        default: empty
  SPILL_MB         spill budget in MB, shared by the workers                  default: 256
  ROLLUP_MB        rollup size in MB at which it is sealed, shared by the workers
                                                                              default: 512
  IO_LIMIT_MBS     spill + merge I/O cap per worker in MB/s; 0 = no cap       default: 0
"""

import errno
import json
import logging
import mmap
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

VERSION = "1.7.0"
METRICS = ("cpu_util", "mem_used_mb", "rx_kbps", "tx_kbps", "temp_c", "queue_depth")
FETCH_LATENCY_S = 0.25          # upstream raw store round trip (object storage GET)
UPSTREAM_POOL = 16              # distinct segment bodies served by the upstream stub
IO_CHUNK = 1 << 20              # spill/merge I/O size (aligned for direct I/O)
IO_ALIGN = 4096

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


class Spill:
    """Segment cache on local disk: append to `spill-<idx>.seg`; at `budget` bytes, merge it into
    `rollup-<idx>.seg` and start over. Direct I/O if the filesystem allows it, else buffered I/O
    with fdatasync and the pages dropped from the page cache."""

    def __init__(self, directory: str, idx: int, budget: int, limit_bps: float,
                 rollup_budget: int = 0):
        os.makedirs(directory, exist_ok=True)
        self.spill_path = os.path.join(directory, f"spill-{idx}.seg")
        self.rollup_path = os.path.join(directory, f"rollup-{idx}.seg")
        self.budget = max(IO_CHUNK, budget)
        self.rollup_budget = max(self.budget, rollup_budget)
        self.sealed = 0
        self.limit_bps = limit_bps
        self.buf = mmap.mmap(-1, IO_CHUNK)          # page aligned
        self.direct = hasattr(os, "O_DIRECT")
        self.fd = self._open(self.spill_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        self.size = 0
        self.io_bytes = 0                            # since the last report
        self.merges = 0
        self._t0 = time.monotonic()
        self._budget_io = 0

    def _open(self, path: str, flags: int) -> int:
        if self.direct:
            try:
                return os.open(path, flags | os.O_DIRECT, 0o644)
            except OSError as e:
                if e.errno not in (errno.EINVAL, errno.EOPNOTSUPP):
                    raise
                self.direct = False
        return os.open(path, flags, 0o644)

    def _throttle(self, n: int) -> None:
        self.io_bytes += n
        if self.limit_bps <= 0:
            return
        self._budget_io += n
        ahead = self._budget_io / self.limit_bps - (time.monotonic() - self._t0)
        if ahead > 0:
            time.sleep(ahead)

    def _write_chunk(self, fd: int, n: int) -> None:
        """Writes the first `n` bytes of the aligned buffer (padded to IO_ALIGN)."""
        padded = -(-n // IO_ALIGN) * IO_ALIGN
        if padded > n:
            self.buf[n:padded] = bytes(padded - n)
        view = memoryview(self.buf)[:padded]
        while view:
            w = os.write(fd, view)
            view = view[w:]
        if not self.direct:
            os.fdatasync(fd)
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            except (AttributeError, OSError):
                pass
        self._throttle(padded)

    def add(self, raw: bytes) -> None:
        for off in range(0, len(raw), IO_CHUNK):
            part = raw[off:off + IO_CHUNK]
            self.buf[:len(part)] = part
            self._write_chunk(self.fd, len(part))
            self.size += -(-len(part) // IO_ALIGN) * IO_ALIGN
        if self.size >= self.budget:
            self.merge()

    def _copy(self, path: str, dst: int) -> None:
        src = self._open(path, os.O_RDONLY)
        try:
            while True:
                n = os.readv(src, [memoryview(self.buf)])
                if n <= 0:
                    break
                self._throttle(n)
                self._write_chunk(dst, n)
        finally:
            os.close(src)

    def merge(self) -> None:
        """New rollup = current rollup + spill, written aside and renamed over the old one."""
        os.close(self.fd)
        tmp = self.rollup_path + ".next"
        dst = self._open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        try:
            if os.path.exists(self.rollup_path):
                self._copy(self.rollup_path, dst)
            self._copy(self.spill_path, dst)
        finally:
            os.close(dst)
        os.replace(tmp, self.rollup_path)
        if os.path.getsize(self.rollup_path) >= self.rollup_budget:
            os.remove(self.rollup_path)              # sealed: closed for shipping
            self.sealed += 1
        self.fd = self._open(self.spill_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        self.size = 0
        self.merges += 1

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass


def rollup(raw: bytes) -> dict:
    return {m: raw.count(f'"metric": "{m}"'.encode()) for m in METRICS}


def worker(idx: int, n: int, tasks: list, samples: int, cache_bytes: int, stats,
           spill_dir: str = "", spill_bytes: int = 0, io_limit_bps: float = 0,
           rollup_bytes: int = 0) -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    upstream = Upstream(idx, samples)
    cache = SegmentCache(cache_bytes)
    spill = (Spill(spill_dir, idx, spill_bytes, io_limit_bps, rollup_bytes)
             if spill_dir else None)
    done = raw_b = comp_b = 0
    last = time.monotonic()
    for k in range(idx, len(tasks), n):
        source, minute = tasks[k]
        comp = upstream.fetch(source, minute)
        raw = zlib.decompress(comp)
        rollup(raw)
        if spill is not None:
            spill.add(raw)
        else:
            cache.put((source, minute), raw)
        done += 1
        raw_b += len(raw)
        comp_b += len(comp)
        if time.monotonic() - last >= 5:
            stats.put((idx, done, raw_b, comp_b, len(cache.items), cache.bytes, *_spill_stats(spill)))
            done = raw_b = comp_b = 0
            last = time.monotonic()
    stats.put((idx, done, raw_b, comp_b, len(cache.items), cache.bytes, *_spill_stats(spill)))
    if spill is not None:
        spill.close()


def _spill_stats(spill) -> tuple:
    if spill is None:
        return (0, 0, False)
    io, spill.io_bytes = spill.io_bytes, 0
    return (io, spill.merges, spill.direct)


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    n = workers_from_env()
    hours = _env_int("BACKLOG_HOURS", 72)
    sources = _env_int("SOURCES", 24)
    samples = _env_int("SAMPLES", 6000)
    cache_mb = max(0, _env_int("CACHE_MB", 256))
    every = _env_int("REPORT_EVERY_S", 30)
    spill_dir = os.getenv("SPILL_DIR", "").strip()
    spill_mb = max(1, _env_int("SPILL_MB", 256))
    rollup_mb = max(1, _env_int("ROLLUP_MB", 512))
    io_limit = max(0.0, float(os.getenv("IO_LIMIT_MBS", "0") or 0))

    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    tasks = [(s, start + timedelta(minutes=m)) for m in range(hours * 60) for s in range(sources)]
    if spill_dir:
        where = (f"spilled to {spill_dir} ({spill_mb} MB, rollups sealed at {rollup_mb} MB, I/O "
                 + (f"limited to {io_limit:g} MB/s per worker)" if io_limit else "not limited)"))
    else:
        where = f"{cache_mb} MB" if cache_mb else "without size limit"
    log.info("telemetry-compactor %s: %d segments (%dh x %d sources) from %s, %d workers, "
             "segment cache %s", VERSION, len(tasks), hours, sources, start.isoformat(), n, where)

    stats = mp.Queue()
    per_worker = cache_mb * 1024 * 1024 // n
    spill_per_worker = spill_mb * 1024 * 1024 // n
    rollup_per_worker = rollup_mb * 1024 * 1024 // n
    procs = [mp.Process(target=worker, args=(i, n, tasks, samples, per_worker, stats, spill_dir,
                                             spill_per_worker, io_limit * 1e6, rollup_per_worker),
                        daemon=True)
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
    win = [0, 0, 0, 0]
    cached = {}
    merges = {}
    direct = {}
    t0 = last = time.monotonic()
    while any(p.is_alive() for p in procs) or not stats.empty():
        try:
            i, d, r, c, items, b, io, mg, dio = stats.get(timeout=1)
            win = [win[0] + d, win[1] + r, win[2] + c, win[3] + io]
            cached[i] = (items, b)
            merges[i], direct[i] = mg, dio
        except queue.Empty:
            pass
        if time.monotonic() - last >= every:
            total += win[0]
            span = time.monotonic() - last
            if spill_dir:
                cache_txt = (f"spill I/O {win[3] / 1e6:.1f} MB ({win[3] / 1e6 / span:.1f} MB/s, "
                             f"{'direct' if all(direct.values()) else 'buffered'}), "
                             f"{sum(merges.values())} merges")
            else:
                cache_txt = (f"segment cache {sum(v[0] for v in cached.values())} segments, "
                             f"{sum(v[1] for v in cached.values()) / 1e6:.0f} MB")
            log.info("compacted %d segments in %.0fs (%.1f MB fetched, %.1f MB raw); %s; "
                     "progress %d/%d (%.1f%%)", win[0], span, win[2] / 1e6, win[1] / 1e6,
                     cache_txt, total, len(tasks), 100 * total / len(tasks))
            win = [0, 0, 0, 0]
            last = time.monotonic()
    total += win[0]
    log.info("backlog compacted: %d segments in %.0fs", total, time.monotonic() - t0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
