import logging
import os
import posixpath
import re
import time
import traceback

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
import threading

from app.api import approvals, auth, campaigns, dashboard, restaurants, menus, social, uploads, agents, operations, ai, workforce, platform
from app.auth import cookie_settings, get_current_user, jwt_secret
from app.security import allowed_origins, csrf_origin_guard

logger = logging.getLogger(__name__)

app = FastAPI(title="RestaurantAI API", version="0.3.0", description="Account-scoped restaurant marketing workspace with optional server-side AI generation and Meta publishing.")


def _is_development() -> bool:
    return os.getenv("APP_ENV", "development").strip().lower() in {"dev", "development", "local", "test"}


def _safe_traceback(exc: Exception) -> str:
    """Return a development traceback with configured credentials redacted."""
    value = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    for key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "META_APP_SECRET", "META_TOKEN_ENCRYPTION_KEY"):
        secret = os.getenv(key, "").strip()
        if secret:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"(?i)(Bearer\s+)[^\s,\"']+", r"\1[REDACTED]", value)
    return value


@app.middleware("http")
async def social_request_diagnostics(request: Request, call_next):
    started = time.perf_counter()
    is_social = request.url.path.startswith("/api/v1/social/")
    try:
        response = await call_next(request)
    except Exception as exc:
        if is_social and _is_development():
            duration_ms = (time.perf_counter() - started) * 1000
            logger.error(
                "Social API request failed method=%s path=%s duration_ms=%.1f exception_type=%s traceback=%s",
                request.method, request.url.path, duration_ms, type(exc).__name__, _safe_traceback(exc),
            )
        raise
    if is_social and _is_development():
        logger.info(
            "Social API request completed method=%s path=%s status=%s duration_ms=%.1f",
            request.method, request.url.path, response.status_code, (time.perf_counter() - started) * 1000,
        )
    return response


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # Development needs the traceback to diagnose unexpected failures. Production
    # logs only the path and exception class because provider errors can contain
    # credentials or user supplied campaign content.
    if _is_development():
        logger.error(
            "Unhandled API error path=%s exception_type=%s traceback=%s",
            request.url.path,
            type(exc).__name__,
            _safe_traceback(exc),
        )
    else:
        logger.error("Unhandled API error path=%s exception_type=%s", request.url.path, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": {"code": "internal_error", "message": "An unexpected server error occurred."}},
    )
cookie_settings()  # Fail startup if production cookie security settings are unsafe.
jwt_secret()  # Require an explicitly configured signing key in production.
app.add_middleware(CORSMiddleware, allow_origins=sorted(allowed_origins()), allow_credentials=True, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"], allow_headers=["Authorization", "Content-Type", "X-Campaign-Run-Id"])
app.middleware("http")(csrf_origin_guard)
app.include_router(restaurants.router, prefix="/api/v1", dependencies=[Depends(get_current_user)])
app.include_router(auth.router, prefix="/api/v1")
app.include_router(dashboard.router, prefix="/api/v1", dependencies=[Depends(get_current_user)])
app.include_router(campaigns.router, prefix="/api/v1", dependencies=[Depends(get_current_user)])
app.include_router(approvals.router, prefix="/api/v1", dependencies=[Depends(get_current_user)])
app.include_router(menus.router, prefix="/api/v1")
app.include_router(menus.public_router, prefix="/api/v1")
app.include_router(social.router, prefix="/api/v1")
app.include_router(uploads.router, prefix="/api/v1")
app.include_router(agents.router, prefix="/api/v1")
app.include_router(operations.router, prefix="/api/v1")
app.include_router(ai.router, prefix="/api/v1")
app.include_router(workforce.router, prefix="/api/v1")
app.include_router(platform.router, prefix="/api/v1")
upload_dir = Path(__file__).resolve().parent.parent / "uploads"
upload_dir.mkdir(parents=True, exist_ok=True)


class PublicUploads(StaticFiles):
    async def get_response(self, path: str, scope):
        # Generated images are served through the owner-checked API endpoint.
        # Keep the static media mount from bypassing that authorization check.
        normalized_path = posixpath.normpath(path.replace("\\", "/")).lstrip("/")
        if normalized_path == "generated-images" or normalized_path.startswith("generated-images/"):
            raise HTTPException(status_code=404, detail="Not found")
        return await super().get_response(path, scope)


app.mount("/uploads", PublicUploads(directory=upload_dir), name="uploads")

_scheduler_stop = threading.Event()
_scheduler_thread = None

def _scheduled_publish_loop():
    from app.api.social import publish_due_posts
    while not _scheduler_stop.wait(30):
        try:
            publish_due_posts()
        except Exception as exc:
            # A failed polling cycle is retried on the next interval. Do not log
            # the exception text because provider errors can contain secrets.
            logger.warning("Scheduled publishing poll failed exception_type=%s", type(exc).__name__)
            continue

@app.on_event("startup")
def start_social_scheduler():
    global _scheduler_thread
    if _scheduler_thread is None or not _scheduler_thread.is_alive():
        _scheduler_stop.clear()
        _scheduler_thread = threading.Thread(target=_scheduled_publish_loop, daemon=True, name="social-publisher")
        _scheduler_thread.start()

@app.on_event("shutdown")
def stop_social_scheduler():
    _scheduler_stop.set()

@app.get("/health", tags=["health"])
def health():
    return {"status": "ok", "service": "restaurantai-api"}
