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
    internal_api_token: str = ""


@dataclass
class DatabaseConfig:
    url: str = ""
    max_pool_size: int = 20
    min_pool_size: int = 2


@dataclass
class S3Config:
    endpoint: str = ""
    region: str = "us-east-1"
    access_key_id: str = ""
    secret_access_key: str = ""
    media_bucket: str = "vihi-media"
    verification_bucket: str = "vihi-verification-artifacts-dev"
    use_path_style: bool = False
    upload_expiry_seconds: int = 900
    multipart_size: int = 100 * 1024 * 1024
    media_cdn_domain: str = ""
    media_cdn_auth_secret: str = ""


@dataclass
class NatsConfig:
    servers: str = "nats://localhost:4222"
    auth_token: str = ""
    subject_ai_events: str = "vihi.ai.analysis.events.v1"
    subject_ai_dlq: str = "vihi.ai.analysis.dlq.v1"
    durable: str = "vihi-ai-worker"


@dataclass
class ServiceConfig:
    max_video_size: int = 100 * 1024 * 1024
    supported_content_types: set[str] = field(default_factory=lambda: {"video/mp4", "video/quicktime"})


@dataclass
class GeminiConfig:
    api_key: str = ""
    model: str = "gemini-2.5-flash"


@dataclass
class WorkerConfig:
    concurrency: int = 2
    ack_progress_interval_seconds: int = 10


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    s3: S3Config = field(default_factory=S3Config)
    nats: NatsConfig = field(default_factory=NatsConfig)
    service: ServiceConfig = field(default_factory=ServiceConfig)
    gemini: GeminiConfig = field(default_factory=GeminiConfig)
    worker: WorkerConfig = field(default_factory=WorkerConfig)


def load_config(*, require_worker_dependencies: bool = False) -> Config:
    db_url = _env("DATABASE_URL")
    if not db_url:
        host = _env("DB_HOST", "localhost")
        port = _env("DB_PORT", "5432")
        user = _env("DB_USER", "vihi")
        password = _env("DB_PASSWORD", "vihi123")
        db_name = _env("DB_NAME", "vihi_ai")
        sslmode = _env("DB_SSLMODE", "disable")
        db_url = f"postgresql://{user}:{password}@{host}:{port}/{db_name}?sslmode={sslmode}"

    cfg = Config(
        server=ServerConfig(
            host=_env("SERVER_HOST", "0.0.0.0"),
            port=_env_int("SERVER_PORT", 8013),
            enable_reflection=_env_bool("SERVER_ENABLE_REFLECTION", True),
            service_name=_env("SERVICE_NAME", "vihi-ai-service"),
            internal_api_token=_env("AI_INTERNAL_API_TOKEN", _env("NATS_AUTH_TOKEN", "")),
        ),
        database=DatabaseConfig(
            url=db_url,
            max_pool_size=_env_int("DB_MAX_OPEN_CONNS", 20),
            min_pool_size=_env_int("DB_MIN_OPEN_CONNS", 2),
        ),
        s3=S3Config(
            endpoint=_env("S3_ENDPOINT", ""),
            region=_env("S3_REGION", "us-east-1"),
            access_key_id=_env("S3_ACCESS_KEY_ID", ""),
            secret_access_key=_env("S3_SECRET_ACCESS_KEY", ""),
            media_bucket=_env("S3_MEDIA_BUCKET", "vihi-media"),
            verification_bucket=_env("S3_VERIFICATION_BUCKET", _env("VERIFICATION_ARTIFACT_BUCKET", "vihi-verification-artifacts-dev")),
            use_path_style=_env_bool("S3_USE_PATH_STYLE", False),
            upload_expiry_seconds=_env_int("S3_UPLOAD_EXPIRY_SECONDS", 900),
            multipart_size=_env_int("S3_MULTIPART_SIZE", 100 * 1024 * 1024),
            media_cdn_domain=_env("MEDIA_CDN_DOMAIN", ""),
            media_cdn_auth_secret=_env("MEDIA_CDN_AUTH_SECRET", ""),
        ),
        nats=NatsConfig(
            servers=_env("NATS_SERVERS", "nats://localhost:4222"),
            auth_token=_env("NATS_AUTH_TOKEN", ""),
            subject_ai_events=_env("NATS_SUBJECT_AI_EVENTS", "vihi.ai.analysis.events.v1"),
            subject_ai_dlq=_env("NATS_SUBJECT_AI_DLQ", "vihi.ai.analysis.dlq.v1"),
            durable=_env("NATS_DURABLE", "vihi-ai-worker"),
        ),
        service=ServiceConfig(
            max_video_size=_env_int("MAX_VIDEO_SIZE", 100 * 1024 * 1024),
        ),
        gemini=GeminiConfig(
            api_key=_env("GEMINI_API_KEY", ""),
            model=_env("GEMINI_MODEL", "gemini-2.5-flash"),
        ),
        worker=WorkerConfig(
            concurrency=_env_int("WORKER_CONCURRENCY", 2),
            ack_progress_interval_seconds=_env_int("WORKER_ACK_PROGRESS_INTERVAL_SECONDS", 10),
        ),
    )
    _validate(cfg, require_worker_dependencies=require_worker_dependencies)
    return cfg


def _validate(cfg: Config, *, require_worker_dependencies: bool) -> None:
    if not cfg.database.url:
        raise ValueError("DATABASE_URL (or DB_* parts) is required")
    if not cfg.s3.access_key_id:
        raise ValueError("S3_ACCESS_KEY_ID is required")
    if not cfg.s3.secret_access_key:
        raise ValueError("S3_SECRET_ACCESS_KEY is required")
    if not cfg.s3.media_bucket:
        raise ValueError("S3_MEDIA_BUCKET is required")
    if not cfg.s3.verification_bucket:
        raise ValueError("S3_VERIFICATION_BUCKET is required")
    if not cfg.nats.servers:
        raise ValueError("NATS_SERVERS is required")
    if not cfg.nats.auth_token:
        raise ValueError("NATS_AUTH_TOKEN is required")
    if not cfg.nats.subject_ai_events:
        raise ValueError("NATS_SUBJECT_AI_EVENTS is required")
    if not cfg.nats.subject_ai_dlq:
        raise ValueError("NATS_SUBJECT_AI_DLQ is required")
    if not cfg.nats.durable:
        raise ValueError("NATS_DURABLE is required")
    if len(cfg.server.internal_api_token.strip()) < 24:
        raise ValueError("AI_INTERNAL_API_TOKEN must be at least 24 characters")
    if cfg.worker.concurrency <= 0:
        raise ValueError("WORKER_CONCURRENCY must be >= 1")
    if cfg.worker.ack_progress_interval_seconds <= 0:
        raise ValueError("WORKER_ACK_PROGRESS_INTERVAL_SECONDS must be >= 1")
    if require_worker_dependencies and not cfg.gemini.api_key:
        raise ValueError("GEMINI_API_KEY is required")
