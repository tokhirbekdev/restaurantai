import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import traceback
import math
from pathlib import Path
from io import BytesIO
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from PIL import Image
from google import genai
from google.genai import types as genai_types
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.auth import get_current_user, jwt_secret
from app.database import get_db, SessionLocal
from app.models.restaurant import GeneratedImage, MenuItem, MetaOAuthState, Restaurant, SocialConnection, SocialPost
from app.models.user import User
from app.api.workforce import accessible_restaurant_ids, restaurant_scope
from app.agents.providers import ProviderError, get_provider
from app.agents.service import AIService
from app.agents.definitions import AGENT_DEFINITIONS

router = APIRouter(prefix="/social", tags=["social media"])
logger = logging.getLogger(__name__)
GRAPH_ROOT = "https://graph.facebook.com"


def _safe_diagnostic_value(value) -> str | None:
    """Keep provider diagnostics to short machine codes, never free-form text."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        return value
    return None


class InstagramOAuthAccessLogFilter(logging.Filter):
    """Keep Meta authorization codes and state out of standard Uvicorn access logs."""
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            path = args[2]
            if isinstance(path, str) and path.startswith((
                "/api/v1/social/instagram/callback?", "/api/v1/social/meta/callback?",
            )):
                safe_args = list(args)
                safe_args[2] = path.split("?", 1)[0]
                record.args = tuple(safe_args)
        return True


access_logger = logging.getLogger("uvicorn.access")
if not any(isinstance(item, InstagramOAuthAccessLogFilter) for item in access_logger.filters):
    access_logger.addFilter(InstagramOAuthAccessLogFilter())


class PostIn(BaseModel):
    restaurant_id: int
    platform: str = Field(pattern="^(instagram|facebook)$")
    caption: str = Field(default="", max_length=5000)
    image_url: str = Field(default="", max_length=2000)
    scheduled_at: str = Field(default="", max_length=40)


class PageSelection(BaseModel):
    page_id: str = Field(min_length=1, max_length=100)
    instagram_id: str = Field(default="", max_length=100)


class ImageGenerationIn(BaseModel):
    restaurant_id: int
    platform: str = Field(pattern="^(instagram|facebook)$")
    prompt: str = Field(default="", max_length=1000)
    style: str = Field(pattern="^(professional_food_photography|cinematic|minimalist|luxury_restaurant|instagram_marketing)$")
    aspect_ratio: str = Field(pattern="^(1:1|4:5|16:9)$")


GENERATED_IMAGE_DIR = Path(__file__).resolve().parents[2] / "uploads" / "generated-images"
IMAGE_MODEL = "gemini-3.1-flash-image"
IMAGE_GENERATION_TIMEOUT_SECONDS = 180
IMAGE_STYLES = {
    "professional_food_photography": "professional food photography, natural appetizing lighting, crisp realistic detail",
    "cinematic": "cinematic restaurant food photography, dramatic directional light, rich but natural color",
    "minimalist": "minimalist food photography, clean composition, restrained props, generous negative space",
    "luxury_restaurant": "luxury restaurant campaign photography, refined plating, elegant materials and warm premium lighting",
    "instagram_marketing": "scroll-stopping Instagram food campaign photography, vivid appetizing detail and polished composition",
}


def _redact_gemini_diagnostic(value: object, api_key: str) -> str:
    """Keep provider diagnostics useful without leaking credentials into logs."""
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    if api_key:
        text = text.replace(api_key, "[REDACTED]")
    text = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[REDACTED]", text)
    text = re.sub(r"(?i)Bearer\s+[^\s,\"']+", "Bearer [REDACTED]", text)
    secret_name = r"(?:api[_-]?key|key|access[_-]?token|client[_-]?secret|secret)"
    text = re.sub(rf"(?i)([\"']?{secret_name}[\"']?\s*:\s*)[\"'][^\"']*[\"']", r"\1[REDACTED]", text)
    text = re.sub(rf"(?i)({secret_name}\s*[=:]\s*)[^\s,}}\"']+", r"\1[REDACTED]", text)
    return text[:4000]


def _redact_gemini_traceback(exc: Exception, api_key: str) -> str:
    """Keep complete development tracebacks while removing common secret forms."""
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    if api_key:
        text = text.replace(api_key, "[REDACTED]")
    text = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[REDACTED]", text)
    text = re.sub(r"(?i)Bearer\s+[^\s,\"']+", "Bearer [REDACTED]", text)
    text = re.sub(r"(?i)([\"']?(?:api[_-]?key|key|access[_-]?token|client[_-]?secret|secret)[\"']?\s*[:=]\s*)[\"'][^\"']*[\"']", r"\1[REDACTED]", text)
    return text


def _gemini_error_diagnostics(exc: Exception, api_key: str) -> tuple[str, str]:
    response = getattr(exc, "response", None)
    response_body = getattr(response, "text", None) if response is not None else None
    if callable(response_body):
        response_body = response_body()

    details = getattr(exc, "details", None)
    if not response_body and details is not None:
        response_body = json.dumps(details, ensure_ascii=False, default=str)
    elif not response_body:
        response_body = str(getattr(exc, "message", str(exc)))

    provider_message = getattr(exc, "message", None)
    try:
        payload = json.loads(response_body)
        error_payload = payload.get("error", payload) if isinstance(payload, dict) else {}
        if isinstance(error_payload, dict):
            provider_message = error_payload.get("message") or provider_message
    except (TypeError, ValueError):
        pass

    return (
        _redact_gemini_diagnostic(provider_message or response_body, api_key),
        _redact_gemini_diagnostic(response_body, api_key),
    )


def _is_gemini_timeout(exc: Exception) -> bool:
    pending = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, (TimeoutError, httpx.TimeoutException)):
            return True
        if "timeout" in type(current).__name__.lower() or type(current).__name__ == "ContinuationInterruptedError":
            return True
        for nested in (current.__cause__, current.__context__):
            if isinstance(nested, Exception):
                pending.append(nested)
    return False


def meta_configured() -> bool:
    return all(os.getenv(key, "").strip() for key in ("META_APP_ID", "META_APP_SECRET", "META_REDIRECT_URL", "META_GRAPH_API_VERSION"))


def instagram_login_configured() -> bool:
    return all(os.getenv(key, "").strip() for key in (
        "META_APP_ID", "META_APP_SECRET", "META_INSTAGRAM_UNIFIED_CONFIG_ID",
        "META_INSTAGRAM_REDIRECT_URL", "META_GRAPH_API_VERSION",
    ))


def graph_version() -> str:
    return os.getenv("META_GRAPH_API_VERSION", "").strip().strip("/")


def graph_url(path: str) -> str:
    return f"{GRAPH_ROOT}/{graph_version()}/{path.lstrip('/')}"


def token_cipher() -> AESGCM:
    secret = (os.getenv("META_TOKEN_ENCRYPTION_KEY", "").strip()
              or os.getenv("META_APP_SECRET", "").strip()
              or "")
    if not secret:
        raise RuntimeError("Meta token encryption is not configured.")
    return AESGCM(hashlib.sha256(("RestaurantAI Meta token storage:" + secret).encode()).digest())


def encrypt_token(value: str) -> str:
    if not value:
        return ""
    nonce = os.urandom(12)
    return base64.urlsafe_b64encode(nonce + token_cipher().encrypt(nonce, value.encode(), None)).decode()


def decrypt_token(value: str) -> str:
    if not value:
        return ""
    try:
        decoded = base64.urlsafe_b64decode(value.encode())
        return token_cipher().decrypt(decoded[:12], decoded[12:], None).decode()
    except Exception as exc:
        raise HTTPException(503, "Meta token storage key changed or the saved token cannot be decrypted. Reconnect Meta.") from exc


def get_owned_restaurant(db, restaurant_id, user, permission="social.manage"):
    row, _ = restaurant_scope(db, restaurant_id, user, permission)
    return row


def serialize(row):
    return {"id": row.id, "restaurant_id": row.restaurant_id, "platform": row.platform, "caption": row.caption,
            "image_url": row.image_url, "scheduled_at": row.scheduled_at, "status": row.status,
            "approved_at": row.approved_at.isoformat() if row.approved_at else None,
            "published_at": row.published_at.isoformat() if row.published_at else None,
            "platform_post_id": row.platform_post_id, "api_error": row.api_error,
            "created_at": row.created_at.isoformat()}


def connection_status(connection: SocialConnection | None) -> dict:
    ready = meta_configured()
    fb = bool(connection and connection.page_id and connection.page_token)
    ig = bool(connection and connection.instagram_id and (connection.instagram_token or connection.page_token))
    ig_token_expiry = connection.instagram_token_expires_at if connection else None
    fb_token_expiry = (connection.page_token_expires_at or connection.user_token_expires_at) if connection else None
    if fb_token_expiry and fb_token_expiry.tzinfo is None:
        fb_token_expiry = fb_token_expiry.replace(tzinfo=timezone.utc)
    fb_token_expired = bool(fb_token_expiry and fb_token_expiry <= datetime.now(timezone.utc))
    if ig_token_expiry and ig_token_expiry.tzinfo is None:
        ig_token_expiry = ig_token_expiry.replace(tzinfo=timezone.utc)
    token_expired = bool(connection and connection.instagram_token and ig_token_expiry and ig_token_expiry <= datetime.now(timezone.utc))
    if not ready:
        status, message = "setup_required", "Meta publishing is not configured yet. Add the Meta App ID, App Secret, redirect URL, and Graph API version on the backend."
    elif not connection or not connection.user_token:
        status, message = "not_connected", "Connect Meta to choose a Facebook Page and its linked Instagram Professional account."
    elif not fb:
        status, message = "choose_page", "Meta is connected. Select a Facebook Page to enable publishing."
    else:
        status, message = "connected", "Connected and ready to publish."
    ig_message = ("Connected and ready to publish." if ig else
                  "No Instagram Professional account is linked to the selected Page." if fb else
                  "Connect an Instagram Professional account with Unified Login.")
    if connection and connection.instagram_token:
        if ig_token_expiry:
            ig_message += f" Instagram access token expires at {ig_token_expiry.isoformat()}."
        else:
            ig_message += " Meta did not return token expiry metadata; validity will be determined by Graph API responses."
        if token_expired:
            ig_message += " Reconnect Instagram to restore publishing."
    return {
        "facebook": {"connected": fb, "status": status if fb else ("setup_required" if not ready else "not_connected" if not connection or not connection.user_token else "choose_page"),
                     "account": connection.page_name if fb else None, "id": connection.page_id if fb else None, "message": message},
        "instagram": {"connected": ig, "status": "connected" if ig else ("setup_required" if not (instagram_login_configured() or ready) else "not_connected"),
                      "account": f"@{connection.instagram_username}" if ig and connection.instagram_username else "Linked Instagram account" if ig else None,
                      "id": connection.instagram_id if ig else None,
                      "message": ig_message},
        "instagram_token_expiry_status": "expired" if token_expired else "known" if ig_token_expiry else "unknown" if connection and connection.instagram_token else None,
        "facebook_token_expiry_status": "expired" if fb_token_expired else "known" if fb_token_expiry else "unknown" if connection and connection.user_token else None,
        "configured": ready,
        "instagram_configured": instagram_login_configured(),
        "page_selected": fb,
        "meta_authorized": bool(connection and connection.user_token),
    }


def meta_request(method: str, path: str, *, params=None, data=None, timeout=25) -> dict:
    try:
        response = httpx.request(method, graph_url(path), params=params, data=data, timeout=timeout)
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError("Could not reach Meta Graph API. Check the backend network and try again.") from exc
    if response.is_error or "error" in payload:
        error = payload.get("error", {})
        message = str(error.get("message") or "Meta rejected the request.")
        for values in (params or {}, data or {}):
            for key, secret in values.items():
                if secret and ("token" in key.lower() or "secret" in key.lower() or key.lower() == "code"):
                    message = message.replace(str(secret), "[redacted]")
        raise RuntimeError(message[:1000])
    return payload


OAUTH_STATE_TTL_SECONDS = 600


def create_oauth_state(db: Session, user_id: int, purpose: str) -> str:
    if purpose not in {"facebook", "instagram_business"}:
        raise ValueError("Unsupported Meta OAuth state purpose.")
    nonce = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=OAUTH_STATE_TTL_SECONDS)
    db.execute(delete(MetaOAuthState).where(MetaOAuthState.expires_at <= datetime.now(timezone.utc)))
    db.add(MetaOAuthState(
        nonce_hash=hashlib.sha256(nonce.encode("ascii")).hexdigest(),
        user_id=user_id,
        purpose=purpose,
        expires_at=expires_at,
    ))
    db.commit()
    body = json.dumps({
        "user_id": user_id,
        "purpose": purpose,
        "expires": int(expires_at.timestamp()),
        "nonce": nonce,
    }, separators=(",", ":")).encode()
    encoded = base64.urlsafe_b64encode(body).decode().rstrip("=")
    signature = hmac.new(jwt_secret(), encoded.encode(), hashlib.sha256).digest()
    return encoded + "." + base64.urlsafe_b64encode(signature).decode().rstrip("=")


def verify_state(value: str, db: Session, purpose: str) -> int:
    try:
        encoded, provided = value.split(".", 1)
        expected = base64.urlsafe_b64encode(hmac.new(jwt_secret(), encoded.encode(), hashlib.sha256).digest()).decode().rstrip("=")
        if not hmac.compare_digest(expected, provided):
            raise ValueError
        body = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        user_id = int(body["user_id"])
        nonce = str(body["nonce"])
        expires = int(body["expires"])
        if body.get("purpose") != purpose or expires <= time.time() or not nonce:
            raise ValueError
        now = datetime.now(timezone.utc)
        nonce_hash = hashlib.sha256(nonce.encode("ascii")).hexdigest()
        consumed = db.execute(update(MetaOAuthState).where(
            MetaOAuthState.nonce_hash == nonce_hash,
            MetaOAuthState.user_id == user_id,
            MetaOAuthState.purpose == purpose,
            MetaOAuthState.expires_at > now,
            MetaOAuthState.consumed_at.is_(None),
        ).values(consumed_at=now))
        if consumed.rowcount != 1 or not db.get(User, user_id):
            db.rollback()
            raise ValueError
        # Commit before the provider exchange so a callback cannot be replayed
        # even if Meta or a later database write fails.
        db.commit()
        return user_id
    except Exception as exc:
        db.rollback()
        raise HTTPException(400, "Meta authorization expired or was invalid. Start the connection again.") from exc


def require_social_manager(db: Session, user: User) -> None:
    if not accessible_restaurant_ids(db, user, "social.manage"):
        raise HTTPException(403, "You do not have permission to manage social connections.")


def callback_redirect(frontend: str, *, error_code: str | None = None, success: str | None = None):
    target = f"{frontend}/?section=Social%20Media"
    if error_code:
        return RedirectResponse(target + "&meta_error=" + error_code)
    if success:
        return RedirectResponse(target + "&" + success + "=1")
    return RedirectResponse(target)


def connection_for(db: Session, user_id: int) -> SocialConnection | None:
    return db.scalar(select(SocialConnection).where(SocialConnection.owner_user_id == user_id))


def token_expired(expires_at: datetime | None) -> bool:
    if not expires_at:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


def _token_expiry_from_response(response: dict, *, now: datetime | None = None) -> datetime | None:
    """Read only explicit Meta expiry metadata; absent/invalid values stay unknown."""
    now = now or datetime.now(timezone.utc)
    expires_at = response.get("expires_at")
    if isinstance(expires_at, (int, float)) and not isinstance(expires_at, bool) and math.isfinite(expires_at) and expires_at > 0:
        try:
            return datetime.fromtimestamp(expires_at, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    expires_in = response.get("expires_in")
    if isinstance(expires_in, (int, float, str)) and not isinstance(expires_in, bool):
        try:
            seconds = float(expires_in)
        except (TypeError, ValueError):
            return None
        if math.isfinite(seconds) and seconds >= 0:
            try:
                return now + timedelta(seconds=seconds)
            except OverflowError:
                return None
    return None


def _instagram_account_from_token(token_response: dict, access_token: str) -> dict | None:
    """Resolve an Instagram asset assigned to the Unified Login user token."""
    assigned = meta_request("GET", "me/assigned_instagram_accounts", params={
        "fields": "id,username", "access_token": access_token,
    })
    accounts = assigned.get("data", []) if isinstance(assigned, dict) else []
    if not isinstance(accounts, list):
        return None
    account = next((item for item in accounts if isinstance(item, dict) and item.get("id")), None)
    if not account:
        return None
    return {"id": str(account["id"]), "username": str(account.get("username") or "")}


def _instagram_business_identity(access_token: str) -> dict:
    identity = meta_request("GET", "me", params={
        "fields": "id,client_business_id", "access_token": access_token,
    })
    if not isinstance(identity, dict) or not identity.get("id") or not identity.get("client_business_id"):
        raise RuntimeError("Meta did not return the client business identity required for Instagram token management.")
    return {"system_user_id": str(identity["id"]), "client_business_id": str(identity["client_business_id"])}


def _signed_generated_image_signature(image_id: str, expires: int) -> str:
    payload = f"instagram-publish-image:{image_id}:{expires}".encode("utf-8")
    return hmac.new(jwt_secret(), payload, hashlib.sha256).hexdigest()


def _public_backend_origin() -> str:
    origin = os.getenv("BACKEND_PUBLIC_URL", "").strip().rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.netloc or parsed.path not in {"", "/"}:
        raise RuntimeError("Set BACKEND_PUBLIC_URL to the externally reachable HTTPS backend origin so Meta can fetch this image.")
    return origin


def validate_generated_image_reference(image_url: str, restaurant_id: int, db: Session, user: User) -> None:
    prefix = "/api/v1/social/images/"
    if not image_url.startswith(prefix):
        return
    image_id = image_url[len(prefix):]
    if not image_id or "/" in image_id:
        raise HTTPException(404, "Generated image not found")
    image = db.scalar(select(GeneratedImage).where(
        GeneratedImage.id == image_id,
        GeneratedImage.owner_user_id == user.id,
        GeneratedImage.restaurant_id == restaurant_id,
    ))
    if not image:
        raise HTTPException(404, "Generated image not found")


def generate_image_asset(db: Session, user: User, restaurant: Restaurant, generation_prompt: str,
                         style: str, aspect_ratio: str) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(503, {
            "message": "AI image generation is not configured. Set GEMINI_API_KEY in the backend environment and restart the API.",
            "category": "configuration",
        })

    try:
        client = genai.Client(
            api_key=api_key,
            http_options=genai_types.HttpOptions(
                timeout=IMAGE_GENERATION_TIMEOUT_SECONDS * 1000,
                retry_options=genai_types.HttpRetryOptions(attempts=1),
            ),
        )
        interaction = client.interactions.create(
            model=IMAGE_MODEL,
            input=generation_prompt,
            response_modalities=["image"],
            response_format={"type": "image", "aspect_ratio": aspect_ratio},
            timeout=IMAGE_GENERATION_TIMEOUT_SECONDS,
        )
        generated_image = interaction.output_image
        if not generated_image or not generated_image.data:
            raise ValueError("Gemini returned no image data")
        image_data = base64.b64decode(generated_image.data, validate=True)
        media_type = (generated_image.mime_type or "image/png").lower()
        image_types = {
            "image/png": (b"\x89PNG\r\n\x1a\n", ".png"),
            "image/jpeg": (b"\xff\xd8\xff", ".jpg"),
            "image/webp": (b"RIFF", ".webp"),
        }
        if media_type not in image_types or not image_data.startswith(image_types[media_type][0]):
            raise ValueError("Gemini returned an unsupported or invalid image")
        if media_type == "image/webp" and image_data[8:12] != b"WEBP":
            raise ValueError("Gemini returned an invalid image")
        expected_format = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}[media_type]
        try:
            with Image.open(BytesIO(image_data)) as decoded_image:
                if decoded_image.format != expected_format or decoded_image.width < 1 or decoded_image.height < 1:
                    raise ValueError("Gemini returned an invalid image")
                decoded_image.verify()
        except Exception:
            raise ValueError("Gemini returned an invalid image") from None
        extension = image_types[media_type][1]
    except Exception as exc:
        response = getattr(exc, "response", None)
        status_code = (getattr(exc, "status_code", None) or getattr(exc, "code", None)
                       or getattr(response, "status_code", None))
        status_code = status_code if isinstance(status_code, int) else None
        error_text = str(exc).lower()
        if (any(term in error_text for term in ("api key not valid", "api_key_invalid", "invalid api key", "unauthenticated"))
                or status_code in {401, 403}):
            message, category = "Gemini rejected the image generation credentials or access. Check GEMINI_API_KEY and model access.", "authentication"
        elif status_code == 404 or ("model" in error_text and any(term in error_text for term in ("not found", "not supported", "unknown"))):
            message, category = "The configured Gemini image model is unavailable. Check image model access and configuration.", "invalid_model"
        elif status_code == 400:
            message, category = "Gemini rejected the image request. Check the image generation request parameters.", "invalid_request"
        elif status_code == 429 and any(term in error_text for term in ("quota", "billing", "resource_exhausted")):
            message, category = "Gemini image generation quota is exhausted. Check Gemini API billing or quota, then try again.", "quota"
        elif status_code == 429:
            message, category = "Gemini image generation rate limit reached. Try again shortly.", "rate_limit"
        elif status_code in {408, 504} or _is_gemini_timeout(exc):
            message, category = "Gemini image generation timed out. Try again shortly.", "timeout"
        elif status_code is not None and status_code >= 500:
            message, category = "Gemini image generation is temporarily unavailable. Try again shortly.", "temporary"
        elif isinstance(exc, (httpx.RequestError,)) or type(exc).__name__ in {"APIConnectionError", "ConnectError"}:
            message, category = "Gemini could not be reached for image generation. Try again shortly.", "temporary"
        elif isinstance(exc, ValueError):
            message, category = "Gemini did not return a usable image. Try again shortly.", "provider_response"
        else:
            message, category = "Gemini could not complete image generation. Try again shortly.", "provider_error"
        provider_message, provider_body = _gemini_error_diagnostics(exc, api_key)
        logger.warning(
            "Gemini image generation failed (category=%s, status=%s, provider_message=%s, provider_response=%s).",
            category,
            status_code,
            provider_message,
            provider_body,
        )
        if os.getenv("APP_ENV", "development").strip().lower() in {"dev", "development", "local", "test"}:
            logger.error(
                "Gemini image generation traceback=%s",
                _redact_gemini_traceback(exc, api_key),
            )
        status = 504 if category == "timeout" else 503
        raise HTTPException(status, {"message": message, "category": category}) from None

    image_id = uuid4().hex
    file_name = f"{image_id}{extension}"
    image_path = GENERATED_IMAGE_DIR / file_name
    try:
        GENERATED_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(image_data)
        row = GeneratedImage(id=image_id, restaurant_id=restaurant.id, owner_user_id=user.id,
                             file_name=file_name, media_type=media_type, prompt=generation_prompt,
                             style=style, aspect_ratio=aspect_ratio)
        db.add(row)
        db.commit()
    except Exception as exc:
        db.rollback()
        try:
            image_path.unlink(missing_ok=True)
        except OSError:
            pass
        environment = os.getenv("APP_ENV", "development").strip().lower()
        if environment in {"dev", "development", "local", "test"}:
            logger.error(
                "Generated image persistence failed path=%s exception_type=%s",
                image_path,
                type(exc).__name__,
                exc_info=(type(exc), exc, exc.__traceback__),
            )
        else:
            logger.error("Generated image persistence failed exception_type=%s", type(exc).__name__)
        raise HTTPException(500, "The generated image could not be saved. Try again.") from exc
    return {"id": image_id, "image_url": f"/api/v1/social/images/{image_id}", "media_type": media_type,
            "provider": "gemini", "model": IMAGE_MODEL, "style": style, "aspect_ratio": aspect_ratio}


@router.post("/generate-image")
def generate_image(payload: ImageGenerationIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = get_owned_restaurant(db, payload.restaurant_id, user)
    menu = db.scalars(select(MenuItem).where(
        MenuItem.restaurant_id == restaurant.id, MenuItem.available.is_(True)
    )).all()
    menu_context = ", ".join(item.name for item in menu[:12])
    prompt_parts = [
        f"Create one original, professional food marketing image for {restaurant.name}, a {restaurant.restaurant_type}.",
        f"Restaurant description: {restaurant.description or 'not provided'}.",
        f"Location: {restaurant.location or 'not provided'}. Brand tone: {restaurant.brand_tone or 'welcoming and appetizing'}.",
        f"Selected social platform: {payload.platform.title()}. Visual style: {IMAGE_STYLES[payload.style]}.",
        f"Compose the image in an exact {payload.aspect_ratio} aspect ratio, with no text, logos, watermarks, or fabricated menu text.",
    ]
    if menu_context:
        prompt_parts.append(f"Use these available menu items as visual inspiration: {menu_context}.")
    if payload.prompt.strip():
        prompt_parts.append(f"Owner's creative direction: {payload.prompt.strip()}")
    return generate_image_asset(db, user, restaurant, " ".join(prompt_parts), payload.style, payload.aspect_ratio)


@router.get("/images/{image_id}")
def get_generated_image(image_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.scalar(select(GeneratedImage).where(
        GeneratedImage.id == image_id, GeneratedImage.owner_user_id == user.id,
    ))
    if not row:
        raise HTTPException(404, "Image not found")
    image_path = GENERATED_IMAGE_DIR / row.file_name
    if not image_path.is_file():
        raise HTTPException(404, "Image file not found")
    return FileResponse(image_path, media_type=row.media_type, filename=row.file_name, content_disposition_type="inline",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/publish-images/{image_id}")
def get_signed_publish_image(image_id: str, expires: int, signature: str, db: Session = Depends(get_db)):
    now = int(time.time())
    expected = _signed_generated_image_signature(image_id, expires)
    if expires < now or expires > now + 7200 or not hmac.compare_digest(expected, signature):
        raise HTTPException(404, "Image not found")
    row = db.get(GeneratedImage, image_id)
    if not row:
        raise HTTPException(404, "Image not found")
    image_path = GENERATED_IMAGE_DIR / row.file_name
    if not image_path.is_file():
        raise HTTPException(404, "Image not found")
    try:
        with Image.open(image_path) as source:
            source.load()
            converted = source.convert("RGB")
            output = BytesIO()
            converted.save(output, format="JPEG", quality=92, optimize=True)
    except Exception:
        raise HTTPException(415, "This image cannot be prepared for Instagram publishing.") from None
    return Response(output.getvalue(), media_type="image/jpeg", headers={
        "Cache-Control": "public, max-age=600", "X-Content-Type-Options": "nosniff",
    })


@router.get("/connections")
def connections(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    status = connection_status(connection_for(db, user.id))
    logger.info(
        "social_connections_status instagram_connected=%s instagram_configured=%s instagram_token_expiry=%s",
        status["instagram"]["connected"], status["instagram_configured"], status["instagram_token_expiry_status"],
    )
    return status


@router.get("/instagram/connect")
def instagram_connect(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_social_manager(db, user)
    if not instagram_login_configured():
        raise HTTPException(503, "Instagram Unified Login is not configured on the backend.")
    state = create_oauth_state(db, user.id, "instagram_business")
    params = {"client_id": os.environ["META_APP_ID"].strip(),
              "config_id": os.environ["META_INSTAGRAM_UNIFIED_CONFIG_ID"].strip(),
              "redirect_uri": os.environ["META_INSTAGRAM_REDIRECT_URL"].strip(),
              "response_type": "code", "display": "popup",
              "override_default_response_type": "true", "state": state}
    return {"authorization_url": f"https://www.facebook.com/{graph_version()}/dialog/oauth?{urlencode(params)}"}


@router.get("/instagram/callback")
def instagram_callback(code: str | None = None, state: str = "", error: str | None = None,
                      error_description: str | None = None, db: Session = Depends(get_db)):
    frontend = os.getenv("FRONTEND_PUBLIC_URL", "http://localhost:3000").rstrip("/")
    stage = "state_validation"
    try:
        user_id = verify_state(state, db, "instagram_business")
    except HTTPException:
        logger.warning("instagram_oauth_callback_failed stage=state_validation reason=invalid_or_expired_state")
        return callback_redirect(frontend, error_code="invalid_state")
    if error or not code:
        reason = "provider_denied" if error else "missing_code"
        logger.info(
            "instagram_oauth_callback_stopped stage=authorization reason=%s provider_error=%s",
            reason, _safe_diagnostic_value(error),
        )
        return callback_redirect(frontend, error_code="authorization_cancelled" if error else "missing_code")
    oauth_user = db.get(User, user_id)
    if not oauth_user or not accessible_restaurant_ids(db, oauth_user, "social.manage"):
        logger.warning("instagram_oauth_callback_failed stage=authorization reason=access_denied")
        return callback_redirect(frontend, error_code="access_denied")
    stage = "authorization_code_exchange"
    try:
        token_response = meta_request("GET", "oauth/access_token", params={
            "client_id": os.environ["META_APP_ID"].strip(),
            "client_secret": os.environ["META_APP_SECRET"].strip(),
            "code": code,
        })
        access_token = str(token_response.get("access_token") or "") if isinstance(token_response, dict) else ""
        if not access_token:
            raise RuntimeError("Meta did not return an Instagram Unified Login access token.")
        stage = "business_identity_lookup"
        business_identity = _instagram_business_identity(access_token)
        stage = "account_lookup"
        account = _instagram_account_from_token(token_response, access_token)
        if not account or not account.get("id"):
            raise RuntimeError("Meta authorized the app but did not return an assigned Instagram account. Check the Unified Login configuration and account access.")

        stage = "token_persistence"
        connection = connection_for(db, user_id)
        if not connection:
            connection = SocialConnection(owner_user_id=user_id)
            db.add(connection)
        connection.instagram_token = encrypt_token(access_token)
        connection.instagram_token_expires_at = _token_expiry_from_response(token_response)
        connection.instagram_client_business_id = business_identity["client_business_id"]
        connection.instagram_system_user_id = business_identity["system_user_id"]
        connection.instagram_id = str(account["id"])
        connection.instagram_username = str(account.get("username", ""))
        connection.connected_at = datetime.now(timezone.utc)
        db.commit()
        logger.info("instagram_oauth_callback_succeeded stage=complete account_persisted=true token_expiry=%s",
                    "known" if connection.instagram_token_expires_at else "unknown")
        return callback_redirect(frontend, success="instagram_connected")
    except Exception as exc:
        db.rollback()
        logger.warning(
            "instagram_oauth_callback_failed stage=%s exception_type=%s",
            stage, type(exc).__name__,
        )
        return callback_redirect(frontend, error_code="connection_failed")


@router.delete("/instagram/connect", status_code=204)
def instagram_disconnect(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_social_manager(db, user)
    connection = connection_for(db, user.id)
    if connection:
        connection.instagram_token = ""
        connection.instagram_token_expires_at = None
        connection.instagram_id = ""
        connection.instagram_username = ""
        connection.instagram_client_business_id = ""
        connection.instagram_system_user_id = ""
        db.commit()
    return Response(status_code=204)


@router.get("/meta/connect")
def meta_connect(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_social_manager(db, user)
    if not meta_configured():
        raise HTTPException(503, "Meta setup is required. Configure META_APP_ID, META_APP_SECRET, META_REDIRECT_URL, and META_GRAPH_API_VERSION on the backend.")
    params = {"client_id": os.environ["META_APP_ID"].strip(), "redirect_uri": os.environ["META_REDIRECT_URL"].strip(),
              "state": create_oauth_state(db, user.id, "facebook"), "response_type": "code",
              "scope": "pages_show_list,pages_read_engagement,pages_manage_posts,instagram_basic,instagram_content_publish"}
    return {"authorization_url": f"https://www.facebook.com/{graph_version()}/dialog/oauth?{urlencode(params)}"}


@router.get("/meta/callback")
def meta_callback(code: str | None = None, state: str = "", error: str | None = None,
                  error_description: str | None = None, db: Session = Depends(get_db)):
    frontend = os.getenv("FRONTEND_PUBLIC_URL", "http://localhost:3000").rstrip("/")
    try:
        user_id = verify_state(state, db, "facebook")
    except HTTPException:
        return callback_redirect(frontend, error_code="invalid_state")
    if error or not code:
        return callback_redirect(frontend, error_code="authorization_cancelled" if error else "missing_code")
    oauth_user = db.get(User, user_id)
    if not oauth_user or not accessible_restaurant_ids(db, oauth_user, "social.manage"):
        return callback_redirect(frontend, error_code="access_denied")
    try:
        token = meta_request("GET", "oauth/access_token", params={"client_id": os.environ["META_APP_ID"].strip(),
            "client_secret": os.environ["META_APP_SECRET"].strip(), "redirect_uri": os.environ["META_REDIRECT_URL"].strip(), "code": code})
        long_token = meta_request("GET", "oauth/access_token", params={"grant_type": "fb_exchange_token",
            "client_id": os.environ["META_APP_ID"].strip(), "client_secret": os.environ["META_APP_SECRET"].strip(),
            "fb_exchange_token": token["access_token"]})
        connection = connection_for(db, user_id)
        if not connection:
            connection = SocialConnection(owner_user_id=user_id)
            db.add(connection)
        connection.user_token = encrypt_token(long_token["access_token"])
        connection.user_token_expires_at = _token_expiry_from_response(long_token)
        connection.page_id = connection.page_name = connection.page_token = ""
        connection.page_token_expires_at = None
        connection.instagram_id = connection.instagram_username = ""
        connection.connected_at = datetime.now(timezone.utc)
        db.commit()
        return callback_redirect(frontend, success="meta_connected")
    except Exception as exc:
        db.rollback()
        logger.warning("Facebook OAuth exchange failed exception_type=%s", type(exc).__name__)
        return callback_redirect(frontend, error_code="connection_failed")


@router.get("/meta/pages")
def meta_pages(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_social_manager(db, user)
    connection = connection_for(db, user.id)
    if not meta_configured():
        raise HTTPException(503, "Meta setup is required before connecting an account.")
    if not connection or not connection.user_token:
        raise HTTPException(409, "Connect your Meta account first.")
    if token_expired(connection.user_token_expires_at):
        raise HTTPException(409, "The Meta user access token has expired. Reconnect Meta to select a Page.")
    try:
        result = meta_request("GET", "me/accounts", params={"fields": "id,name,access_token,instagram_business_account{id,username},connected_instagram_account{id,username}", "access_token": decrypt_token(connection.user_token)})
        return [{"id": row["id"], "name": row.get("name", "Facebook Page"),
                 "instagram": row.get("instagram_business_account") or row.get("connected_instagram_account")} for row in result.get("data", [])]
    except RuntimeError as exc:
        raise HTTPException(502, f"Could not load Facebook Pages: {exc}") from exc


@router.post("/meta/select")
def select_meta_page(payload: PageSelection, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_social_manager(db, user)
    connection = connection_for(db, user.id)
    if not connection or not connection.user_token:
        raise HTTPException(409, "Connect your Meta account first.")
    if token_expired(connection.user_token_expires_at):
        raise HTTPException(409, "The Meta user access token has expired. Reconnect Meta to select a Page.")
    try:
        result = meta_request("GET", "me/accounts", params={"fields": "id,name,access_token,instagram_business_account{id,username},connected_instagram_account{id,username}", "access_token": decrypt_token(connection.user_token)})
        page = next((item for item in result.get("data", []) if str(item.get("id")) == payload.page_id), None)
        if not page:
            raise HTTPException(422, "That Page is not available to this Meta account.")
        ig = page.get("instagram_business_account") or page.get("connected_instagram_account") or {}
        if payload.instagram_id and str(ig.get("id", "")) != payload.instagram_id:
            raise HTTPException(422, "Select the Instagram account linked to this Page.")
        connection.page_id = str(page["id"])
        connection.page_name = str(page.get("name", "Facebook Page"))
        connection.page_token = encrypt_token(page.get("access_token", ""))
        connection.page_token_expires_at = _token_expiry_from_response(page)
        connection.instagram_id = str(ig.get("id", "")) if payload.instagram_id else ""
        connection.instagram_username = str(ig.get("username", "")) if payload.instagram_id else ""
        db.commit()
        return connection_status(connection)
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(502, f"Could not select that Facebook Page: {exc}") from exc


@router.delete("/meta/connect", status_code=204)
def meta_disconnect(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_social_manager(db, user)
    connection = connection_for(db, user.id)
    if connection:
        if connection.user_token and meta_configured() and not connection.instagram_token:
            try:
                meta_request("DELETE", "me/permissions", params={"access_token": decrypt_token(connection.user_token)})
            except RuntimeError:
                # Clear local credentials even if Meta revocation is temporarily unavailable.
                pass
        connection.user_token = ""
        connection.user_token_expires_at = None
        connection.page_id = ""
        connection.page_name = ""
        connection.page_token = ""
        connection.page_token_expires_at = None
        if not connection.instagram_token:
            db.delete(connection)
        db.commit()
    return Response(status_code=204)


@router.get("/posts")
def list_posts(restaurant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant_ids = accessible_restaurant_ids(db, user, "social.view")
    q = select(SocialPost).where(SocialPost.restaurant_id.in_(restaurant_ids))
    if restaurant_id is not None:
        get_owned_restaurant(db, restaurant_id, user, "social.view")
        q = q.where(SocialPost.restaurant_id == restaurant_id)
    return [serialize(x) for x in db.scalars(q.order_by(SocialPost.created_at.desc())).all()]


@router.post("/posts", status_code=201)
def save_post(payload: PostIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    get_owned_restaurant(db, payload.restaurant_id, user)
    validate_generated_image_reference(payload.image_url, payload.restaurant_id, db, user)
    scheduled = payload.scheduled_at
    if scheduled:
        try:
            value = datetime.fromisoformat(scheduled.replace("Z", "+00:00"))
            if value.tzinfo is None or value <= datetime.now(timezone.utc):
                raise ValueError
        except ValueError as exc:
            raise HTTPException(422, "Choose a future schedule time with a timezone.") from exc
    row = SocialPost(**payload.model_dump(), owner_user_id=user.id, status="draft")
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize(row)


@router.put("/posts/{post_id}")
def update_post(post_id: int, payload: PostIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    get_owned_restaurant(db, payload.restaurant_id, user)
    validate_generated_image_reference(payload.image_url, payload.restaurant_id, db, user)
    row = db.get(SocialPost, post_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    get_owned_restaurant(db, row.restaurant_id, user, "social.manage")
    if payload.restaurant_id != row.restaurant_id:
        raise HTTPException(404, "Draft not found")
    if row.status in {"publishing", "published"}:
        raise HTTPException(409, "This post can no longer be edited.")
    for key, value in payload.model_dump().items():
        setattr(row, key, value)
    row.status = "draft"
    row.api_error = ""
    db.commit()
    db.refresh(row)
    return serialize(row)


@router.delete("/posts/{post_id}", status_code=204)
def delete_post(post_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(SocialPost, post_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    get_owned_restaurant(db, row.restaurant_id, user, "social.manage")
    if row.status in {"publishing", "published"}:
        raise HTTPException(409, "This post can no longer be deleted.")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.post("/posts/{post_id}/approve")
def approve_post(post_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(SocialPost, post_id)
    if not row:
        raise HTTPException(404, "Post not found")
    get_owned_restaurant(db, row.restaurant_id, user, "social.publish")
    if row.status not in {"draft", "failed", "scheduled"}:
        raise HTTPException(409, "Only a draft or failed post can be approved.")
    if not row.caption.strip() or not row.image_url.strip():
        raise HTTPException(422, "Add a caption and image before approval. Meta image publishing requires both.")
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.api_error = ""
    db.commit()
    db.refresh(row)
    return serialize(row)


def publish_post(db: Session, row: SocialPost) -> dict:
    if row.status not in {"approved", "scheduled"}:
        raise RuntimeError("Approve this post before publishing.")
    row.status = "publishing"
    row.api_error = ""
    db.commit()
    try:
        if row.platform == "facebook" and not meta_configured():
            raise RuntimeError("Meta setup is required. Configure the Meta app credentials on the backend.")
        if row.platform == "instagram" and not (instagram_login_configured() or meta_configured()):
            raise RuntimeError("Instagram Unified Login credentials are required on the backend.")
        connection = connection_for(db, row.owner_user_id)
        if not connection or (row.platform == "facebook" and not connection.page_token):
            raise RuntimeError("Connect Meta and select a Facebook Page before publishing to Facebook.")
        if row.platform == "instagram" and not connection.instagram_id:
            raise RuntimeError("Connect an Instagram Business or Creator account before publishing to Instagram.")
        if row.platform == "instagram" and connection.instagram_token and connection.instagram_token_expires_at:
            if token_expired(connection.instagram_token_expires_at):
                raise RuntimeError("The Instagram access token has expired. Reconnect Instagram before publishing.")
        if row.platform == "facebook" and connection.page_token_expires_at:
            if token_expired(connection.page_token_expires_at):
                raise RuntimeError("The Facebook Page access token has expired. Reconnect Meta before publishing.")
        if row.platform == "instagram" and not connection.instagram_token and connection.page_token_expires_at:
            if token_expired(connection.page_token_expires_at):
                raise RuntimeError("The linked Instagram access token has expired. Reconnect Meta before publishing.")
        if not row.image_url:
            raise RuntimeError("Add an image before publishing. Meta photo publishing requires a public image URL.")
        if not row.caption.strip():
            raise RuntimeError("Add a caption before publishing.")
        image_url = row.image_url
        parsed_image = urlsplit(image_url)
        generated_prefix = "/api/v1/social/images/"
        if row.platform == "instagram" and parsed_image.path.startswith(generated_prefix):
            image_id = parsed_image.path[len(generated_prefix):]
            generated_image = db.scalar(select(GeneratedImage).where(
                GeneratedImage.id == image_id,
                GeneratedImage.owner_user_id == row.owner_user_id,
                GeneratedImage.restaurant_id == row.restaurant_id,
            ))
            if not generated_image:
                raise RuntimeError("The generated image is no longer available. Attach another image before publishing.")
            origin = _public_backend_origin()
            expires = int(time.time()) + 3600
            signature = _signed_generated_image_signature(image_id, expires)
            image_url = f"{origin}/api/v1/social/publish-images/{image_id}?expires={expires}&signature={signature}"
        elif parsed_image.path.startswith("/uploads/") and (not parsed_image.netloc or parsed_image.hostname in {"localhost", "127.0.0.1", "0.0.0.0"}):
            origin = _public_backend_origin()
            image_url = urlunsplit(("https", urlsplit(origin).netloc, parsed_image.path, "", ""))
        if row.platform == "instagram":
            published_image = urlsplit(image_url)
            if published_image.scheme != "https" or not published_image.netloc:
                raise RuntimeError("Instagram requires an image on a publicly reachable HTTPS URL. Set BACKEND_PUBLIC_URL or use a public HTTPS image URL.")
            if not published_image.path.lower().endswith((".jpg", ".jpeg")) and "/publish-images/" not in published_image.path:
                raise RuntimeError("Instagram image posts support JPEG files only. Upload a .jpg or .jpeg image, or generate an image in the Instagram composer.")
        token = decrypt_token(connection.page_token if row.platform == "facebook" else (connection.instagram_token or connection.page_token))
        if row.platform == "facebook":
            result = meta_request("POST", f"{connection.page_id}/photos", data={"url": image_url, "caption": row.caption, "access_token": token})
            platform_id = str(result.get("post_id") or result.get("id") or "")
        else:
            media = meta_request("POST", f"{connection.instagram_id}/media", data={"image_url": image_url, "caption": row.caption, "access_token": token})
            container_id = str(media.get("id") or "")
            if not container_id:
                raise RuntimeError("Meta did not return an Instagram media container ID.")
            ready = False
            for attempt in range(12):
                status = meta_request("GET", container_id, params={"fields": "status_code", "access_token": token})
                state = status.get("status_code")
                if state == "FINISHED":
                    ready = True
                    break
                if state == "ERROR":
                    raise RuntimeError("Meta could not process this image for Instagram. Try a different JPEG or PNG image.")
                if attempt < 11:
                    time.sleep(1)
            if not ready:
                raise RuntimeError("Meta is still processing this Instagram image. Try publishing again shortly.")
            result = meta_request("POST", f"{connection.instagram_id}/media_publish", data={"creation_id": container_id, "access_token": token})
            platform_id = str(result.get("id") or "")
        if not platform_id:
            raise RuntimeError("Meta accepted the request without returning a platform post ID. Check the platform before retrying.")
        row.platform_post_id = platform_id
        row.published_at = datetime.now(timezone.utc)
        row.status = "published"
        row.api_error = ""
        db.commit()
        return serialize(row)
    except Exception as exc:
        db.rollback()
        current = db.get(SocialPost, row.id)
        current.status = "failed"
        current.api_error = str(exc)[:2000]
        db.commit()
        raise RuntimeError(current.api_error) from exc


@router.post("/posts/{post_id}/publish")
def publish_now(post_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(SocialPost, post_id)
    if not row:
        raise HTTPException(404, "Post not found")
    get_owned_restaurant(db, row.restaurant_id, user, "social.publish")
    try:
        return publish_post(db, row)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/posts/{post_id}/schedule")
def schedule_post(post_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(SocialPost, post_id)
    if not row:
        raise HTTPException(404, "Post not found")
    get_owned_restaurant(db, row.restaurant_id, user, "social.publish")
    if not row.scheduled_at:
        raise HTTPException(422, "Choose a future publish time before scheduling.")
    try:
        value = datetime.fromisoformat(row.scheduled_at.replace("Z", "+00:00"))
        if value <= datetime.now(timezone.utc):
            raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "Choose a future schedule time.") from exc
    if row.status != "approved":
        raise HTTPException(409, "Approve this post before scheduling it.")
    row.status = "scheduled"
    db.commit()
    db.refresh(row)
    return serialize(row)


@router.post("/generate-caption")
def generate_caption(payload: PostIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = get_owned_restaurant(db, payload.restaurant_id, user)
    menu = [{"name": x.name, "description": x.description} for x in db.scalars(select(MenuItem).where(MenuItem.restaurant_id == restaurant.id, MenuItem.available.is_(True))).all()]
    try:
        service = AIService(provider=get_provider())
        definition = AGENT_DEFINITIONS["Social Media"]
        context = {
            "restaurant": {"name": restaurant.name, "description": restaurant.description,
                           "restaurant_type": restaurant.restaurant_type, "location": restaurant.location,
                           "brand_tone": restaurant.brand_tone, "menu": menu},
            "campaign": {"objective": f"Create an organic {payload.platform.title()} post",
                         "target_audience": restaurant.target_audience, "budget": 0,
                         "start_date": "", "end_date": "", "name": f"{payload.platform.title()} post"},
            "strategy": {}, "content": {"brief": payload.caption},
            # Match the campaign workflow contract so structured-output providers know
            # exactly which fields the Social Media agent must return.
            "agent": {"name": "Social Media", "responsibility": definition.responsibility,
                      "output_schema": definition.output_schema},
        }
        result = service.generate_json("Social Media", definition.system_instructions, context)
        posts = result.get("posts", [])
        caption = str(posts[0].get("caption", posts[0].get("copy", "")) if posts and isinstance(posts[0], dict) else posts[0] if posts else "")
        if not caption:
            raise RuntimeError("The selected AI provider returned no caption in the Social Media posts output.")
        return {"caption": caption, "provider": service.name, "mode": service.mode}
    except ProviderError as exc:
        detail = {"message": exc.public_message, "category": exc.category}
        metadata = getattr(exc, "diagnostic_metadata", None)
        if callable(metadata):
            detail["diagnostic"] = metadata()
        elif exc.diagnostic_message:
            detail["diagnostic"] = {"message": exc.diagnostic_message[:240], "http_status": exc.status_code}
        raise HTTPException(503, detail) from None
    except RuntimeError as exc:
        # Provider configuration errors are safe to show and never include credentials.
        raise HTTPException(503, {"message": str(exc), "category": "configuration"}) from None
    except Exception as exc:
        # Avoid logging exception text, which may contain provider request details.
        logger.error("Caption generation failed unexpectedly (%s).", type(exc).__name__)
        raise HTTPException(503, {
            "message": f"Caption generation failed unexpectedly ({type(exc).__name__}). Check the backend logs for details.",
            "category": "internal_error",
        }) from None


@router.get("/posts/{post_id}/export")
def export_post(post_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(SocialPost, post_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    get_owned_restaurant(db, row.restaurant_id, user, "social.view")
    content = f"Platform: {row.platform.title()}\nStatus: {row.status}\nScheduled: {row.scheduled_at or 'Not scheduled'}\nImage: {row.image_url or 'None attached'}\nPlatform post ID: {row.platform_post_id or 'Not published'}\nAPI error: {row.api_error or 'None'}\n\n{row.caption}\n"
    return Response(content, media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="restaurantai-post-{row.id}.txt"'})


def publish_due_posts() -> None:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        due = db.scalars(select(SocialPost).where(SocialPost.status == "scheduled").limit(20)).all()
        for row in due:
            try:
                scheduled = datetime.fromisoformat(row.scheduled_at.replace("Z", "+00:00"))
                if scheduled <= now:
                    publish_post(db, row)
            except Exception as exc:
                # Provider exception text may contain tokens or user content.
                logger.warning(
                    "Scheduled publishing attempt failed post_id=%s exception_type=%s",
                    row.id,
                    type(exc).__name__,
                )
                continue
