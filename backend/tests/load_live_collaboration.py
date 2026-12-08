"""Run authenticated TLS REST and WebSocket editing against an isolated Compose project."""

import argparse
import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import re
import secrets
import ssl
from time import perf_counter
from uuid import uuid4

import psycopg
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.core.postgres import connection_options
from app.legacy_migration import read_private, write_private


COOKIE = "__Host-okiari_session"
DRINK = "drink-refill"
INV = "inventory"
PREVIEW_OBSERVATION_SECONDS = 2
MEASUREMENT_NAMES = ("initial_api", "preview_peer", "commit", "changed_hint")


@dataclass
class Observation:
    peer: int
    start: float
    received: bool = False
    old_window_closed: bool = False


def provision(path, total):
    fixtures = {"tokens": [], "rows": {DRINK: [], INV: []}}
    with psycopg.connect(os.environ["DATABASE_URL"], **connection_options()) as conn:
        email = f"load-{uuid4().hex[:12]}"
        role = conn.execute("SELECT id FROM app_roles WHERE code='leader'").fetchone()[0]
        boards = dict(conn.execute("SELECT key,id FROM shared_boards").fetchall())
        for index in range(total):
            user = conn.execute("INSERT INTO local_identities DEFAULT VALUES RETURNING id").fetchone()[0]
            conn.execute("INSERT INTO app_users (id,email,display_name,role_id) VALUES (%s,%s,'Load fixture',%s)",
                         (user, f"{email}-{index}@example.org", role))
            token = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO app_sessions (digest,user_id) VALUES (%s,%s)",
                         (sha256(token.encode()).digest(), user))
            fixtures["tokens"].append(token)
        for index in range(12):
            name = f"Load fixture {email}-{index}"
            store = conn.execute("INSERT INTO stores (name) VALUES (%s) RETURNING id", (name,)).fetchone()[0]
            product = conn.execute("INSERT INTO products (name,category) VALUES (%s,'inventory') RETURNING id",
                                   (name,)).fetchone()[0]
            for board, table, fields in (
                (DRINK, "dtable_rows", (boards[DRINK], store, "consumable")),
                (INV, "mtable_rows", (boards[INV], store, product)),
            ):
                statement = (
                    "INSERT INTO dtable_rows (board_id,store_id,scope) VALUES (%s,%s,%s) RETURNING id"
                    if table == "dtable_rows" else
                    "INSERT INTO mtable_rows (board_id,store_id,product_id) VALUES (%s,%s,%s) RETURNING id"
                )
                fixtures["rows"][board].append(conn.execute(statement, fields).fetchone()[0])
    with write_private(path) as output:
        output.write(json.dumps(fixtures).encode())


def stats(values):
    data = sorted(values)
    return {
        "n": len(data),
        **{f"p{int(p * 100)}_ms": round(data[max(0, math.ceil(len(data) * p) - 1)] * 1000, 2)
           for p in (0.5, 0.95, 0.99) if data},
    }


