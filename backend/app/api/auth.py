import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import EMAIL_PATTERN, SESSION_COOKIE, clear_expired_sessions, cookie_settings, get_current_user, hash_password, issue_session, needs_password_rehash, verify_password
from app.database import get_db
from app.emailer import send_email_verification, send_password_reset_email
from app.models.restaurant import Restaurant
from app.models.user import User, UserEmailVerification, UserPasswordReset, UserSession
from app.models.workforce import EmployeeMembership
from app.schemas.auth import AuthResponse, Credentials, EmailVerificationComplete, EmailVerificationRequest, PasswordChange, PasswordResetComplete, PasswordResetRequest, SuperAdminBootstrap, UserProfileUpdate, UserRead
from app.security import auth_rate_limiter

router = APIRouter(prefix="/auth", tags=["authentication"])
DUMMY_PASSWORD_HASH = hash_password("RestaurantAI invalid-login timing defense")


def email_verification_required() -> bool:
    environment = os.getenv("APP_ENV", "development").strip().lower()
    if environment in {"prod", "production"}:
        return True
    return os.getenv("REQUIRE_EMAIL_VERIFICATION", "false").strip().lower() in {"1", "true", "yes"}


def user_payload(db: Session, user: User) -> dict:
    roles: list[str] = []
    if user.platform_role == "super_admin":
        roles.append("SUPER_ADMIN")
    if db.scalar(select(Restaurant.id).where(Restaurant.owner_user_id == user.id).limit(1)) is not None:
        roles.append("RESTAURANT_OWNER")
    memberships = db.scalars(select(EmployeeMembership.role).where(
        EmployeeMembership.user_id == user.id, EmployeeMembership.status == "active",
    )).all()
    if any(role in {"restaurant_admin", "restaurant_manager", "department_manager"} for role in memberships):
        roles.append("RESTAURANT_ADMIN")
    if "employee" in memberships:
        roles.append("EMPLOYEE")
    if not roles:
        roles.append("RESTAURANT_OWNER")
    primary = next((role for role in ("SUPER_ADMIN", "RESTAURANT_OWNER", "RESTAURANT_ADMIN", "EMPLOYEE") if role in roles), "RESTAURANT_OWNER")
    return {
        "id": user.id, "email": user.email, "created_at": user.created_at,
        "full_name": user.full_name or "", "role": primary, "roles": roles,
        "is_active": user.is_active, "email_verified": user.email_verified,
    }


def _verification_token(db: Session, user: User) -> tuple[str, str]:
    token = secrets.token_urlsafe(36)
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    db.execute(delete(UserEmailVerification).where(UserEmailVerification.user_id == user.id))
    db.add(UserEmailVerification(
        token_hash=token_hash,
        user_id=user.id,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    ))
    db.commit()
    return token, token_hash


@router.post("/register", response_model=None, status_code=status.HTTP_201_CREATED)
def register(payload: Credentials, request: Request, response: Response, db: Annotated[Session, Depends(get_db)]):
    auth_rate_limiter.check("register", request, payload.email)
    email = payload.email.strip().lower()
    if not EMAIL_PATTERN.fullmatch(email):
        raise HTTPException(status_code=422, detail="A valid email address is required.")
    password_hash = hash_password(payload.password)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    user = User(email=email, password_hash=password_hash, full_name=payload.full_name.strip(), email_verified=not email_verification_required())
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from exc
    db.refresh(user)
    if email_verification_required():
        token, token_hash = _verification_token(db, user)
        if not send_email_verification(user.email, token):
            db.execute(delete(UserEmailVerification).where(UserEmailVerification.token_hash == token_hash))
            db.delete(user)
            db.commit()
            raise HTTPException(status_code=503, detail="Account verification email could not be sent. Configure email delivery and try again.")
        response.status_code = status.HTTP_202_ACCEPTED
        return {"email_verification_required": True, "message": "Check your email to verify your account before signing in."}
    clear_expired_sessions(db, force=True)
    access_token = issue_session(user, db, response)
    return {**user_payload(db, user), "access_token": access_token, "token_type": "bearer"}


@router.post("/login", response_model=AuthResponse)
def login(payload: Credentials, request: Request, response: Response, db: Annotated[Session, Depends(get_db)]):
    auth_rate_limiter.check("login", request, payload.email)
    email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email)) if EMAIL_PATTERN.fullmatch(email) else None
    encoded = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
    password_matches = verify_password(payload.password, encoded)
    if user is None or not password_matches or not user.is_active:
        if user is not None and needs_password_rehash(user.password_hash):
            verify_password(payload.password, DUMMY_PASSWORD_HASH)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if not user.email_verified:
        raise HTTPException(status_code=403, detail="Verify your email before signing in.")
    if needs_password_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
        db.commit()
    clear_expired_sessions(db, force=True)
    access_token = issue_session(user, db, response)
    return {**user_payload(db, user), "access_token": access_token, "token_type": "bearer"}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        authorization = request.headers.get("authorization", "")
        scheme, _, bearer = authorization.partition(" ")
        token = bearer.strip() if scheme.lower() == "bearer" else None
    clear_expired_sessions(db, force=True)
    if token:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        session = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash))
        if session is not None:
            db.delete(session)
            db.commit()
    response.delete_cookie(key=SESSION_COOKIE, path="/", httponly=True, **cookie_settings())
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=UserRead)
def current_user(user: Annotated[User, Depends(get_current_user)], db: Annotated[Session, Depends(get_db)]):
    return user_payload(db, user)


