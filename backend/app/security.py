import hashlib
import hmac
import secrets
from datetime import timedelta

from pwdlib import PasswordHash

from app.config import settings
from app.models import UserSession, utc_now


password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return password_hasher.verify(password, hashed)
    except Exception:
        return False


def token_digest(raw: str) -> str:
    return hmac.new(settings.app_secret_key.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()


def safe_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def create_session(user_id, mode: str = "user") -> tuple[UserSession, str, str]:
    raw_token = secrets.token_urlsafe(40)
    csrf_token = secrets.token_urlsafe(32)
    session = UserSession(
        user_id=user_id,
        mode=mode,
        token_hash=token_digest(raw_token),
        csrf_hash=token_digest(csrf_token),
        expires_at=utc_now() + timedelta(hours=settings.session_ttl_hours),
    )
    return session, raw_token, csrf_token
