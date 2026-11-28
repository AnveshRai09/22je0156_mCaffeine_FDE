"""PO Approval Tool — FastAPI entrypoint.

Pages (Jinja templates) call the JSON API in app/routes/api.py; all rules live server-side.
"""
from dotenv import load_dotenv

load_dotenv()  # local dev only; on Render the env vars are set in the dashboard

import logging  # noqa: E402
import os  # noqa: E402
import secrets  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse  # noqa: E402
from fastapi.templating import Jinja2Templates  # noqa: E402
from sqlalchemy import text  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.routes import api  # noqa: E402
from app.seed import init_db  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stdout,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("po-tool")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        init_db()
    except Exception:  # noqa: BLE001 — app still starts; /health will report the DB problem
        log.exception("Startup: could not initialise the database")
    yield


app = FastAPI(title="PEP Brands PO Tool", lifespan=lifespan)

session_secret = os.getenv("SESSION_SECRET")
if not session_secret:
    log.warning("SESSION_SECRET not set: using a random one (sessions reset on restart)")
    session_secret = secrets.token_urlsafe(32)
app.add_middleware(
    SessionMiddleware,
    secret_key=session_secret,
    session_cookie="po_session",
    max_age=8 * 3600,
    same_site="lax",
    https_only=os.getenv("COOKIE_SECURE", "0") == "1",
)

templates = Jinja2Templates(directory="app/templates")
app.include_router(api.router)


# ---------- logging + errors ----------

@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    ms = (time.perf_counter() - start) * 1000
    uid = request.session.get("uid") if "session" in request.scope else None
    log.info("%s %s -> %s (%.0f ms) uid=%s", request.method, request.url.path,
             response.status_code, ms, uid)
    return response


def _wants_html(request: Request) -> bool:
    return not request.url.path.startswith("/api") and "text/html" in request.headers.get("accept", "")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if _wants_html(request):
        if exc.status_code == 401:
            return RedirectResponse("/login", status_code=303)
        return templates.TemplateResponse(request, "error.html",
                                          {"code": exc.status_code, "message": _msg(exc.detail)},
                                          status_code=exc.status_code)
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


def _msg(detail) -> str:
    if isinstance(detail, dict):
        return detail.get("message", "Request failed.")
    return str(detail)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=400, content={"error": "The request is missing fields or has wrong types."})


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    # Full detail goes to the host's logs; the user only sees a friendly message.
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    msg = "Something went wrong on our side. Please try again in a moment."
    if _wants_html(request):
        return templates.TemplateResponse(request, "error.html", {"code": 500, "message": msg},
                                          status_code=500)
    return JSONResponse(status_code=500, content={"error": msg})


# ---------- health ----------

@app.get("/health")
def health():
    """OK only when the app is up AND the database answers."""
    if dbmod.engine is None:
        log.error("Health check failed: DATABASE_URL not set")
        return JSONResponse(status_code=503, content={"status": "error", "db": "not configured"})
    try:
        with dbmod.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "db": "reachable"}
    except Exception as exc:  # noqa: BLE001
        log.error("Health check failed: database unreachable: %s", exc)
        return JSONResponse(status_code=503, content={"status": "error", "db": "unreachable"})


# ---------- pages (thin: data comes from the API via fetch) ----------

@app.get("/", include_in_schema=False)
def home(request: Request):
    return RedirectResponse("/pos" if request.session.get("uid") else "/login", status_code=303)


@app.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {})


@app.get("/pos", response_class=HTMLResponse, include_in_schema=False)
def list_page(request: Request):
    if not request.session.get("uid"):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "list.html", {})


@app.get("/pos/new", response_class=HTMLResponse, include_in_schema=False)
def new_page(request: Request):
    if not request.session.get("uid"):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "po.html", {"po_id": None})


@app.get("/pos/{po_id}", response_class=HTMLResponse, include_in_schema=False)
def po_page(po_id: int, request: Request):
    if not request.session.get("uid"):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "po.html", {"po_id": po_id})
