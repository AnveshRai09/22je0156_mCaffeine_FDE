"""PO Approval Tool — FastAPI entrypoint.

M0: app skeleton, logging, friendly error handler and /health.
"""
import logging
import os
import sys

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stdout,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("po-tool")

DATABASE_URL = os.getenv("DATABASE_URL", "")
engine = create_engine(DATABASE_URL, pool_pre_ping=True) if DATABASE_URL else None

app = FastAPI(title="PEP Brands PO Tool")


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    # Full detail goes to the host's logs; the user only sees a friendly message.
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"error": "Something went wrong on our side. Please try again."},
    )


@app.get("/")
def root():
    return {"app": "PEP Brands PO Tool", "status": "running"}


@app.get("/health")
def health():
    """OK only when the app is up AND the database answers."""
    if engine is None:
        log.error("Health check failed: DATABASE_URL not set")
        return JSONResponse(status_code=503, content={"status": "error", "db": "not configured"})
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "db": "reachable"}
    except Exception as exc:  # noqa: BLE001
        log.error("Health check failed: database unreachable: %s", exc)
        return JSONResponse(status_code=503, content={"status": "error", "db": "unreachable"})
