"""
Configuration management. All env vars documented here.
"""

from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # === API Server ===
    API_HOST: str = Field(default="0.0.0.0", description="FastAPI bind host")
    API_PORT: int = Field(default=8000, description="FastAPI bind port")
    API_WORKERS: int = Field(default=1, description="Uvicorn worker processes")
    LOG_LEVEL: str = Field(default="INFO", description="Python logging level")

    # === Database ===
    DATABASE_URL: str = Field(
        default="postgresql://sentinel:sentinel@localhost:5432/sentinel",
        description="PostgreSQL connection string",
    )
    REDIS_URL: str = Field(
        default="redis://localhost:6379/0",
        description="Redis connection string",
    )

    # === Probe Fleet ===
    MIN_PROBE_NODES: int = Field(default=3, description="Minimum healthy probe nodes")
    PROBE_TIMEOUT_SECONDS: int = Field(default=30, description="Max time per probe")
    PROBE_BATCH_SIZE: int = Field(default=10, description="Probes per batch dispatch")
    # Cap variation matrix size for MVP so queues don't explode
    PROBE_MATRIX_MAX_PROFILES: int = Field(
        default=12, description="Max fingerprint variants dispatched per target tick"
    )

    # === Detection Classifier ===
    CLASSIFIER_MIN_SAMPLES: int = Field(default=50, description="Min probes before training")
    CLASSIFIER_DRIFT_THRESHOLD: float = Field(
        default=0.3, description="Feature importance drift to trigger alert"
    )
    CLASSIFIER_MODEL_PATH: str = Field(
        default="./models", description="Where to save trained models"
    )

    # === Patch Engine ===
    PATCH_MIN_PROBES: int = Field(default=10, description="Probes per patch A/B test")
    PATCH_SUCCESS_THRESHOLD: float = Field(
        default=0.9, description="Min success rate to accept patch"
    )
    PATCH_MAX_CANDIDATES: int = Field(default=5, description="Max candidate patches per vector")

    # === Fingerprint Distribution ===
    FINGERPRINT_CACHE_TTL_SECONDS: int = Field(
        default=60, description="Redis cache TTL for fingerprints"
    )
    PATCH_PUSH_INTERVAL_SECONDS: int = Field(
        default=5, description="WebSocket push interval for urgent patches"
    )

    # === Security ===
    API_KEY_HEADER: str = Field(default="X-Sentinel-API-Key")
    ADMIN_API_KEY: Optional[str] = Field(
        default=None, description="Admin API key for sensitive ops"
    )
    ALLOW_UNAUTHENTICATED_ADMIN: bool = Field(
        default=True,
        description=(
            "When ADMIN_API_KEY is empty, allow admin routes (local/dev only). "
            "Set false in shared/prod so missing keys fail closed."
        ),
    )
    CORS_ORIGINS: str = Field(
        default="*",
        description=(
            "Comma-separated allowed CORS origins. "
            "Use explicit origins in production; '*' disables credentials."
        ),
    )
    # When True, probe URL DNS must resolve and must not point at private IPs.
    PROBE_URL_RESOLVE_DNS: bool = Field(
        default=True,
        description="Resolve probe hostnames and reject private/link-local results",
    )


settings = Settings()
