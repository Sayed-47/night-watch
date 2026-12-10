from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any, Callable, Coroutine

from app.ledger import Ledger
from app.models import CompiledRule, DefaultOutcome, SessionConfig


def canonicalize_payload(obj: Any) -> str:
    """Type-strict canonical JSON serializer so True != 1 and 1 != 1.0 (ignores received_at)."""
    if type(obj) is dict and "received_at" in obj:
        obj = {k: v for k, v in obj.items() if k != "received_at"}

    def _tag(val: Any) -> Any:
        if val is None:
            return ["n"]
        if type(val) is bool:
            return ["b", val]
        if type(val) is int:
            return ["i", val]
        if type(val) is float:
            return ["f", val]
        if type(val) is str:
            return ["s", val]
        if type(val) is list:
            return ["l", [_tag(x) for x in val]]
        if type(val) is dict:
            return ["d", [[k, _tag(val[k])] for k in sorted(val.keys())]]
        return ["o", str(val)]

    return json.dumps(_tag(obj), separators=(",", ":"), ensure_ascii=False)


class Session:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.next_seq: int = 1
        self.processed: dict[int, tuple[str, int, dict[str, Any]]] = {}
        self.buffer: dict[int, tuple[str, dict[str, Any], datetime, datetime, asyncio.Future[tuple[int, dict[str, Any]]]]] = {}
        self.gap_timer_task: asyncio.Task[None] | None = None
        self.lock: asyncio.Lock = asyncio.Lock()

        self.ledger: Ledger = Ledger()
        self.rules: list[CompiledRule] = []
        self.default: DefaultOutcome = DefaultOutcome()
        self.config: SessionConfig = SessionConfig()

    def _cancel_gap_timer(self) -> None:
        if self.gap_timer_task is not None and not self.gap_timer_task.done():
            self.gap_timer_task.cancel()
        self.gap_timer_task = None

    def _start_gap_timer(
        self,
        process_fn: Callable[[Session, dict[str, Any], datetime, datetime], Coroutine[Any, Any, tuple[int, dict[str, Any]]]],
    ) -> None:
        if self.gap_timer_task is not None and not self.gap_timer_task.done():
            return
        timeout_sec = self.config.gap_timeout_ms / 1000.0

        async def _timer() -> None:
            try:
                await asyncio.sleep(timeout_sec)
            except asyncio.CancelledError:
                return
            async with self.lock:
                self.gap_timer_task = None
                if not self.buffer:
                    return
                min_seq = min(self.buffer.keys())
                if min_seq > self.next_seq:
                    self.next_seq = min_seq
                await self._drain_buffer(process_fn)
                if self.buffer:
                    self._start_gap_timer(process_fn)

        self.gap_timer_task = asyncio.create_task(_timer())

    async def _drain_buffer(
        self,
        process_fn: Callable[[Session, dict[str, Any], datetime, datetime], Coroutine[Any, Any, tuple[int, dict[str, Any]]]],
    ) -> None:
        while self.next_seq in self.buffer:
            seq = self.next_seq
            canon, ev, ts_dt, recv_dt, fut = self.buffer.pop(seq)
            try:
                status, body = await process_fn(self, ev, ts_dt, recv_dt)
            except Exception as exc:
                if not fut.done():
                    fut.set_exception(exc)
                self.next_seq += 1
                continue
            self.processed[seq] = (canon, status, body)
            self.next_seq += 1
            if not fut.done():
                fut.set_result((status, body))

    async def submit_event(
        self,
        event: dict[str, Any],
        ts_dt: datetime,
        recv_dt: datetime,
        process_fn: Callable[[Session, dict[str, Any], datetime, datetime], Coroutine[Any, Any, tuple[int, dict[str, Any]]]],
    ) -> tuple[int, dict[str, Any]]:
        seq: int = event["seq"]
        canon = canonicalize_payload(event)
        wait_fut: asyncio.Future[tuple[int, dict[str, Any]]] | None = None

        async with self.lock:
            # 1. Already processed
            if seq in self.processed:
                stored_canon, status, body = self.processed[seq]
                if stored_canon != canon:
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                return status, body

            # 2. Already skipped
            if seq < self.next_seq:
                return 409, {"error": "STALE_SEQ"}

            # 3. Already buffered
            if seq in self.buffer:
                stored_canon, _, _, _, existing_fut = self.buffer[seq]
                if stored_canon != canon:
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                wait_fut = existing_fut
            elif seq == self.next_seq:
                # 4. In-order
                self._cancel_gap_timer()
                status, body = await process_fn(self, event, ts_dt, recv_dt)
                self.processed[seq] = (canon, status, body)
                self.next_seq += 1
                await self._drain_buffer(process_fn)
                if self.buffer:
                    self._start_gap_timer(process_fn)
                return status, body
            else:
                # 5. Out-of-order
                loop = asyncio.get_running_loop()
                wait_fut = loop.create_future()
                self.buffer[seq] = (canon, event, ts_dt, recv_dt, wait_fut)
                self._start_gap_timer(process_fn)

        return await wait_fut
