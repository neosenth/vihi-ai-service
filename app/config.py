"""Configuration for vihi-ai-service with video-service style sections."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default)


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    return int(raw)


def _env_bool(key: str, default: bool) -> bool:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8013
    enable_reflection: bool = True
    service_name: str = "vihi-ai-service"


@dataclass
class DatabaseConfig:
    url: str = ""
    max_pool_size: int = 20
    min_pool_size: int = 2


@dataclass
class RedisConfig:
    mode: str = "standalone"
    addr: str = "localhost:6379"
    password: str = ""
    db: int = 0
    key_prefix: str = "ai-service"


@dataclass
class S3Config:
    endpoint: str = ""
    region: str = "us-east-1"
    access_key_id: str = ""
    secret_access_key: str = ""
    media_bucket: str = "vihi-media"
    use_path_style: bool = False
    upload_expiry_seconds: int = 900
    multipart_size: int = 100 * 1024 * 1024
    media_cdn_domain: str = ""
    media_cdn_auth_secret: str = ""


@dataclass
class KafkaConfig:
    brokers: list[str] = field(default_factory=lambda: ["localhost:9092"])
    topic_submitted: str = "vihi.ai.analysis.submitted.v1"
    topic_completed: str = "vihi.ai.analysis.completed.v1"
    topic_failed: str = "vihi.ai.analysis.failed.v1"
    topic_dlq: str = "vihi.ai.analysis.dlq.v1"


@dataclass
class ServiceConfig:
    max_video_size: int = 500 * 1024 * 1024
    default_currency: str = "INR"
    supported_content_types: set[str] = field(default_factory=lambda: {"video/mp4", "video/quicktime"})


@dataclass
class GeminiConfig:
    api_key: str = ""
    model_name: str = "gemini-2.5-flash"
    timeout_seconds: int = 120


@dataclass
class Config:
    server: ServerConfig
    database: DatabaseConfig
    redis: RedisConfig
    s3: S3Config
    kafka: KafkaConfig
    service: ServiceConfig
    gemini: GeminiConfig


def load_config() -> Config:
    db_url = _env("DATABASE_URL")
    if not db_url:
        host = _env("DB_HOST", "localhost")
        port = _env("DB_PORT", "5432")
        user = _env("DB_USER", "vihi")
        password = _env("DB_PASSWORD", "vihi123")
        db_name = _env("DB_NAME", "vihi_ai")
        sslmode = _env("DB_SSLMODE", "disable")
        db_url = f"postgresql://{user}:{password}@{host}:{port}/{db_name}?sslmode={sslmode}"

    brokers = [b.strip() for b in _env("KAFKA_BROKERS", "localhost:9092").split(",") if b.strip()]
    cfg = Config(
        server=ServerConfig(
            host=_env("SERVER_HOST", "0.0.0.0"),
            port=_env_int("SERVER_PORT", 8013),
            enable_reflection=_env_bool("SERVER_ENABLE_REFLECTION", True),
            service_name=_env("SERVICE_NAME", "vihi-ai-service"),
        ),
        database=DatabaseConfig(
            url=db_url,
            max_pool_size=_env_int("DB_MAX_OPEN_CONNS", 20),
            min_pool_size=_env_int("DB_MIN_OPEN_CONNS", 2),
        ),
        redis=RedisConfig(
            mode=_env("REDIS_MODE", "standalone"),
            addr=_env("REDIS_ADDR", "localhost:6379"),
            password=_env("REDIS_PASSWORD", ""),
            db=_env_int("REDIS_DB", 0),
            key_prefix=_env("REDIS_KEY_PREFIX", "ai-service"),
        ),
        s3=S3Config(
            endpoint=_env("S3_ENDPOINT", ""),
            region=_env("S3_REGION", "us-east-1"),
            access_key_id=_env("S3_ACCESS_KEY_ID", ""),
            secret_access_key=_env("S3_SECRET_ACCESS_KEY", ""),
            media_bucket=_env("S3_MEDIA_BUCKET", "vihi-media"),
            use_path_style=_env_bool("S3_USE_PATH_STYLE", False),
            upload_expiry_seconds=_env_int("S3_UPLOAD_EXPIRY_SECONDS", 900),
            multipart_size=_env_int("S3_MULTIPART_SIZE", 100 * 1024 * 1024),
            media_cdn_domain=_env("MEDIA_CDN_DOMAIN", ""),
            media_cdn_auth_secret=_env("MEDIA_CDN_AUTH_SECRET", ""),
        ),
        kafka=KafkaConfig(
            brokers=brokers,
            topic_submitted=_env("KAFKA_TOPIC_AI_SUBMITTED", "vihi.ai.analysis.submitted.v1"),
            topic_completed=_env("KAFKA_TOPIC_AI_COMPLETED", "vihi.ai.analysis.completed.v1"),
            topic_failed=_env("KAFKA_TOPIC_AI_FAILED", "vihi.ai.analysis.failed.v1"),
            topic_dlq=_env("KAFKA_TOPIC_AI_DLQ", "vihi.ai.analysis.dlq.v1"),
        ),
        service=ServiceConfig(
            max_video_size=_env_int("MAX_VIDEO_SIZE", 500 * 1024 * 1024),
            default_currency=_env("DEFAULT_CURRENCY", "INR").upper(),
        ),
        gemini=GeminiConfig(
            api_key=_env("GEMINI_API_KEY", ""),
            model_name=_env("GEMINI_MODEL", "gemini-2.5-flash"),
            timeout_seconds=_env_int("GEMINI_TIMEOUT_SECONDS", 120),
        ),
    )
    _validate(cfg)
    return cfg


def _validate(cfg: Config) -> None:
    if not cfg.database.url:
        raise ValueError("DATABASE_URL (or DB_* parts) is required")
    if not cfg.s3.access_key_id:
        raise ValueError("S3_ACCESS_KEY_ID is required")
    if not cfg.s3.secret_access_key:
        raise ValueError("S3_SECRET_ACCESS_KEY is required")
    if not cfg.s3.media_bucket:
        raise ValueError("S3_MEDIA_BUCKET is required")
    if not cfg.kafka.brokers:
        raise ValueError("KAFKA_BROKERS is required")
    if not cfg.gemini.api_key:
        raise ValueError("GEMINI_API_KEY is required")
