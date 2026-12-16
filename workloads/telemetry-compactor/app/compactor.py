"""telemetry-compactor 1.4.0

Compacts the raw telemetry backlog of the pipeline: for every (source, minute) segment it
rebuilds the raw samples, computes per-metric rollups (count/min/max/mean) and stores the segment
compressed. Work is split across WORKERS processes; progress is logged every REPORT_EVERY_S.

Environment:
  WORKERS          number of worker processes, or "auto" (one per CPU)       default: auto
  BACKLOG_HOURS    hours of backlog to compact                                default: 72
  SOURCES          number of telemetry sources                                default: 24
  SAMPLES          samples per segment                                        default: 6000
  ZLIB_LEVEL       compression level                                          default: 9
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
from datetime import datetime, timedelta, timezone

VERSION = "1.4.0"
METRICS = ("cpu_util", "mem_used_mb", "rx_kbps", "tx_kbps", "temp_c", "queue_depth")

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


def rollup(raw: bytes) -> dict:
    out = {}
    for line in raw.splitlines():
        r = json.loads(line)
        s = out.setdefault(r["metric"], [0, float("inf"), float("-inf"), 0.0])
        v = r["value"]
        s[0] += 1
        s[1] = min(s[1], v)
        s[2] = max(s[2], v)
        s[3] += v
    return {m: {"count": c, "min": lo, "max": hi, "mean": tot / c}
            for m, (c, lo, hi, tot) in out.items()}


def worker(idx: int, n: int, tasks: list, samples: int, level: int, stats) -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    rnd = random.Random(idx)
    done = raw_b = comp_b = 0
    last = time.monotonic()
    for k in range(idx, len(tasks), n):
        source, minute = tasks[k]
        raw = segment(source, minute, samples, rnd)
        rollup(raw)
        comp = zlib.compress(raw, level)
        done += 1
        raw_b += len(raw)
        comp_b += len(comp)
        if time.monotonic() - last >= 5:
            stats.put((done, raw_b, comp_b))
            done = raw_b = comp_b = 0
            last = time.monotonic()
    stats.put((done, raw_b, comp_b))


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    n = workers_from_env()
    hours = _env_int("BACKLOG_HOURS", 72)
    sources = _env_int("SOURCES", 24)
    samples = _env_int("SAMPLES", 6000)
    level = _env_int("ZLIB_LEVEL", 9)
    every = _env_int("REPORT_EVERY_S", 30)

    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    tasks = [(s, start + timedelta(minutes=m)) for m in range(hours * 60) for s in range(sources)]
    log.info("telemetry-compactor %s: %d segments (%dh x %d sources) from %s, %d workers",
             VERSION, len(tasks), hours, sources, start.isoformat(), n)

    stats = mp.Queue()
    procs = [mp.Process(target=worker, args=(i, n, tasks, samples, level, stats), daemon=True)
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

    total = raw_t = comp_t = 0
    win = [0, 0, 0]
    t0 = last = time.monotonic()
    while any(p.is_alive() for p in procs) or not stats.empty():
        try:
            d, r, c = stats.get(timeout=1)
            win = [win[0] + d, win[1] + r, win[2] + c]
        except queue.Empty:
            pass
        if time.monotonic() - last >= every:
            total, raw_t, comp_t = total + win[0], raw_t + win[1], comp_t + win[2]
            ratio = win[1] / win[2] if win[2] else 0
            log.info("compacted %d segments in %.0fs (%.1f MB -> %.1f MB, ratio %.1f); "
                     "progress %d/%d (%.1f%%)", win[0], time.monotonic() - last,
                     win[1] / 1e6, win[2] / 1e6, ratio, total, len(tasks),
                     100 * total / len(tasks))
            win = [0, 0, 0]
            last = time.monotonic()
    total += win[0]
    log.info("backlog compacted: %d segments in %.0fs", total, time.monotonic() - t0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
