"""ConnectRPC handler for AIService."""

from __future__ import annotations

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

import ai.v1.ai_pb2 as ai_pb2
from ai.v1.ai_connect import AIService
import common.v1.pagination_pb2 as pagination_pb2

from app.config import Config
from app.services.job_service import JobService
from app.services.storage_service import StorageService


def _header_get(ctx: RequestContext, key: str) -> str:
    target = key.lower()

    def _to_text(value) -> str:
        if value is None:
            return ""
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="ignore")
        return str(value)

    def _first(value) -> str:
        if isinstance(value, (list, tuple)):
            return _to_text(value[0]) if value else ""
        return _to_text(value)

    for candidate in ("metadata", "headers", "request_headers", "request"):
        data = getattr(ctx, candidate, None)
        if data is None:
            continue
        if candidate == "request":
            data = getattr(data, "headers", None)
            if data is None:
                continue

        # Fast path for mapping-like header containers.
        if isinstance(data, dict) or hasattr(data, "get"):
            for lookup in (key, key.lower(), key.upper(), key.encode("utf-8"), key.lower().encode("utf-8")):
                try:
                    val = data.get(lookup)  # type: ignore[call-arg]
                except Exception:
                    val = None
                if val:
                    return _first(val)

        # Fallback path for containers that don't support canonical lookups.
        if hasattr(data, "items"):
            try:
                items = data.items()
            except Exception:
                items = []
            for raw_name, raw_val in items:
                name = _to_text(raw_name).lower()
                if name == target:
                    return _first(raw_val)
    return ""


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

    async def initiate_video_analysis_upload(
        self,
        request: ai_pb2.InitiateVideoAnalysisUploadRequest,
        ctx: RequestContext,
    ) -> ai_pb2.InitiateVideoAnalysisUploadResponse:
        user_id = _require_user_id(ctx)
        if request.content_type not in self._cfg.service.supported_content_types:
            raise ConnectError(Code.INVALID_ARGUMENT, "unsupported content type")
        if request.file_size <= 0 or request.file_size > self._cfg.service.max_video_size:
            raise ConnectError(Code.INVALID_ARGUMENT, "invalid file size")

        payload = self._storage.initiate_upload(
            user_id=user_id,
            filename=request.filename,
            content_type=request.content_type,
            file_size=request.file_size,
        )

        resp = ai_pb2.InitiateVideoAnalysisUploadResponse(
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

    async def submit_video_analysis(
        self,
        request: ai_pb2.SubmitVideoAnalysisRequest,
        ctx: RequestContext,
    ) -> ai_pb2.SubmitVideoAnalysisResponse:
        user_id = _require_user_id(ctx)
        expected_prefix = f"ai/{user_id}/"
        if not request.s3_key.startswith(expected_prefix):
            raise ConnectError(Code.PERMISSION_DENIED, "invalid object ownership")

        if request.upload_id and request.parts:
            self._storage.complete_multipart(
                bucket=request.s3_bucket,
                key=request.s3_key,
                upload_id=request.upload_id,
                parts=[{"part_number": p.part_number, "etag": p.etag} for p in request.parts],
            )
        self._storage.head_object(request.s3_bucket, request.s3_key)

        row, deduped = await self._jobs.submit_job(
            user_id=user_id,
            s3_bucket=request.s3_bucket,
            s3_key=request.s3_key,
            upload_session_id=request.upload_session_id,
            client_request_id=request.client_request_id,
            force_rerun=request.force_rerun,
            location_latitude=request.location_latitude,
            location_longitude=request.location_longitude,
        )
        return ai_pb2.SubmitVideoAnalysisResponse(
            job=_to_proto_job(row),
            deduplicated=deduped,
        )

    async def get_video_analysis_job(
        self,
        request: ai_pb2.GetVideoAnalysisJobRequest,
        ctx: RequestContext,
    ) -> ai_pb2.GetVideoAnalysisJobResponse:
        user_id = _require_user_id(ctx)
        row = await self._jobs.get_job(request.job_id)
        if not row:
            raise ConnectError(Code.NOT_FOUND, "job not found")
        if row["user_id"] != user_id:
            raise ConnectError(Code.PERMISSION_DENIED, "access denied")
        return ai_pb2.GetVideoAnalysisJobResponse(job=_to_proto_job(row))

    async def list_my_video_analysis_jobs(
        self,
        request: ai_pb2.ListMyVideoAnalysisJobsRequest,
        ctx: RequestContext,
    ) -> ai_pb2.ListMyVideoAnalysisJobsResponse:
        user_id = _require_user_id(ctx)
        page = request.pagination.page or 1
        page_size = request.pagination.page_size or 20
        status = None
        if request.HasField("status_filter"):
            status = _status_to_db(request.status_filter)
        rows, total = await self._jobs.list_jobs(user_id, status, page, page_size)
        total_pages = (total + page_size - 1) // page_size if page_size > 0 else 1
        resp = ai_pb2.ListMyVideoAnalysisJobsResponse(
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
            resp.jobs.append(_to_proto_job(row))
        return resp


def _status_to_db(status: int) -> str | None:
    mapping = {
        ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_QUEUED: "queued",
        ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_PROCESSING: "processing",
        ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_SUCCEEDED: "succeeded",
        ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_FAILED: "failed",
        ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_CANCELLED: "cancelled",
    }
    return mapping.get(status)


def _status_to_proto(status: str) -> int:
    mapping = {
        "queued": ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_QUEUED,
        "processing": ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_PROCESSING,
        "succeeded": ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_SUCCEEDED,
        "failed": ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_FAILED,
        "cancelled": ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_CANCELLED,
    }
    return mapping.get(status, ai_pb2.VIDEO_ANALYSIS_JOB_STATUS_UNSPECIFIED)


def _to_proto_job(row: dict) -> ai_pb2.VideoAnalysisJob:
    job = ai_pb2.VideoAnalysisJob(
        id=row["id"],
        user_id=row["user_id"],
        status=_status_to_proto(row["status"]),
        s3_bucket=row["s3_bucket"],
        s3_key=row["s3_key"],
        client_request_id=row["client_request_id"],
        deduplicated=row["deduplicated"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )
    result = row.get("result_json")
    if isinstance(result, dict):
        tags = result.get("tags", [])
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        jobsite = _jobsite_to_proto(result.get("jobsite"))
        urgency = _urgency_to_proto(result.get("urgency"))
        job.result.CopyFrom(
            ai_pb2.TaskAnalysisResult(
                category=result.get("category", ""),
                title=result.get("title", ""),
                description=result.get("description", ""),
                estimated_price=int(result.get("estimated_price", 0)),
                currency=result.get("currency", "INR"),
                tags=tags,
                jobsite=jobsite,
                estimated_duration=result.get("estimated_duration", ""),
                urgency=urgency,
            )
        )
    return job


def _jobsite_to_proto(value) -> int:
    if isinstance(value, int):
        return value
    token = str(value or "").strip().upper()
    mapping = {
        "JOBSITE_ONSITE": ai_pb2.JOBSITE_ONSITE,
        "ONSITE": ai_pb2.JOBSITE_ONSITE,
        "JOBSITE_OFFSITE": ai_pb2.JOBSITE_OFFSITE,
        "OFFSITE": ai_pb2.JOBSITE_OFFSITE,
        "JOBSITE_HYBRID": ai_pb2.JOBSITE_HYBRID,
        "HYBRID": ai_pb2.JOBSITE_HYBRID,
    }
    return mapping.get(token, ai_pb2.JOBSITE_UNSPECIFIED)


def _urgency_to_proto(value) -> int:
    if isinstance(value, int):
        return value
    token = str(value or "").strip().upper()
    mapping = {
        "URGENCY_URGENT": ai_pb2.URGENCY_URGENT,
        "URGENT": ai_pb2.URGENCY_URGENT,
        "URGENCY_HIGH_PRIORITY": ai_pb2.URGENCY_HIGH_PRIORITY,
        "HIGH_PRIORITY": ai_pb2.URGENCY_HIGH_PRIORITY,
        "URGENCY_REGULAR": ai_pb2.URGENCY_REGULAR,
        "REGULAR": ai_pb2.URGENCY_REGULAR,
    }
    return mapping.get(token, ai_pb2.URGENCY_UNSPECIFIED)
