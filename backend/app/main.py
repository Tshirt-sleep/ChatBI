from datetime import datetime, timezone
from datetime import timedelta
import hashlib
import hmac
from pathlib import Path
from secrets import compare_digest

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.dependencies import get_current_session, require_csrf, require_session
from app.models import AuthAttempt, User, UserSession
from app.schemas import AuthResponse, LoginRequest, RegisterRequest
from app.routes.analytics import router as analytics_router
from app.routes.data_sources import router as data_sources_router
from app.security import create_session, hash_password, verify_password


app = FastAPI(title="ChatBI API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)

SESSION_COOKIE = "chatbi_session"
CSRF_COOKIE = "chatbi_csrf"


def _auth_scope_hash(purpose: str, value: str) -> str:
    secret = settings.app_secret_key.encode("utf-8")
    payload = f"chatbi-auth:{purpose}:{value.strip().lower()}".encode("utf-8")
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def _client_ip(request: Request) -> str:
    # Do not trust X-Forwarded-For supplied by arbitrary clients. Configure the
    # ASGI server/reverse proxy to normalize the client address when deployed.
    return request.client.host if request.client else "unknown"


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _record_ip_attempt(db: Session, request: Request, purpose: str, limit: int, window_seconds: int) -> None:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=window_seconds)
    scope_hash = _auth_scope_hash(f"{purpose}:ip", _client_ip(request))
    db.add(AuthAttempt(scope_hash=scope_hash, purpose=purpose, succeeded=False, created_at=now))
    # Commit the attempt before checking so simultaneous requests share the count.
    db.execute(delete(AuthAttempt).where(AuthAttempt.created_at < now - timedelta(days=2)))
    db.commit()
    criteria = (
        AuthAttempt.scope_hash == scope_hash,
        AuthAttempt.purpose == purpose,
        AuthAttempt.created_at >= cutoff,
    )
    count = db.scalar(select(func.count(AuthAttempt.id)).where(*criteria)) or 0
    if count > limit:
        oldest = db.scalar(select(func.min(AuthAttempt.created_at)).where(*criteria))
        retry_after = max(1, int((_as_utc(oldest or now) + timedelta(seconds=window_seconds) - now).total_seconds()))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="请求过于频繁，请稍后再试。",
            headers={"Retry-After": str(retry_after)},
        )


def _login_failure_count(db: Session, normalized_email: str, now: datetime) -> int:
    cutoff = now - timedelta(seconds=settings.auth_login_lockout_seconds)
    scope_hash = _auth_scope_hash("login:account", normalized_email)
    return db.scalar(select(func.count(AuthAttempt.id)).where(
        AuthAttempt.scope_hash == scope_hash,
        AuthAttempt.purpose == "login_failure",
        AuthAttempt.created_at >= cutoff,
    )) or 0


def _raise_if_login_locked(db: Session, normalized_email: str, now: datetime) -> None:
    count = _login_failure_count(db, normalized_email, now)
    if count < settings.auth_login_failure_limit:
        return
    scope_hash = _auth_scope_hash("login:account", normalized_email)
    latest = db.scalar(select(func.max(AuthAttempt.created_at)).where(
        AuthAttempt.scope_hash == scope_hash,
        AuthAttempt.purpose == "login_failure",
        AuthAttempt.created_at >= now - timedelta(seconds=settings.auth_login_lockout_seconds),
    ))
    retry_after = max(1, int((_as_utc(latest or now) + timedelta(seconds=settings.auth_login_lockout_seconds) - now).total_seconds()))
    raise HTTPException(
        status_code=status.HTTP_423_LOCKED,
        detail="登录失败次数过多，账户登录已暂时锁定，请稍后重试。",
        headers={"Retry-After": str(retry_after)},
    )


def _record_login_failure(db: Session, normalized_email: str) -> int:
    now = datetime.now(timezone.utc)
    scope_hash = _auth_scope_hash("login:account", normalized_email)
    db.add(AuthAttempt(scope_hash=scope_hash, purpose="login_failure", succeeded=False, created_at=now))
    # Keep this operational table bounded while preserving the configured windows.
    db.execute(delete(AuthAttempt).where(AuthAttempt.created_at < now - timedelta(days=2)))
    db.commit()
    return _login_failure_count(db, normalized_email, now)


def _clear_login_failures(db: Session, normalized_email: str) -> None:
    scope_hash = _auth_scope_hash("login:account", normalized_email)
    db.execute(delete(AuthAttempt).where(AuthAttempt.scope_hash == scope_hash, AuthAttempt.purpose == "login_failure"))
    db.commit()


