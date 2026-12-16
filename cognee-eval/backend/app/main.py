import asyncio
import os
import time
import uuid
from contextlib import asynccontextmanager

from ai_trust_logging import correlation_id_var, get_logger
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import cognee_client
from app.routers import evaluate

logger = get_logger(__name__)

_raw_origins = os.environ.get("ALLOWED_ORIGINS", "")
_allowed_origins = [o.strip() for o in _raw_origins.split(",") if o.strip()]
if not _allowed_origins:
    raise RuntimeError(
        "ALLOWED_ORIGINS environment variable is not set or empty. "
        "Set it to a comma-separated list of allowed origins."
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.graph_ready = False
    cognee_client.setup_cognee()
    logger.info("startup.cognee_configured")
    # consistency_check() opens the Kuzu DB synchronously — run in a thread so
    # the event loop stays responsive, and cap it so a locked/huge snapshot can't
    # block lifespan indefinitely.
    # Timeout vs bad snapshot are handled differently:
    #   - Timeout: raise so the process exits and Kubernetes restarts it (transient).
    #   - ok=False: set graph_ready=False permanently; /health returns 503 and the
    #     pod stays NotReady until redeployed with a valid graphImage (not transient).
    _raw_timeout = os.environ.get("COGNEE_CONSISTENCY_TIMEOUT", "30")
    try:
        _CHECK_TIMEOUT = int(_raw_timeout)
    except ValueError:
        _CHECK_TIMEOUT = 0
    if _CHECK_TIMEOUT <= 0:
        raise RuntimeError(
            f"COGNEE_CONSISTENCY_TIMEOUT must be a positive integer (got {_raw_timeout!r})"
        )
    try:
        ok, detail = await asyncio.wait_for(
            asyncio.to_thread(cognee_client.consistency_check),
            timeout=_CHECK_TIMEOUT,
        )
    except TimeoutError:
        # Crash the process — Kubernetes will restart the container. A timeout is
        # transient (cold emptyDir, loaded node) and should not leave the pod
        # permanently NotReady, which restarting /health on 503 does not fix.
        raise RuntimeError(
            f"consistency_check timed out after {_CHECK_TIMEOUT}s — crashing so Kubernetes restarts"
        )
    app.state.graph_ready = ok
    if ok:
        logger.info("startup.graph_ready", extra={"detail": detail})
    else:
        logger.error("startup.graph_inconsistent", extra={"detail": detail})
    yield


app = FastAPI(
    title="Cognee Eval API",
    version="1.0.0",
    lifespan=lifespan,
    root_path=os.environ.get("ROOT_PATH", ""),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def logging_middleware(request: Request, call_next) -> Response:
    raw_id = request.headers.get("x-correlation-id", "").strip()
    correlation_id = raw_id if raw_id else str(uuid.uuid4())
    correlation_id_var.set(correlation_id)

    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "request.failed", extra={"method": request.method, "path": request.url.path}
        )
        raise

    duration_ms = round((time.perf_counter() - start) * 1000, 2)
    status = response.status_code
    log_extra = {
        "method": request.method,
        "path": request.url.path,
        "status": status,
        "duration_ms": duration_ms,
    }
    if status >= 500:
        logger.error("request.error", extra=log_extra)
    elif status >= 400:
        logger.warning("request.client_error", extra=log_extra)
    else:
        logger.info("request.completed", extra=log_extra)

    response.headers["x-correlation-id"] = correlation_id
    return response


app.include_router(evaluate.router, prefix="/v1")


@app.get("/livez")
async def livez() -> Response:
    """Liveness probe — always 200. The process is alive; Kubernetes should not restart it."""
    return JSONResponse({"status": "ok"})


@app.get("/health")
async def health() -> Response:
    # graph_ready is set once at startup by consistency_check(). If the snapshot
    # is missing or torn, this returns 503 permanently — the pod stays NotReady
    # and Kubernetes won't route traffic to it. A bad graph image must be fixed
    # by redeploying with a valid graphImage (no ingest path exists at runtime).
    # Liveness uses /livez (always 200) so this stable 503 never triggers a restart.
    if not getattr(app.state, "graph_ready", False):
        return JSONResponse(
            {"status": "not_ready", "reason": "graph snapshot missing or inconsistent"},
            status_code=503,
        )
    return JSONResponse({"status": "ok"})