@router.patch("/profile", response_model=UserRead)
def update_profile(payload: UserProfileUpdate, user: Annotated[User, Depends(get_current_user)], db: Annotated[Session, Depends(get_db)]):
    user.full_name = payload.full_name.strip()
    db.commit()
    db.refresh(user)
    return user_payload(db, user)


@router.post("/email-verification/request", status_code=status.HTTP_202_ACCEPTED)
def request_email_verification(payload: EmailVerificationRequest, request: Request, db: Annotated[Session, Depends(get_db)]):
    email = payload.email.strip().lower()
    auth_rate_limiter.check("email_verification", request, email)
    user = db.scalar(select(User).where(User.email == email)) if EMAIL_PATTERN.fullmatch(email) else None
    if user is not None and user.is_active and not user.email_verified:
        token, token_hash = _verification_token(db, user)
        if not send_email_verification(user.email, token):
            db.execute(delete(UserEmailVerification).where(UserEmailVerification.token_hash == token_hash))
            db.commit()
    return {"message": "If verification is required for that account, instructions will be sent."}


@router.post("/email-verification/complete")
def complete_email_verification(payload: EmailVerificationComplete, response: Response, db: Annotated[Session, Depends(get_db)]):
    token_hash = hashlib.sha256(payload.token.encode("ascii")).hexdigest()
    verification = db.get(UserEmailVerification, token_hash)
    expires_at = verification.expires_at if verification else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if verification is None or expires_at is None or expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Verification link is invalid or expired.")
    user = db.get(User, verification.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=400, detail="Verification link is invalid or expired.")
    user.email_verified = True
    db.execute(delete(UserEmailVerification).where(UserEmailVerification.user_id == user.id))
    db.commit()
    clear_expired_sessions(db, force=True)
    access_token = issue_session(user, db, response)
    return {**user_payload(db, user), "access_token": access_token, "token_type": "bearer"}


@router.post("/super-admin/bootstrap", status_code=status.HTTP_204_NO_CONTENT)
def bootstrap_super_admin(payload: SuperAdminBootstrap, user: Annotated[User, Depends(get_current_user)], db: Annotated[Session, Depends(get_db)]):
    configured_token = os.getenv("SUPER_ADMIN_BOOTSTRAP_TOKEN", "").strip()
    configured_email = os.getenv("SUPER_ADMIN_EMAIL", "").strip().casefold()
    if (not configured_token or not configured_email or not hmac.compare_digest(payload.bootstrap_token, configured_token)
            or user.email.casefold() != configured_email):
        raise HTTPException(status_code=403, detail="Super Admin bootstrap is not authorized.")
    if db.scalar(select(User.id).where(User.platform_role == "super_admin")) is not None:
        raise HTTPException(status_code=409, detail="A Super Admin account is already configured.")
    user.platform_role = "super_admin"
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(payload: PasswordChange, request: Request, db: Annotated[Session, Depends(get_db)], user: Annotated[User, Depends(get_current_user)]):
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        authorization = request.headers.get("authorization", "")
        scheme, _, bearer = authorization.partition(" ")
        token = bearer.strip() if scheme.lower() == "bearer" else None
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    current_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    user.password_hash = hash_password(payload.new_password)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.token_hash != current_hash))
    db.commit()


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
def request_password_reset(payload: PasswordResetRequest, request: Request, db: Annotated[Session, Depends(get_db)]):
    email = payload.email.strip().lower()
    auth_rate_limiter.check("password_reset", request, email)
    user = db.scalar(select(User).where(User.email == email)) if EMAIL_PATTERN.fullmatch(email) else None
    if user is not None:
        token = secrets.token_urlsafe(36)
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        db.execute(delete(UserPasswordReset).where(UserPasswordReset.user_id == user.id))
        db.add(UserPasswordReset(
            token_hash=token_hash,
            user_id=user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
        ))
        db.commit()
        if not send_password_reset_email(user.email, token):
            db.execute(delete(UserPasswordReset).where(UserPasswordReset.token_hash == token_hash))
            db.commit()
    return {"message": "If an account exists for that email, password reset instructions will be sent."}


@router.post("/password-reset/complete", status_code=status.HTTP_204_NO_CONTENT)
def complete_password_reset(payload: PasswordResetComplete, db: Annotated[Session, Depends(get_db)]):
    token_hash = hashlib.sha256(payload.token.encode("ascii")).hexdigest()
    reset = db.get(UserPasswordReset, token_hash)
    expires_at = reset.expires_at if reset else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if reset is None or expires_at is None or expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Password reset link is invalid or expired.")
    user = db.get(User, reset.user_id)
    if user is None:
        db.delete(reset)
        db.commit()
        raise HTTPException(status_code=400, detail="Password reset link is invalid or expired.")
    user.password_hash = hash_password(payload.new_password)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    db.execute(delete(UserPasswordReset).where(UserPasswordReset.user_id == user.id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
