"""Real-time change notifications for kitchen screens, the "Now ready" board and POS terminals.

Writers call ``notify(db, location_id, topic)`` inside their transaction. PostgreSQL NOTIFY is
transactional: the message is delivered only if the transaction commits, and it reaches every API
process, so this works with several workers or servers. Each process keeps one LISTEN connection
(``Hub``) and fans messages out to its open Server-Sent-Event streams for that location.

Messages carry no order data, only "location X, topic Y changed"; clients then re-read through the
normal authenticated, tenant-isolated endpoints. Clients also poll slowly as a fallback.
"""
import asyncio
import json
import logging
import uuid
from collections import defaultdict

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings

log = logging.getLogger(__name__)
CHANNEL = "tablyx_events"
TOPICS = ("kitchen", "orders", "print", "config", "assist", "display")


def notify(db: Session, location_id: uuid.UUID, topic: str) -> None:
    payload = json.dumps({"loc": str(location_id), "topic": topic})
    db.execute(text("SELECT pg_notify(:ch, :p)"), {"ch": CHANNEL, "p": payload})


class Hub:
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._task: asyncio.Task | None = None
        self.connected = False

    def subscribe(self, location_id: uuid.UUID) -> asyncio.Queue:
        self._ensure_started()
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subs[str(location_id)].add(q)
        return q

    def unsubscribe(self, location_id: uuid.UUID, q: asyncio.Queue) -> None:
        subs = self._subs.get(str(location_id))
        if subs:
            subs.discard(q)
            if not subs:
                self._subs.pop(str(location_id), None)

    def dispatch(self, payload: str) -> None:
        try:
            msg = json.loads(payload)
            loc, topic = msg["loc"], msg["topic"]
        except (ValueError, KeyError, TypeError):
            return
        for q in list(self._subs.get(loc, ())):
            try:
                q.put_nowait(topic)
            except asyncio.QueueFull:  # a stalled client: it will catch up on its next poll
                pass

    def _ensure_started(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        import psycopg

        url = get_settings().database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        delay = 1.0
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
                    await conn.execute(f"LISTEN {CHANNEL}")
                    self.connected, delay = True, 1.0
                    async for n in conn.notifies():
                        self.dispatch(n.payload)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep listening through database restarts
                log.warning("realtime listener disconnected; retrying in %.0fs", delay, exc_info=True)
            self.connected = False
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None


hub = Hub()
