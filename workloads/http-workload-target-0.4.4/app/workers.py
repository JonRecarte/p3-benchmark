"""Request worker admission, with an operator switch to hold workers (`/admin/workers`).

Two scopes can be held, always with a time to live (the app goes back to normal on its own):

  · "data":  every `POST /data` waits at admission until the hold is released; after
             `WORKER_WAIT_TIMEOUT_S` it is answered with 503. `/health`, `/ready` and `/admin/*`
             do not go through admission.
  · "store": all the store slots are taken and kept by the holder, so durable events
             (`"store": true`) wait for a slot and get 503 after the store wait timeout.

The state lives only in this process: a new process starts with nothing held.
"""
import asyncio
import os
import time
from typing import Optional

from fastapi import HTTPException

WORKER_WAIT_TIMEOUT_S = float(os.getenv("WORKER_WAIT_TIMEOUT_S", "30"))
SCOPES = ("data", "store")
TTL_RANGE_S = (1.0, 86400.0)


class Workers:
    def __init__(self, wait_timeout_s: float = WORKER_WAIT_TIMEOUT_S):
        self.wait_timeout_s = wait_timeout_s
        self.scope: Optional[str] = None
        self._released: Optional[asyncio.Event] = None
        self._holder: Optional[asyncio.Task] = None
        self._ttl: Optional[asyncio.TimerHandle] = None
        self._until: Optional[float] = None
        self.held_slots = 0
        self.waiting = 0
        self.timeouts = 0

    # ---------------------------------------------------------------- admission

    async def admit(self) -> None:
        """Called first by `POST /data`. Free unless the "data" scope is held."""
        if self.scope != "data" or self._released is None:
            return
        self.waiting += 1
        try:
            await asyncio.wait_for(self._released.wait(), self.wait_timeout_s)
        except asyncio.TimeoutError:
            self.timeouts += 1
            raise HTTPException(status_code=503, detail="no worker available")
        finally:
            self.waiting -= 1

    # ---------------------------------------------------------------- operator switch

    async def hold(self, scope: str, ttl_s: float, store: asyncio.Semaphore, slots: int,
                   store_state: dict) -> None:
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {SCOPES}")
        await self.release()
        self.scope = scope
        self._released = asyncio.Event()
        if scope == "store":
            self._holder = asyncio.create_task(self._hold_store(store, slots, store_state),
                                               name="worker-hold")
        self._ttl = asyncio.get_running_loop().call_later(
            ttl_s, lambda: asyncio.create_task(self.release()))
        self._until = time.monotonic() + ttl_s

    async def release(self) -> None:
        if self._ttl is not None:
            self._ttl.cancel()
        self._ttl = self._until = None
        if self._released is not None:
            self._released.set()
        if self._holder is not None:
            try:
                await self._holder
            except asyncio.CancelledError:
                pass
        self._holder = None
        self._released = None
        self.scope = None

    async def _hold_store(self, store: asyncio.Semaphore, slots: int, store_state: dict) -> None:
        released = self._released
        try:
            for _ in range(slots):
                acquire = asyncio.ensure_future(store.acquire())
                done = asyncio.ensure_future(released.wait())
                await asyncio.wait({acquire, done}, return_when=asyncio.FIRST_COMPLETED)
                if not acquire.done():
                    acquire.cancel()
                    done.cancel()
                    break
                done.cancel()
                self.held_slots += 1
                store_state["in_use"] += 1
                if released.is_set():
                    break
            await released.wait()
        finally:
            for _ in range(self.held_slots):
                store_state["in_use"] -= 1
                store.release()
            self.held_slots = 0

    def state(self) -> dict:
        ttl = None if self._until is None else round(max(0.0, self._until - time.monotonic()), 1)
        return {"scope": self.scope, "ttl_remaining_s": ttl, "held_slots": self.held_slots,
                "waiting": self.waiting, "timeouts": self.timeouts,
                "wait_timeout_s": self.wait_timeout_s}
