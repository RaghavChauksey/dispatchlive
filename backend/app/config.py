from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    debug: bool = False
    allow_admin_self_register: bool = True  # Set false in production
    secret_key: str = "dev-secret-key-change-in-production-32bytes"
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "https://dispatchlive.local/mock-cognito"
    jwt_audience: str = "dispatchlive-api"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    cognito_enabled: bool = False
    cognito_region: str = "ap-south-1"
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""

    database_url: str = "sqlite+aiosqlite:///./dispatchlive.db"
    database_sync_url: str = "sqlite:///./dispatchlive.db"

    redis_url: str = "redis://localhost:6379/0"
    redis_enabled: bool = False

    s3_bucket: str = "dispatchlive-pod-dev"
    s3_region: str = "ap-south-1"
    s3_endpoint_url: str = ""

    dispatch_engine_url: str = "http://localhost:8001"
    cors_origins: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173"
    pii_encryption_key: str = ""

    stale_gps_seconds: int = 60
    geofence_radius_meters: float = 50.0
    location_retention_days: int = 30
    rate_limit_per_minute: int = 300

    fcm_enabled: bool = False
    sns_enabled: bool = False
    ses_enabled: bool = False

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
