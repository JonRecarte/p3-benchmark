"""Durable event writer, run as a child process of the target (`python -m app.store_writer`).

Reads one event per line on stdin and appends it to `<STORE_DIR>/events-<STORE_OWNER>.log`. Events
are written in groups of at most `STORE_WRITER_BATCH`; once a group is on disk (`fdatasync`) the
writer answers one `ok` line per event on stdout, in order. It announces itself with a `ready`
line. It ends when stdin is closed.

Keeping the fsyncs in their own process means a slow disk never stalls the event loop that
answers `/health` and the rest of the traffic.
"""

import os
import sys


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise OSError("short write")
        view = view[n:]


def main() -> int:
    directory = os.environ["STORE_DIR"]
    batch = int(os.environ["STORE_WRITER_BATCH"])
    owner = os.environ.get("STORE_OWNER", "")
    os.makedirs(directory, exist_ok=True)
    name = f"events-{owner}.log" if owner else "events.log"
    fd = os.open(os.path.join(directory, name), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    out = sys.stdout.fileno()
    _write_all(out, b"ready\n")
    pending = b""
    while True:
        chunk = os.read(0, 65536)
        if not chunk:
            break
        pending += chunk
        *lines, pending = pending.split(b"\n")
        for i in range(0, len(lines), batch):
            group = lines[i:i + batch]
            _write_all(fd, b"".join(line + b"\n" for line in group))
            os.fdatasync(fd)
            _write_all(out, b"ok\n" * len(group))
    os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
