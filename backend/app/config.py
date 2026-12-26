from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


KNOWN_DEFAULT_SECRETS = {
    "dev-secret-key-change-in-production-32bytes",
    "change-me-in-production-use-secrets-manager",
    "secret",
    "changeme",
    "",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    debug: bool = False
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
    dispatch_internal_token: str = ""
    cors_origins: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173"
    pii_encryption_key: str = ""

    stale_gps_seconds: int = 60
    geofence_radius_meters: float = 50.0
    location_retention_days: int = 30
    rate_limit_per_minute: int = 300

    fcm_enabled: bool = False
    sns_enabled: bool = False
    ses_enabled: bool = False

    # Routing & Traffic (optional TomTom API key; falls back to free OSRM + Open-Meteo + GPS hotspots)
    tomtom_api_key: str = ""
    # Optional separate referrer-restricted TomTom key strictly for browser raster traffic tiles
    tomtom_tile_api_key: str = ""
    osrm_base_url: str = "https://router.project-osrm.org"

    # Auto-dispatch loop settings
    auto_dispatch_enabled: bool = False
    auto_dispatch_interval_seconds: int = 25
    auto_dispatch_confidence_threshold: float = 0.55
    auto_dispatch_min_deadline_margin_min: float = 5.0
    auto_dispatch_offer_window_seconds: int = 30
    auto_dispatch_max_offer_attempts: int = 3

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def validate_production_secrets(self) -> None:
        if self.app_env.lower() in ("prod", "production"):
            key = (self.secret_key or "").strip()
            if key in KNOWN_DEFAULT_SECRETS or "change-me" in key.lower() or "dev-secret" in key.lower():
                raise RuntimeError("Refusing to start in production with a default or placeholder SECRET_KEY.")
            if len(key) < 32:
                raise RuntimeError("Refusing to start in production: SECRET_KEY must be at least 32 characters.")


@lru_cache
def get_settings() -> Settings:
    return Settings()
