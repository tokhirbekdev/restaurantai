import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import EMAIL_PATTERN, SESSION_COOKIE, clear_expired_sessions, cookie_settings, get_current_user, hash_password, issue_session, needs_password_rehash, verify_password
from app.database import get_db
from app.models.user import User, UserSession
from app.schemas.auth import AuthResponse, Credentials, PasswordChange, UserRead
from app.security import auth_rate_limiter

router = APIRouter(prefix="/auth", tags=["authentication"])
DUMMY_PASSWORD_HASH = hash_password("RestaurantAI invalid-login timing defense")


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(payload: Credentials, request: Request, response: Response, db: Annotated[Session, Depends(get_db)]):
    auth_rate_limiter.check("register", request, payload.email)
    email = payload.email.strip().lower()
    if not EMAIL_PATTERN.fullmatch(email):
        raise HTTPException(status_code=422, detail="A valid email address is required.")
    password_hash = hash_password(payload.password)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    user = User(email=email, password_hash=password_hash)
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from exc
    db.refresh(user)
    clear_expired_sessions(db, force=True)
    access_token = issue_session(user, db, response)
    return {"id": user.id, "email": user.email, "created_at": user.created_at, "access_token": access_token}


@router.post("/login", response_model=AuthResponse)
def login(payload: Credentials, request: Request, response: Response, db: Annotated[Session, Depends(get_db)]):
    auth_rate_limiter.check("login", request, payload.email)
    email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email)) if EMAIL_PATTERN.fullmatch(email) else None
    encoded = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
    password_matches = verify_password(payload.password, encoded)
    if user is None or not password_matches:
        if user is not None and needs_password_rehash(user.password_hash):
            verify_password(payload.password, DUMMY_PASSWORD_HASH)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if needs_password_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
        db.commit()
    clear_expired_sessions(db, force=True)
    access_token = issue_session(user, db, response)
    return {"id": user.id, "email": user.email, "created_at": user.created_at, "access_token": access_token}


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
def current_user(user: Annotated[User, Depends(get_current_user)]):
    return user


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
