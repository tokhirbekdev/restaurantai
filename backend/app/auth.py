import base64
import hashlib
import json
import hmac
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User, UserSession

SESSION_COOKIE = "restaurantai_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 14
JWT_ISSUER = "restaurantai-api"
_DEVELOPMENT_JWT_SECRET = "restaurantai-local-development-signing-key-change-before-production"
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SCRYPT_N = 1 << 14
SCRYPT_R = 8
SCRYPT_P = 5
LEGACY_SCRYPT = (1 << 14, 8, 1)
_cleanup_lock = threading.Lock()
_last_session_cleanup = 0.0


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=64, maxmem=64 * 1024 * 1024)
    encode = lambda value: base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${encode(salt)}${encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n_text, r_text, p_text, salt_text, digest_text = encoded.split("$")
        n, r, p = int(n_text), int(r_text), int(p_text)
        if algorithm != "scrypt" or (n, r, p) not in {LEGACY_SCRYPT, (SCRYPT_N, SCRYPT_R, SCRYPT_P)}:
            return False
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        salt = decode(salt_text)
        expected = decode(digest_text)
        if len(salt) != 16 or len(expected) != 64:
            return False
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected), maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, OverflowError):
        return False


def needs_password_rehash(encoded: str) -> bool:
    try:
        algorithm, n, r, p, *_ = encoded.split("$")
        return algorithm != "scrypt" or (int(n), int(r), int(p)) != (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    except (ValueError, TypeError):
        return True


def cookie_settings() -> dict[str, object]:
    environment = os.getenv("APP_ENV", "development").strip().lower()
    production = environment in {"prod", "production"}
    secure_value = os.getenv("AUTH_COOKIE_SECURE")
    secure = secure_value.strip().lower() in {"1", "true", "yes"} if secure_value is not None else production
    if production and not secure:
        raise RuntimeError("AUTH_COOKIE_SECURE must be enabled when APP_ENV is production.")
    same_site = os.getenv("AUTH_COOKIE_SAMESITE", "lax").strip().lower()
    if same_site not in {"lax", "strict", "none"}:
        raise RuntimeError("AUTH_COOKIE_SAMESITE must be lax, strict, or none.")
    if same_site == "none" and not secure:
        raise RuntimeError("SameSite=None requires Secure cookies.")
    return {"secure": secure, "samesite": same_site}


def jwt_secret() -> bytes:
    environment = os.getenv("APP_ENV", "development").strip().lower()
    configured = os.getenv("JWT_SECRET_KEY", "").strip()
    production = environment in {"prod", "production"}
    if not configured:
        if production:
            raise RuntimeError("JWT_SECRET_KEY must be configured when APP_ENV is production.")
        configured = _DEVELOPMENT_JWT_SECRET
    secret = configured.encode("utf-8")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 32 characters.")
    if production and (configured == _DEVELOPMENT_JWT_SECRET or configured.lower().startswith("replace-with-")):
        raise RuntimeError("Replace the development/example JWT_SECRET_KEY with a unique production secret.")
    return secret


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def create_access_token(user_id: int, *, now: datetime | None = None) -> str:
    issued_at = now or datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(seconds=SESSION_MAX_AGE)
    claims = {
        "sub": str(user_id),
        "iss": JWT_ISSUER,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": secrets.token_urlsafe(24),
    }
    header = {"alg": "HS256", "typ": "JWT"}
    signing_input = f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}.{_b64url(json.dumps(claims, separators=(',', ':')).encode())}"
    signature = hmac.new(jwt_secret(), signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(signature)}"


def decode_access_token(token: str) -> dict[str, object] | None:
    try:
        encoded_header, encoded_claims, encoded_signature = token.split(".")
        signing_input = f"{encoded_header}.{encoded_claims}"
        expected = hmac.new(jwt_secret(), signing_input.encode("ascii"), hashlib.sha256).digest()
        signature = base64.urlsafe_b64decode(encoded_signature + "=" * (-len(encoded_signature) % 4))
        if not hmac.compare_digest(expected, signature):
            return None
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        header = json.loads(decode(encoded_header))
        claims = json.loads(decode(encoded_claims))
        if header != {"alg": "HS256", "typ": "JWT"} or not isinstance(claims, dict):
            return None
        now = int(datetime.now(timezone.utc).timestamp())
        if (claims.get("iss") != JWT_ISSUER or not isinstance(claims.get("sub"), str)
                or not claims["sub"].isdigit() or not isinstance(claims.get("iat"), int)
                or not isinstance(claims.get("exp"), int) or claims["exp"] <= now
                or claims["iat"] > now + 60 or not isinstance(claims.get("jti"), str)):
            return None
        return claims
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError, OverflowError):
        return None


def issue_session(user: User, db: Session, response) -> str:
    token = create_access_token(user.id)
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=SESSION_MAX_AGE)
    db.add(UserSession(token_hash=hashlib.sha256(token.encode("ascii")).hexdigest(), user_id=user.id, expires_at=expires_at))
    db.commit()
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        path="/",
        **cookie_settings(),
    )
    return token


def clear_expired_sessions(db: Session, *, force: bool = False) -> None:
    global _last_session_cleanup
    now_monotonic = time.monotonic()
    with _cleanup_lock:
        if not force and now_monotonic - _last_session_cleanup < 300:
            return
        _last_session_cleanup = now_monotonic
    now = datetime.now(timezone.utc)
    result = db.execute(delete(UserSession).where(UserSession.expires_at <= now))
    if result.rowcount:
        db.commit()
    else:
        db.rollback()


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User:
    clear_expired_sessions(db)
    session_token = request.cookies.get(SESSION_COOKIE)
    if not session_token:
        authorization = request.headers.get("authorization", "")
        scheme, _, bearer = authorization.partition(" ")
        if scheme.lower() == "bearer" and bearer.strip():
            session_token = bearer.strip()
    if not session_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated.")
    claims = decode_access_token(session_token)
    if claims is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated.")
    token_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    session = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash))
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated.")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if session.expires_at.replace(tzinfo=None) <= now:
        db.delete(session)
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated.")
    user = db.get(User, session.user_id)
    if user is None or str(user.id) != claims["sub"] or not user.is_active or not user.email_verified:
        db.delete(session)
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated.")
    return user


def get_optional_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User | None:
    """Return the authenticated user when a valid session is present."""
    try:
        return get_current_user(request, db)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            return None
        raise
