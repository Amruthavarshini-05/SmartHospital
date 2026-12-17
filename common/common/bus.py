"""Message bus with the same semantics on every backend: topics, one subscription per
consumer, at-least-once delivery, retry with backoff and dead-lettering.

* servicebus: Azure Service Bus topics/subscriptions (production)
* rabbitmq:   fanout exchange per topic + quorum queue per subscription with a
              delivery limit and dead-letter queue (local development)
* sqlite:     file-based broker for tests and the no-RabbitMQ "lite" mode
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable

from .config import get_settings
from .logging import log_event

# handler(body_text, delivery_count) -> None. Raise to retry; raise PoisonMessage to dead-letter now.
Handler = Callable[[str, int], Awaitable[None]]
DeadLetterHook = Callable[[str, str, str], Awaitable[None]]  # (topic, body, reason)


class PoisonMessage(Exception):
    """Message can never be processed (malformed). Dead-letter immediately."""


class Bus:
    healthy = False

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def publish(self, topic: str, body: str, message_id: str, event_type: str) -> None: ...
    async def subscribe(self, topic: str, subscription: str, handler: Handler, on_dead: DeadLetterHook) -> None: ...


def _backoff(delivery_count: int) -> float:
    return min(0.5 * (2 ** delivery_count), 10.0)


# --------------------------------------------------------------------------- sqlite (lite / tests)
class SqliteBus(Bus):
    """File-based broker for running without RabbitMQ (tests, 'lite' mode). Cross-process safe.

    Fan-out uses the subscription table in common.topology, like Service Bus subscriptions.
    """

    async def start(self) -> None:
        import os
        import sqlite3

        self._path = os.environ.get("BUS_SQLITE_PATH", "./bus.db")
        self._sqlite3 = sqlite3
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT, subscription TEXT, body TEXT, delivery_count INTEGER DEFAULT 0,
                visible_at REAL DEFAULT 0, status TEXT DEFAULT 'pending')""")
            db.execute("CREATE INDEX IF NOT EXISTS ix_msg ON messages(topic, subscription, status, visible_at)")
        self._tasks: list[asyncio.Task] = []
        self.healthy = True

    def _db(self):
        db = self._sqlite3.connect(self._path, timeout=30, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    async def publish(self, topic, body, message_id, event_type):
        from .topology import SUBSCRIPTIONS

        subs = [s for s, topics in SUBSCRIPTIONS.items() if topic in topics]

        def _ins():
            with self._db() as db:
                for s in subs:
                    db.execute("INSERT INTO messages(topic, subscription, body) VALUES (?,?,?)", (topic, s, body))
        await asyncio.to_thread(_ins)

    async def subscribe(self, topic, subscription, handler, on_dead):
        import time

        max_dc = get_settings().MAX_DELIVERY_COUNT

        def _fetch():
            with self._db() as db:
                return db.execute("SELECT id, body, delivery_count FROM messages WHERE topic=? AND subscription=? "
                                  "AND status='pending' AND visible_at<=? ORDER BY id LIMIT 10",
                                  (topic, subscription, time.time())).fetchall()

        def _update(sql, *args):
            with self._db() as db:
                db.execute(sql, args)

        async def loop():
            while True:
                rows = await asyncio.to_thread(_fetch)
                for mid, body, dc in rows:
                    dc += 1
                    try:
                        await handler(body, dc)
                        await asyncio.to_thread(_update, "UPDATE messages SET status='done' WHERE id=?", mid)
                    except PoisonMessage as e:
                        await asyncio.to_thread(_update, "UPDATE messages SET status='dead' WHERE id=?", mid)
                        await on_dead(topic, body, str(e))
                    except Exception as e:  # noqa: BLE001
                        if dc >= max_dc:
                            await asyncio.to_thread(_update, "UPDATE messages SET status='dead', delivery_count=? WHERE id=?", dc, mid)
                            await on_dead(topic, body, str(e))
                        else:
                            await asyncio.to_thread(_update, "UPDATE messages SET delivery_count=?, visible_at=? WHERE id=?",
                                                    dc, time.time() + _backoff(dc), mid)
                await asyncio.sleep(0.3 if not rows else 0)

        self._tasks.append(asyncio.create_task(loop()))


# --------------------------------------------------------------------------- rabbitmq
class RabbitBus(Bus):
    async def start(self) -> None:
        import aio_pika

        self._aio_pika = aio_pika
        url = get_settings().RABBITMQ_URL
        for attempt in range(30):
            try:
                self._conn = await aio_pika.connect_robust(url)
                break
            except Exception:  # noqa: BLE001
                log_event("bus.connect_retry", level=logging.WARNING, attempt=attempt)
                await asyncio.sleep(2)
        else:
            raise RuntimeError("RabbitMQ unreachable")
        self._pub_channel = await self._conn.channel(publisher_confirms=True)
        self._exchanges: dict = {}
        self.healthy = True

    async def stop(self) -> None:
        await self._conn.close()

    async def _exchange(self, channel, topic):
        return await channel.declare_exchange(topic, self._aio_pika.ExchangeType.FANOUT, durable=True)

    async def publish(self, topic, body, message_id, event_type):
        if topic not in self._exchanges:
            self._exchanges[topic] = await self._exchange(self._pub_channel, topic)
        msg = self._aio_pika.Message(body.encode(), message_id=message_id, content_type="application/json",
                                     delivery_mode=self._aio_pika.DeliveryMode.PERSISTENT,
                                     headers={"event_type": event_type})
        await self._exchanges[topic].publish(msg, routing_key="")

    async def subscribe(self, topic, subscription, handler, on_dead):
        aio_pika = self._aio_pika
        max_dc = get_settings().MAX_DELIVERY_COUNT
        channel = await self._conn.channel()
        await channel.set_qos(prefetch_count=10)
        exchange = await self._exchange(channel, topic)
        qname = f"{topic}.{subscription}"
        dlx = await channel.declare_exchange(f"{topic}.dlx", aio_pika.ExchangeType.DIRECT, durable=True)
        dlq = await channel.declare_queue(f"{qname}.dlq", durable=True)
        await dlq.bind(dlx, routing_key=qname)
        queue = await channel.declare_queue(qname, durable=True, arguments={
            "x-queue-type": "quorum",
            "x-delivery-limit": max_dc,
            "x-dead-letter-exchange": f"{topic}.dlx",
            "x-dead-letter-routing-key": qname,
        })
        await queue.bind(exchange)

        async def on_message(message):
            body = message.body.decode(errors="replace")
            dc = int((message.headers or {}).get("x-delivery-count", 0) or 0) + 1
            try:
                await handler(body, dc)
                await message.ack()
            except PoisonMessage as e:
                await on_dead(topic, body, str(e))
                await message.reject(requeue=False)
            except Exception as e:  # noqa: BLE001
                if dc >= max_dc:
                    await on_dead(topic, body, str(e))
                    await message.reject(requeue=False)
                else:
                    await asyncio.sleep(_backoff(dc))
                    await message.nack(requeue=True)

        await queue.consume(on_message)


# --------------------------------------------------------------------------- azure service bus
class ServiceBusBus(Bus):
    async def start(self) -> None:
        from azure.servicebus.aio import ServiceBusClient

        s = get_settings()
        if s.SERVICEBUS_CONNECTION_STRING:
            self._client = ServiceBusClient.from_connection_string(s.SERVICEBUS_CONNECTION_STRING)
        else:
            from azure.identity.aio import DefaultAzureCredential

            self._client = ServiceBusClient(s.SERVICEBUS_NAMESPACE, DefaultAzureCredential())
        self._senders: dict = {}
        self._tasks: list[asyncio.Task] = []
        self.healthy = True

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for snd in self._senders.values():
            await snd.close()
        await self._client.close()

    async def publish(self, topic, body, message_id, event_type):
        from azure.servicebus import ServiceBusMessage

        if topic not in self._senders:
            self._senders[topic] = self._client.get_topic_sender(topic)
        msg = ServiceBusMessage(body, message_id=message_id, content_type="application/json",
                                application_properties={"event_type": event_type})
        await self._senders[topic].send_messages(msg)

    async def subscribe(self, topic, subscription, handler, on_dead):
        max_dc = get_settings().MAX_DELIVERY_COUNT

        async def loop():
            while True:
                try:
                    async with self._client.get_subscription_receiver(topic, subscription, max_wait_time=5) as rcv:
                        while True:
                            batch = await rcv.receive_messages(max_message_count=10, max_wait_time=5)
                            for m in batch:
                                body = str(m)
                                try:
                                    await handler(body, m.delivery_count or 1)
                                    await rcv.complete_message(m)
                                except PoisonMessage as e:
                                    await on_dead(topic, body, str(e))
                                    await rcv.dead_letter_message(m, reason="poison", error_description=str(e)[:200])
                                except Exception as e:  # noqa: BLE001
                                    if (m.delivery_count or 1) >= max_dc:
                                        await on_dead(topic, body, str(e))
                                        await rcv.dead_letter_message(m, reason="max_retries", error_description=str(e)[:200])
                                    else:
                                        await asyncio.sleep(_backoff(m.delivery_count or 1))
                                        await rcv.abandon_message(m)
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001
                    self.healthy = False
                    log_event("bus.receiver_error", level=logging.ERROR, topic=topic, error=str(e)[:200])
                    await asyncio.sleep(5)
                    self.healthy = True

        self._tasks.append(asyncio.create_task(loop()))


_bus: Bus | None = None


def get_bus() -> Bus:
    global _bus
    if _bus is None:
        backend = get_settings().BUS_BACKEND.lower()
        _bus = {"sqlite": SqliteBus, "rabbitmq": RabbitBus, "servicebus": ServiceBusBus}[backend]()
    return _bus


def dumps(obj) -> str:
    return json.dumps(obj, default=str, separators=(",", ":"))
