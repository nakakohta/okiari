import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import logging
from threading import Event
from itertools import count

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import psycopg
from psycopg_pool import PoolTimeout, TooManyRequests

from app.core.origin import origin_allowed, validate_origins
from app.core.postgres import Transaction, close_pool, execute, open_pool, transaction, transaction_state
from app.routers import auth, collaborative, live_collaboration, masters, reports, roles, users

logger = logging.getLogger("uvicorn.error")


def cleanup():
    with transaction():
        execute("DELETE FROM app_sessions WHERE started_at <= now()-interval '30 days' "
                "OR last_activity <= now()-interval '24 hours'")
        execute("DELETE FROM login_attempts WHERE window_start < now()-interval '20 minutes'")
        execute("DELETE FROM board_edit_receipts WHERE created_at < now()-interval '1 day'")


async def maintenance():
    for iteration in count(1):
        await asyncio.sleep(30)
        live_collaboration.edits.prune()
        if iteration % 120 == 0 or live_collaboration.edits.needs_rotation():
            try:
                epoch = await asyncio.to_thread(live_collaboration.edits.rotate)
                live_collaboration.hub.submit(None, {"type": "ready", "epoch": epoch})
            except (psycopg.Error, PoolTimeout, TooManyRequests):
                logger.warning("Edit epoch rotation skipped")
        if iteration % 10 == 0:
            try:
                await asyncio.to_thread(cleanup)
            except (psycopg.Error, PoolTimeout, TooManyRequests):
                logger.warning("Expired session and edit cleanup skipped")


@asynccontextmanager
async def lifespan(app):
    validate_origins()
    # Finishing a request returns its connection. Separate these workers from
    # background DB work that can already be waiting for those connections.
    finisher = ThreadPoolExecutor(max_workers=4, thread_name_prefix="db-finish")
    app.state.transaction_finisher = finisher
    stop = Event()
    tasks = []
    try:
        await asyncio.to_thread(open_pool)
        await asyncio.to_thread(live_collaboration.edits.start)
        live_collaboration.hub.start()
        listener = asyncio.create_task(asyncio.to_thread(live_collaboration.hub.listen, stop))
        tasks = [asyncio.create_task(live_collaboration.hub.dispatch()), asyncio.create_task(maintenance())]
        yield
    finally:
        for task in tasks:
            task.cancel()
        stop.set()
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
            if "listener" in locals():
                await listener
        finally:
            finisher.shutdown()
            del app.state.transaction_finisher
            await asyncio.to_thread(close_pool)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


def database_error(exc: Exception):
    if isinstance(exc, (psycopg.errors.UniqueViolation, psycopg.errors.ForeignKeyViolation)):
        return JSONResponse({"detail": "A conflicting or related record exists"}, status_code=409)
    if isinstance(exc, (psycopg.errors.CheckViolation, psycopg.errors.NotNullViolation, psycopg.DataError)):
        return JSONResponse({"detail": "Values do not satisfy database constraints"}, status_code=400)
    logger.warning("Database operation failed: %s", type(exc).__name__)
    return JSONResponse({"detail": "Database operation unavailable"}, status_code=503)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # Pydantic errors can embed input values, including submitted passwords.
    return JSONResponse({"detail": "Invalid request"}, status_code=422)


@app.middleware("http")
async def protect_and_transact(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD"} and not origin_allowed(origin):
        response = JSONResponse({"detail": "Origin is not allowed"}, status_code=403)
    else:
        state = Transaction()
        token = transaction_state.set(state)
        commit = False
        try:
            response = await call_next(request)
            commit = response.status_code < 400
        except (psycopg.Error, PoolTimeout, TooManyRequests) as exc:
            response = database_error(exc)
        finally:
            try:
                await state.finish_request(commit, getattr(request.app.state, "transaction_finisher", None))
            except (psycopg.Error, PoolTimeout, TooManyRequests) as exc:
                response = database_error(exc)
            finally:
                transaction_state.reset(token)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive, nosnippet, noimageindex"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(roles.router)
app.include_router(masters.router)
app.include_router(reports.router)
app.include_router(live_collaboration.router)
app.include_router(collaborative.router)


@app.get("/")
def read_root():
    return {"message": "FastAPI is running"}


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/ready")
def readiness():
    execute("SELECT 1 FROM shared_boards LIMIT 1")
    return {"status": "ok"}