async def run(opts):
    import httpx

    with read_private(opts.fixtures) as source:
        fixtures = json.load(source)
    if opts.clients > len(fixtures["tokens"]):
        raise ValueError("Insufficient fixture sessions")
    if not re.fullmatch(r"https://localhost:[1-9][0-9]{0,4}", opts.url):
        raise ValueError("Load tests accept only isolated localhost TLS")
    tls = ssl.create_default_context(cafile=str(opts.ca))
    ws_origin = opts.url.replace("https://", "wss://", 1)
    counts = Counter()
    measurements = {name: [] for name in MEASUREMENT_NAMES}
    periods = defaultdict(lambda: defaultdict(list))
    hint_observed = {}
    waiting = {}
    latest = {}
    started = 0.0
    barrier = asyncio.Barrier(opts.clients)

    def measure(name, start, seconds):
        measurements[name].append(seconds)
        if opts.timeline and started:
            periods[int(max(0, start - started) // 30) * 30][name].append(seconds)

    async def receiver(socket, client_index, board):
        try:
            async for frame in socket:
                event = json.loads(frame)
                if event["type"] == "field_changed":
                    key = (event["clientId"], event["clientSeq"])
                    expected = waiting.get(key)
                    if expected and expected.peer == client_index:
                        elapsed = perf_counter() - expected.start
                        if elapsed <= PREVIEW_OBSERVATION_SECONDS:
                            expected.received = True
                            measure("preview_peer", expected.start, elapsed)
                            if expected.old_window_closed:
                                counts["preview_after_previous_window"] += 1
                        waiting.pop(key, None)
                elif event["type"] == "changed":
                    hint_observed[(board, client_index)] = perf_counter()
        except ConnectionClosed as error:
            code = error.rcvd.code if error.rcvd else "transport"
            counts[f"ws_close_{code}"] += 1
        else:
            counts["ws_close_normal"] += 1

    async def editor(index, token):
        nonlocal started
        board = INV if index % 3 == 0 else DRINK
        peers = [i for i in range(opts.clients) if (i % 3 == 0) == (board == INV) and i != index]
        peer = peers[index % len(peers)] if peers else index
        resource = "m-rows" if board == INV else "d-rows"
        own = str(uuid4())
        fields = ("note", "actual_quantity" if board == INV else "requested_quantity")
        async with httpx.AsyncClient(
            base_url=opts.url, verify=tls, headers={"Origin": opts.url, "Cookie": f"{COOKIE}={token}"},
            timeout=5, trust_env=False,
        ) as api, connect(ws_origin + f"/api/ws/boards/{board}", ssl=tls, origin=opts.url,
                         additional_headers={"Cookie": f"{COOKIE}={token}"}, max_queue=64, proxy=None) as socket:
            ready = await asyncio.wait_for(socket.recv(), 10)
            epoch = json.loads(ready)["epoch"]
            init = perf_counter()
            result = await api.get(f"/api/boards/{board}")
            result.raise_for_status()
            measurements["initial_api"].append(perf_counter() - init)
            task = asyncio.create_task(receiver(socket, index, board))
            sequence = 0
            try:
                await asyncio.wait_for(barrier.wait(), 15)
                if not started:
                    started = perf_counter()
                await asyncio.sleep(random.random() * opts.interval)
                while perf_counter() - started < opts.duration:
                    sequence += 1
                    counts["attempted"] += 1
                    row_no = 0 if sequence % 3 == 0 else index % len(fixtures["rows"][board])
                    record = fixtures["rows"][board][row_no]
                    field = fields[(sequence // 3 + index) % len(fields)]
                    value = (index * 10_000 + sequence) if field != "note" else f"load-{index}-{sequence}"
                    key = (own, sequence)
                    identity = {"clientId": own, "clientSeq": sequence}
                    observation = Observation(peer, perf_counter())
                    waiting[key] = observation
                    asyncio.get_running_loop().call_later(PREVIEW_OBSERVATION_SECONDS, waiting.pop, key, None)
                    try:
                        response = await api.post(f"/api/boards/{board}/live/preview", json={
                            **identity, "resource": resource, "recordId": record, "field": field,
                            "value": value, "epoch": epoch,
                        })
                        response.raise_for_status()
                        counts["preview_accepted"] += 1
                        await asyncio.sleep(.15)
                        timestamp = perf_counter()
                        result = await api.post(f"/api/boards/{board}/live/commit", json=identity)
                        result.raise_for_status()
                        returned = result.json()
                        measure("commit", timestamp - .15, perf_counter() - timestamp + .15)
                        counts["applied" if returned["applied"] else "conflict"] += 1
                        subject = (board, record, field)
                        if returned["applied"] and returned["revision"] > latest.get(subject, (0, None))[0]:
                            latest[subject] = (returned["revision"], value)
                        if returned["applied"]:
                            for _ in range(12):
                                observed_hint = hint_observed.get((board, peer), 0)
                                if observed_hint >= timestamp:
                                    measure("changed_hint", timestamp, observed_hint - timestamp)
                                    break
                                await asyncio.sleep(.05)
                    except httpx.HTTPError as exc:
                        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else "transport"
                        counts[f"error_{status}"] += 1
                    finally:
                        observation.old_window_closed = True
                        if observation.received:
                            counts["preview_within_previous_window"] += 1
                    await asyncio.sleep(opts.interval)
                await asyncio.sleep(PREVIEW_OBSERVATION_SECONDS)
            finally:
                task.cancel()
                outcome, = await asyncio.gather(task, return_exceptions=True)
                if isinstance(outcome, Exception):
                    counts["receiver_error"] += 1

    await asyncio.gather(*(editor(index, token) for index, token in enumerate(fixtures["tokens"][:opts.clients])))
    async with httpx.AsyncClient(base_url=opts.url, verify=tls, trust_env=False,
                                 headers={"Cookie": f"{COOKIE}={fixtures['tokens'][0]}"}) as api:
        for board, table in ((DRINK, "dtable_rows"), (INV, "mtable_rows")):
            response = await api.get(f"/api/boards/{board}")
            response.raise_for_status()
            rows = {row["id"]: row for row in response.json()[table]}
            counts["field_comparisons"] += sum(1 for key in latest if key[0] == board)
            counts["unexpected_final_values"] += sum(
                rows[record][field] != value for (key, record, field), (_, value) in latest.items() if key == board
            )
    if opts.timeline:
        with opts.timeline.open("w", encoding="utf-8") as timeline:
            for offset, series in sorted(periods.items()):
                timeline.write(json.dumps({"from_second": offset, **{name: stats(data) for name, data in series.items()}}) + "\n")
    print(json.dumps({"clients": opts.clients, "seconds": opts.duration, "interval_seconds": opts.interval,
                      "preview_observation_seconds": PREVIEW_OBSERVATION_SECONDS,
                      "counts": counts, **{key: stats(values) for key, values in measurements.items()}}, indent=2))
    achieved = counts["applied"] + counts["conflict"]
    if (achieved < 0.99 * counts["attempted"] or counts["unexpected_final_values"] or counts["receiver_error"] or
            len(measurements["preview_peer"]) < 0.99 * achieved or
            stats(measurements["preview_peer"]).get("p95_ms", math.inf) > 300 or
            stats(measurements["commit"]).get("p95_ms", math.inf) > 2000):
        raise SystemExit("Latency, delivery or consistency target was missed")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("provision")
    setup.add_argument("fixtures", type=Path)
    setup.add_argument("--clients", type=int, default=50)
    setup.add_argument("--isolated", required=True, choices=["synthetic"])
    probe = sub.add_parser("run")
    probe.add_argument("fixtures", type=Path)
    probe.add_argument("--ca", type=Path, required=True)
    probe.add_argument("--url", default="https://localhost:18443")
    probe.add_argument("--clients", type=int, required=True, choices=[30, 50])
    probe.add_argument("--duration", type=int, default=1800)
    probe.add_argument("--interval", type=float, default=1.1)
    probe.add_argument("--timeline", type=Path, help="Write 30-second response summaries as JSON Lines")
    opts = parser.parse_args()
    if opts.command == "provision":
        provision(opts.fixtures, opts.clients)
    else:
        asyncio.run(run(opts))


if __name__ == "__main__":
    main()
