import math
import os
import threading
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, status


PRODUCTION_FRONTEND_ORIGINS = {
    "https://restaurantai-1nh7.vercel.app",
    "https://restaurantai-orpin.vercel.app",
}


class AuthRateLimiter:
    """Small process-local fixed-window limiter; production multi-instance deployments need shared storage."""

    def __init__(self):
        self._windows: dict[tuple[str, str], tuple[float, int]] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._windows.clear()

    def check(self, action: str, request: Request, email: str) -> None:
        now = time.monotonic()
        identity = request.client.host if request.client else "unknown"
        if action == "login":
            limit, window = 10, 15 * 60
        else:
            limit, window = 5, 60 * 60
        keys = [(action, f"ip:{identity}"), (action, f"email:{email.strip().lower()}")]
        with self._lock:
            self._windows = {key: value for key, value in self._windows.items() if value[0] > now}
            retry_after = 0.0
            for key in keys:
                reset_at, count = self._windows.get(key, (now + window, 0))
                if count >= limit:
                    retry_after = max(retry_after, reset_at - now)
            if retry_after > 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many authentication attempts. Try again later.",
                    headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
                )
            for key in keys:
                reset_at, count = self._windows.get(key, (now + window, 0))
                self._windows[key] = (reset_at, count + 1)


auth_rate_limiter = AuthRateLimiter()


def allowed_origins() -> set[str]:
    origins = {
        origin.strip().rstrip("/")
        for origin in os.getenv("FRONTEND_ORIGIN", "http://localhost:3000,http://127.0.0.1:3000").split(",")
        if origin.strip()
    }
    origins.update(PRODUCTION_FRONTEND_ORIGINS)
    # Local Next.js development may be opened through either loopback hostname.
    # Keep these exact origins out of production, even when FRONTEND_ORIGIN is set.
    if os.getenv("APP_ENV", "development").strip().lower() in {"dev", "development", "local", "test"}:
        origins.update({"http://localhost:3000", "http://127.0.0.1:3000"})
    return origins


def _origin_from_referer(referer: str | None) -> str | None:
    if not referer:
        return None
    parsed = urlsplit(referer)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


async def csrf_origin_guard(request: Request, call_next):
    if request.url.path.startswith("/api/v1/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin") or _origin_from_referer(request.headers.get("referer"))
        has_session_cookie = bool(request.cookies.get("restaurantai_session"))
        auth_entrypoint = request.url.path in {"/api/v1/auth/register", "/api/v1/auth/login"}
        if origin is not None and origin.rstrip("/") not in allowed_origins():
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=403, content={"detail": "Request origin is not allowed."})
        if origin is None and (has_session_cookie or auth_entrypoint):
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=403, content={"detail": "An allowed Origin or Referer is required."})
    return await call_next(request)