def set_auth_cookies(response: Response, token: str, csrf: str) -> None:
    common = {
        "max_age": settings.session_ttl_hours * 3600,
        "path": "/",
        "secure": settings.cookie_secure,
        "samesite": "lax",
        "domain": settings.cookie_domain,
    }
    response.set_cookie(SESSION_COOKIE, token, httponly=True, **common)
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, **common)


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", domain=settings.cookie_domain, secure=settings.cookie_secure, httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", domain=settings.cookie_domain, secure=settings.cookie_secure, httponly=False, samesite="lax")


def start_session(db: Session, response: Response, user_id, mode: str) -> str:
    session, raw_token, csrf = create_session(user_id, mode)
    db.add(session)
    db.commit()
    set_auth_cookies(response, raw_token, csrf)
    return csrf


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


@app.get("/api/config")
def public_config():
    return {
        "registration_mode": settings.registration_mode_normalized,
        "demo_available": True,
        "ai_configured": bool(settings.deepseek_api_key and settings.deepseek_model.strip()),
        "auth_protection": {
            "login_ip_limit": settings.auth_login_ip_limit,
            "login_window_seconds": settings.auth_login_window_seconds,
            "register_ip_limit": settings.auth_register_ip_limit,
            "register_window_seconds": settings.auth_register_window_seconds,
            "login_failure_limit": settings.auth_login_failure_limit,
            "login_lockout_seconds": settings.auth_login_lockout_seconds,
        },
        "stage": "analytics",
    }


@app.get("/api/auth/me")
def auth_me(session: UserSession | None = Depends(get_current_session), db: Session = Depends(get_db)):
    if session is None:
        return {"authenticated": False, "mode": "anonymous"}
    email = db.scalar(select(User.email).where(User.id == session.user_id)) if session.user_id else None
    return {"authenticated": True, "email": email, "mode": session.mode}


@app.post("/api/auth/register", response_model=AuthResponse)
def register(body: RegisterRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    _record_ip_attempt(db, request, "register_ip", settings.auth_register_ip_limit, settings.auth_register_window_seconds)
    mode = settings.registration_mode_normalized
    if mode == "closed":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前暂未开放注册")
    if mode == "invite_only":
        expected = settings.registration_invite_code or ""
        if not expected or not body.invitation_code or not compare_digest(expected, body.invitation_code):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="邀请码无效或未配置")

    normalized_email = str(body.email).strip().lower()
    if db.scalar(select(User.id).where(User.email == normalized_email)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该邮箱已注册，请直接登录")
    user = User(email=normalized_email, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.flush()
        csrf = start_session(db, response, user.id, "user")
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该邮箱已注册，请直接登录")
    return AuthResponse(email=user.email, mode="user", csrf_token=csrf, message="注册成功，欢迎使用 ChatBI")


@app.post("/api/auth/login", response_model=AuthResponse)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    _record_ip_attempt(db, request, "login_ip", settings.auth_login_ip_limit, settings.auth_login_window_seconds)
    normalized_email = str(body.email).strip().lower()
    now = datetime.now(timezone.utc)
    _raise_if_login_locked(db, normalized_email, now)
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(body.password, user.password_hash):
        _record_login_failure(db, normalized_email)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="邮箱或密码不正确")
    _clear_login_failures(db, normalized_email)
    csrf = start_session(db, response, user.id, "user")
    return AuthResponse(email=user.email, mode="user", csrf_token=csrf, message="登录成功")


@app.post("/api/auth/demo", response_model=AuthResponse)
def demo_login(response: Response, db: Session = Depends(get_db)):
    csrf = start_session(db, response, None, "demo")
    return AuthResponse(email=None, mode="demo", csrf_token=csrf, message="已进入演示模式。你可以使用内置电商演示数据体验智能问数与分析。")


@app.post("/api/auth/logout")
def logout(
    request: Request,
    response: Response,
    session: UserSession = Depends(require_session),
    db: Session = Depends(get_db),
):
    require_csrf(request, session)
    session.revoked_at = datetime.now(timezone.utc)
    db.add(session)
    db.commit()
    clear_auth_cookies(response)
    return {"ok": True, "message": "已安全退出"}


@app.get("/api/account")
def account(session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    if session.mode == "demo":
        return {"mode": "demo", "email": None, "created_at": None}
    user = db.get(User, session.user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账户不存在，请重新登录")
    return {"mode": "user", "email": user.email, "created_at": user.created_at.isoformat()}


app.include_router(analytics_router, prefix="/api")
app.include_router(data_sources_router)


frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if frontend_dist.exists():
    assets = frontend_dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API 路由不存在")
        index_file = frontend_dist / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="前端尚未构建")
        return FileResponse(index_file)
