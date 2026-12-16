from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    app_secret_key: str = "development-only-change-me"
    database_url: str = "sqlite:///./chatbi.db"
    demo_business_database_url: str | None = None
    data_source_encryption_secret: str | None = None
    cookie_secure: bool = False
    cookie_domain: str | None = None
    session_ttl_hours: int = 168
    registration_mode: str = "open"
    registration_invite_code: str | None = None
    frontend_origin: str = "http://localhost:5173"
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = ""
    deepseek_api_key: str | None = None
    deepseek_timeout_seconds: int = 35
    deepseek_max_tokens: int = 1600
    ask_workflow_engine: Literal["legacy", "langgraph"] = "legacy"
    auth_login_ip_limit: int = Field(default=30, ge=1)
    auth_login_window_seconds: int = Field(default=900, ge=1)
    auth_register_ip_limit: int = Field(default=20, ge=1)
    auth_register_window_seconds: int = Field(default=3600, ge=1)
    auth_login_failure_limit: int = Field(default=5, ge=1)
    auth_login_lockout_seconds: int = Field(default=900, ge=1)

    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    @model_validator(mode="after")
    def validate_production_security(self):
        if self.app_env.strip().lower() == "production":
            if len(self.app_secret_key) < 32 or self.app_secret_key == "development-only-change-me":
                raise ValueError("生产环境 APP_SECRET_KEY 至少需要 32 个字符的随机值")
            if not self.cookie_secure:
                raise ValueError("生产环境必须设置 COOKIE_SECURE=true")
        return self

    @property
    def normalized_database_url(self) -> str:
        if self.database_url.startswith("postgres://"):
            return self.database_url.replace("postgres://", "postgresql+psycopg://", 1)
        if self.database_url.startswith("postgresql://"):
            return self.database_url.replace("postgresql://", "postgresql+psycopg://", 1)
        return self.database_url

    @property
    def registration_mode_normalized(self) -> str:
        mode = self.registration_mode.strip().lower()
        return mode if mode in {"open", "invite_only", "closed"} else "closed"

@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
