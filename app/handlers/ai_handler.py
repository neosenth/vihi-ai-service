"""ConnectRPC handler for AIService."""

from __future__ import annotations

import asyncio

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

import ai.v1.ai_pb2 as ai_pb2
from ai.v1.ai_connect import AIService
import common.v1.pagination_pb2 as pagination_pb2

from app.analysis_contract import JOB_TYPE_GIG_POST, JOB_TYPE_NORMAL_POST
from app.config import Config
from app.result_mapper import to_proto_job
from app.services.job_service import JobService
from app.services.storage_service import StorageService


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
    def __init__(self, cfg: Config, storage: StorageService, jobs: JobService):
        self._cfg = cfg
        self._storage = storage
        self._jobs = jobs

    async def initiate_post_media_analysis_upload(
        self,
        request: ai_pb2.InitiatePostMediaAnalysisUploadRequest,
        ctx: RequestContext,
    ) -> ai_pb2.InitiatePostMediaAnalysisUploadResponse:
        user_id = _require_user_id(ctx)
        job_type = _proto_job_type_to_db(request.job_type)
        if not job_type:
            raise ConnectError(Code.INVALID_ARGUMENT, "job_type is required")
        if request.content_type not in self._cfg.service.supported_content_types:
            raise ConnectError(Code.INVALID_ARGUMENT, "unsupported content type")
        if request.file_size <= 0 or request.file_size > self._cfg.service.max_video_size:
            raise ConnectError(Code.INVALID_ARGUMENT, "invalid file size")

        payload = await asyncio.to_thread(
            self._storage.initiate_upload,
            user_id,
            job_type,
            request.filename,
            request.content_type,
            request.file_size,
        )

        resp = ai_pb2.InitiatePostMediaAnalysisUploadResponse(
            upload_session_id=payload["upload_session_id"],
            upload_url=payload["upload_url"],
            upload_id=payload["upload_id"],
            headers=payload["headers"],
            expires_at=payload["expires_at"],
            is_multipart=payload["is_multipart"],
            s3_bucket=payload["s3_bucket"],
            s3_key=payload["s3_key"],
        )
        for part in payload["parts"]:
            resp.parts.append(
                ai_pb2.UploadPart(
                    part_number=part["part_number"],
                    upload_url=part["upload_url"],
                    start_byte=part["start_byte"],
                    end_byte=part["end_byte"],
                )
            )
        return resp

    async def submit_post_media_analysis(
        self,
        request: ai_pb2.SubmitPostMediaAnalysisRequest,
        ctx: RequestContext,
    ) -> ai_pb2.SubmitPostMediaAnalysisResponse:
        user_id = _require_user_id(ctx)
        job_type = _proto_job_type_to_db(request.job_type)
        if not job_type:
            raise ConnectError(Code.INVALID_ARGUMENT, "job_type is required")
        if request.s3_bucket != self._cfg.s3.media_bucket:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid object bucket")
        if not _owns_analysis_key(request.s3_key, user_id, job_type):
            raise ConnectError(Code.PERMISSION_DENIED, "invalid object ownership")

        if request.upload_id and request.parts:
            parts_list = [{"part_number": p.part_number, "etag": p.etag} for p in request.parts]
            await asyncio.to_thread(
                self._storage.complete_multipart,
                request.s3_bucket,
                request.s3_key,
                request.upload_id,
                parts_list,
            )
        await asyncio.to_thread(self._storage.head_object, request.s3_bucket, request.s3_key)

        row, deduped = await self._jobs.submit_job(
            user_id=user_id,
            job_type=job_type,
            s3_bucket=request.s3_bucket,
            s3_key=request.s3_key,
            upload_session_id=request.upload_session_id,
            client_request_id=request.client_request_id,
            force_rerun=request.force_rerun,
            location_latitude=request.location_latitude,
            location_longitude=request.location_longitude,
        )
        return ai_pb2.SubmitPostMediaAnalysisResponse(job=to_proto_job(row), deduplicated=deduped)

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


def _owns_analysis_key(s3_key: str, user_id: str, job_type: str) -> bool:
    if not s3_key or ".." in s3_key:
        return False
    expected_prefix = f"ai/post-media/{job_type.replace('_', '-')}/{user_id}/"
    if not s3_key.startswith(expected_prefix):
        return False
    parts = s3_key.split("/")
    return len(parts) >= 7 and parts[0] == "ai" and parts[1] == "post-media" and parts[5] == "source"
