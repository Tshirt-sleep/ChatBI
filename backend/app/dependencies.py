from datetime import timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import UserSession, utc_now
from app.security import safe_equal, token_digest


def get_current_session(request: Request, db: Session = Depends(get_db)) -> UserSession | None:
    raw_token = request.cookies.get("chatbi_session")
    if not raw_token:
        return None
    session = db.scalar(select(UserSession).where(UserSession.token_hash == token_digest(raw_token)))
    if session is None or session.revoked_at is not None:
        return None
    expiration = session.expires_at
    if expiration.tzinfo is None:
        expiration = expiration.replace(tzinfo=timezone.utc)
    return session if expiration > utc_now() else None


def require_session(request: Request, db: Session = Depends(get_db)) -> UserSession:
    session = get_current_session(request, db)
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录或进入演示模式")
    return session


def require_csrf(request: Request, session: UserSession) -> None:
    csrf_cookie = request.cookies.get("chatbi_csrf", "")
    csrf_header = request.headers.get("X-CSRF-Token", "")
    if not csrf_cookie or not csrf_header or not safe_equal(csrf_cookie, csrf_header):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="安全校验失败，请刷新页面后重试")
    if not safe_equal(token_digest(csrf_header), session.csrf_hash):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="安全凭据已失效，请刷新页面后重试")


def require_user_session(session: UserSession = Depends(require_session)) -> UserSession:
    if session.mode != "user" or session.user_id is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="演示模式为只读环境，请注册或登录后管理自己的数据集")
    return session
