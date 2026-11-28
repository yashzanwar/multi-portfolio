"""Application configuration. Secrets come from env or Keychain, never from code."""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./backend/portfolio.db"

    kite_api_key: str = ""
    kite_api_secret: str = ""

    angel_api_key: str = ""
    angel_client_code: str = ""
    angel_pin: str = ""
    angel_proxy_url: str = ""

    upstox_client_id: str = ""
    upstox_client_secret: str = ""

    # Minutes between checks for expired sessions to re-login automatically.
    auto_login_check_minutes: int = 10

    encryption_key: str = ""
    app_token: str = ""

    frontend_origin: str = "http://localhost:5173"
    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    oauth_callback_base_url: str = ""
    frontend_dist_dir: str = "frontend/dist"
    dashboard_url: str = "http://127.0.0.1:8000/dashboard"

    preferred_pricing_exchange: str = "NSE"

    @field_validator("database_url")
    @classmethod
    def resolve_sqlite_path(cls, value: str) -> str:
        prefix = "sqlite+aiosqlite:///./"
        if not value.startswith(prefix):
            return value
        path = (PROJECT_ROOT / value.removeprefix(prefix)).resolve()
        return f"sqlite+aiosqlite:///{path}"

    @property
    def frontend_dist_path(self) -> Path:
        path = Path(self.frontend_dist_dir).expanduser()
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()


def broker_callback_url(settings: Settings, broker: str) -> str:
    base_url = settings.oauth_callback_base_url.rstrip("/") or (
        f"http://{settings.backend_host}:{settings.backend_port}"
    )
    return f"{base_url}/api/accounts/callback/{broker}"
