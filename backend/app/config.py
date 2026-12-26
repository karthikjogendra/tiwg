from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{PROJECT_ROOT / 'twiggy_dev.db'}"
    llm_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    order_sim_speed: float = 10.0
    fixed_clock_iso: str = ""
    data_dir: str = str(PROJECT_ROOT / "data")
    frontend_dist_dir: str = str(PROJECT_ROOT / "frontend" / "dist")
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"
    rate_limit_enabled: bool = True
    token_ttl_days: int = 7
    cookie_secure: bool = False  # Set true behind HTTPS in production.
    session_cookie_name: str = "twiggy_session"
    dev_expose_otp: bool = False  # Keep false in production; only true for local dev testing.
    otp_ttl_minutes: int = 5
    otp_max_attempts: int = 5
    payment_webhook_secret: str = "dev-webhook-secret-change-in-prod"
    max_inflight_sheddable: int = 64

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_postgres_url(cls, value: str) -> str:
        # Neon and Render often provide postgres:// or postgresql:// without the psycopg driver.
        if value.startswith("postgres://"):
            return "postgresql+psycopg://" + value[len("postgres://") :]
        if value.startswith("postgresql://"):
            return "postgresql+psycopg://" + value[len("postgresql://") :]
        return value

    @property
    def resolved_data_dir(self) -> Path:
        p = Path(self.data_dir)
        return p if p.is_absolute() else PROJECT_ROOT / p


settings = Settings()
