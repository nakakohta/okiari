"""Uvicorn entry point for the isolated load test. No HTTP instrumentation routes."""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from functools import partial
import json
from threading import Lock
from time import monotonic

from starlette.websockets import WebSocket

from app.core import postgres
from app.main import app
from app.routers.live_collaboration import hub


@asynccontextmanager
async def observed_lifespan(app):
    start, add, submit = hub.start, hub.add, hub.submit
    counters = Counter()
    delivery_ms = {}
    incoming = Counter()
    peak = Counter()
    incoming_lock = Lock()
    executor_lock = Lock()
    executor_metrics = {}
    loop = asyncio.get_running_loop()
    run_in_executor = loop.run_in_executor
    authorize = hub.authorization_for
    send_text = WebSocket.send_text

    def record(stage, elapsed):
        data = delivery_ms.setdefault(stage, Counter())
        elapsed *= 1000
        data["n"] += 1
        data["max"] = max(data["max"], round(elapsed, 2))
        data["over_100ms"] += elapsed > 100

    async def observed_authorize(recipients, **kwargs):
        started = monotonic()
        try:
            return await authorize(recipients, **kwargs)
        finally:
            record("batch_auth" if kwargs.get("fresh") else "shared_auth", monotonic() - started)

    async def observed_send(socket, data):
        started = monotonic()
        try:
            await send_text(socket, data)
        finally:
            record("asgi_send", monotonic() - started)

    def observed_executor(executor, action, *args):
        target = action.args[0] if isinstance(action, partial) and action.args else action
        name = getattr(target, "__qualname__", "")
        if name not in {"Transaction.finish", "authorize_sessions", "session_policies"}:
            return run_in_executor(executor, action, *args)
        key = f"{'default' if executor is None else 'dedicated'}:{name}"
        queued = monotonic()
        with executor_lock:
            metrics = executor_metrics.setdefault(key, Counter())
            metrics["submitted"] += 1
            metrics["pending_peak"] = max(metrics["pending_peak"], metrics["submitted"] - metrics["started"])

        def run():
            started = monotonic()
            with executor_lock:
                metrics["started"] += 1
                metrics["queue_ms_max"] = max(metrics["queue_ms_max"], round((started - queued) * 1000, 2))
            try:
                return action(*args)
            finally:
                with executor_lock:
                    metrics["completed"] += 1
                    metrics["execution_ms_max"] = max(
                        metrics["execution_ms_max"], round((monotonic() - started) * 1000, 2),
                    )

        return run_in_executor(executor, run)

    def observe(queue, name, message_index):
        put = queue.put_nowait
        get = queue.get
        enqueued = {}

        def observed_put(item):
            kind = item[message_index]["type"]
            try:
                put(item)
            except asyncio.QueueFull:
                counters[f"{name}_full"] += 1
                raise
            counters[f"{name}_{kind}"] += 1
            peak[name] = max(peak[name], queue.qsize())
            if name == "client":
                enqueued[id(item)] = monotonic()

        async def observed_get():
            item = await get()
            queued_at = enqueued.pop(id(item), None)
            if queued_at is not None:
                record(f"{name}_queue", monotonic() - queued_at)
            return item

        queue.put_nowait = observed_put
        # Dispatch also drains Hub events with get_nowait. Only sample per-client queues here.
        if name == "client":
            queue.get = observed_get

    def observed_start():
        start()
        observe(hub.events, "hub", 1)

    def observed_add(topic, client):
        add(topic, client)
        observe(client.queue, "client", 0)

    def observed_submit(topic, message, store=None, *, scoped=False):
        with incoming_lock:
            incoming[message["type"]] += 1
        submit(topic, message, store, scoped=scoped)

    async def sample():
        while True:
            due = monotonic() + 10
            await asyncio.sleep(10)
            clients = [client for group in hub.clients.values() for client in group]
            with incoming_lock:
                submitted = dict(incoming)
            with executor_lock:
                executor_stats = {name: dict(metrics) for name, metrics in executor_metrics.items()}
            print("DELIVERY_SAMPLE " + json.dumps({
                "utc": datetime.now(timezone.utc).isoformat(),
                "clients": len(clients),
                "hub_depth": hub.events.qsize(),
                "client_depth_max": max((client.queue.qsize() for client in clients), default=0),
                "hub_peak_10s": peak["hub"],
                "client_peak_10s": peak["client"],
                "timer_lag_ms": round(max(0, monotonic() - due) * 1000, 2),
                "submitted_total": submitted,
                "queue_total": dict(counters),
                "pool": postgres.pool.get_stats(),
                "delivery_pool": postgres.delivery_pool.get_stats() if getattr(postgres, "delivery_pool", None) else {},
                "executor": executor_stats,
                "delivery_stage_ms": delivery_ms,
            }), flush=True)
            peak.clear()

    hub.start, hub.add, hub.submit = observed_start, observed_add, observed_submit
    hub.authorization_for = observed_authorize
    WebSocket.send_text = observed_send
    loop.run_in_executor = observed_executor
    try:
        async with original_lifespan(app):
            sampler = asyncio.create_task(sample())
            try:
                yield
            finally:
                sampler.cancel()
                with suppress(asyncio.CancelledError):
                    await sampler
    finally:
        hub.start, hub.add, hub.submit = start, add, submit
        hub.authorization_for = authorize
        WebSocket.send_text = send_text
        loop.run_in_executor = run_in_executor


original_lifespan = app.router.lifespan_context
app.router.lifespan_context = observed_lifespan
