"""ConnectRPC handler for AIService."""

from __future__ import annotations

import asyncio
import hashlib
import re

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

import ai.v1.ai_pb2 as ai_pb2
from ai.v1.ai_connect import AIService
import common.v1.pagination_pb2 as pagination_pb2

from app.analysis_contract import JOB_TYPE_GIG_POST, JOB_TYPE_NORMAL_POST
from app.config import Config
from app.gemini_analyzer import GeminiAnalyzer
from app.result_mapper import to_proto_job
from app.services.job_service import JobService
from app.services.storage_service import StorageService

_FILENAME_UNSAFE = re.compile(r"\.\.|[\x00-\x1f\\/]")


def _header_get(ctx: RequestContext, key: str) -> str:
    headers = ctx.request_headers()
    val = headers.get(key, "")
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore")
    return str(val) if val else ""


def _require_user_id(ctx: RequestContext) -> str:
    user_id = _header_get(ctx, "X-User-ID")
    authenticated = _header_get(ctx, "X-Authenticated")
    if not user_id or str(authenticated).lower() != "true":
        raise ConnectError(Code.UNAUTHENTICATED, "authentication required")
    return user_id


class AIHandler(AIService):
    def __init__(
        self,
        cfg: Config,
        storage: StorageService,
        jobs: JobService,
        analyzer: GeminiAnalyzer | None = None,
    ):
        self._cfg = cfg
        self._storage = storage
        self._jobs = jobs
        self._analyzer = analyzer or GeminiAnalyzer(cfg)

    async def analyze_post_media_preview(
        self,
        request: ai_pb2.AnalyzePostMediaPreviewRequest,
        ctx: RequestContext,
    ) -> ai_pb2.AnalyzePostMediaPreviewResponse:
        user_id = _require_user_id(ctx)
        job_type = _proto_job_type_to_db(request.job_type)
        if not job_type:
            raise ConnectError(Code.INVALID_ARGUMENT, "job_type is required")
        filename = request.filename.strip()
        if not filename or _FILENAME_UNSAFE.search(filename):
            raise ConnectError(Code.INVALID_ARGUMENT, "invalid filename")
        content_type = request.content_type.strip().lower()
        if content_type not in self._cfg.service.supported_content_types:
            raise ConnectError(Code.INVALID_ARGUMENT, "unsupported content type")
        media = bytes(request.media)
        if not media:
            raise ConnectError(Code.INVALID_ARGUMENT, "media is required")
        if len(media) > self._cfg.service.inline_preview_max_bytes:
            raise ConnectError(Code.INVALID_ARGUMENT, "media exceeds inline preview limit")

        media_sha256 = hashlib.sha256(media).hexdigest()
        row, deduped = await self._jobs.create_direct_post_job(
            user_id=user_id,
            job_type=job_type,
            client_request_id=request.client_request_id,
            force_rerun=request.force_rerun,
            location_latitude=request.location_latitude,
            location_longitude=request.location_longitude,
            media_sha256=media_sha256,
            media_size_bytes=len(media),
            content_type=content_type,
        )
        if _is_completed_direct_preview(row):
            return ai_pb2.AnalyzePostMediaPreviewResponse(job=to_proto_job(row), deduplicated=deduped)

        archive_location = self._storage.post_analysis_archive_location(
            user_id=user_id,
            job_id=row["id"],
            job_type=job_type,
            filename=filename,
        )
        archive_task = asyncio.create_task(
            asyncio.wait_for(
                asyncio.to_thread(
                    self._storage.put_post_analysis_archive,
                    user_id=user_id,
                    job_id=row["id"],
                    job_type=job_type,
                    filename=filename,
                    content_type=content_type,
                    media=media,
                ),
                timeout=self._cfg.service.archive_upload_timeout_seconds,
            )
        )
        analysis_task = None
        if not row.get("result_json"):
            analysis_task = asyncio.create_task(
                self._analyzer.analyze_inline_bytes(
                    media,
                    filename,
                    content_type,
                    job_type=job_type,
                    latitude=row.get("location_latitude"),
                    longitude=row.get("location_longitude"),
                )
            )

        analysis_result = row.get("result_json")
        analysis_error: Exception | None = None
        archive_result: dict | None = None
        archive_error: Exception | None = None

        if analysis_task is not None:
            try:
                analysis_result = await analysis_task
            except Exception as exc:  # noqa: BLE001
                analysis_error = exc

        try:
            archive_result = await archive_task
        except Exception as exc:  # noqa: BLE001
            archive_error = exc

        if archive_result:
            row = await self._jobs.mark_archive_stored(
                row["id"],
                s3_bucket=archive_result["s3_bucket"],
                s3_key=archive_result["s3_key"],
            ) or row
        elif archive_error:
            error_message = _sanitize_error_message(archive_error)
            row = await self._jobs.mark_archive_failed(row["id"], error_message) or row
            repair_row = {
                **row,
                "s3_bucket": archive_location["s3_bucket"],
                "s3_key": archive_location["s3_key"],
            }
            await self._jobs.publish_archive_repair_requested(repair_row)

        if analysis_error:
            row = await self._jobs.mark_failed(row["id"], _sanitize_error_message(analysis_error)) or row
            raise ConnectError(Code.UNAVAILABLE, f"AI analysis failed: {row['error_message']}")

        row = await self._jobs.mark_succeeded(row["id"], analysis_result) or row

        if archive_error:
            raise ConnectError(Code.UNAVAILABLE, f"AI preview archive failed: {row['archive_error_message']}")

        row = await self._jobs.get_job(row["id"]) or row
        return ai_pb2.AnalyzePostMediaPreviewResponse(
            job=to_proto_job(row),
            deduplicated=deduped,
        )

    async def get_post_media_analysis_job(
        self,
        request: ai_pb2.GetPostMediaAnalysisJobRequest,
        ctx: RequestContext,
    ) -> ai_pb2.GetPostMediaAnalysisJobResponse:
        user_id = _require_user_id(ctx)
        row = await self._jobs.get_job(request.job_id)
        if not row:
            raise ConnectError(Code.NOT_FOUND, "analysis job not found")
        if row["user_id"] != user_id:
            raise ConnectError(Code.PERMISSION_DENIED, "access denied")
        return ai_pb2.GetPostMediaAnalysisJobResponse(job=to_proto_job(row))

    async def list_my_post_media_analysis_jobs(
        self,
        request: ai_pb2.ListMyPostMediaAnalysisJobsRequest,
        ctx: RequestContext,
    ) -> ai_pb2.ListMyPostMediaAnalysisJobsResponse:
        user_id = _require_user_id(ctx)
        page = request.pagination.page or 1
        page_size = request.pagination.page_size or 20
        status = None
        if request.HasField("status_filter"):
            status = _status_to_db(request.status_filter)
        job_type = None
        if request.HasField("job_type_filter"):
            job_type = _proto_job_type_to_db(request.job_type_filter)
        rows, total = await self._jobs.list_jobs(user_id, job_type, status, page, page_size)
        total_pages = (total + page_size - 1) // page_size if page_size > 0 else 1
        resp = ai_pb2.ListMyPostMediaAnalysisJobsResponse(
            pagination=pagination_pb2.PaginationResponse(
                page=page,
                page_size=page_size,
                total_pages=total_pages,
                total_items=total,
                has_next=page < total_pages,
                has_previous=page > 1,
            )
        )
        for row in rows:
            resp.jobs.append(to_proto_job(row))
        return resp


def _proto_job_type_to_db(job_type: int) -> str:
    mapping = {
        ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_NORMAL_POST: JOB_TYPE_NORMAL_POST,
        ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST: JOB_TYPE_GIG_POST,
    }
    return mapping.get(job_type, "")


def _status_to_db(status: int) -> str | None:
    mapping = {
        ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_QUEUED: "queued",
        ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_PROCESSING: "processing",
        ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_SUCCEEDED: "succeeded",
        ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_FAILED: "failed",
        ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_CANCELLED: "cancelled",
    }
    return mapping.get(status)


def _is_completed_direct_preview(row: dict) -> bool:
    return bool(
        row.get("status") == "succeeded"
        and row.get("archive_status") == "stored"
        and row.get("result_json")
    )


def _sanitize_error_message(exc: Exception, max_len: int = 500) -> str:
    msg = str(exc).strip() or exc.__class__.__name__
    for sep in ("\n", "\r", "  File ", "Traceback", "  at "):
        if sep in msg:
            msg = msg.split(sep)[0].strip()
    return msg[:max_len] if len(msg) > max_len else msg
