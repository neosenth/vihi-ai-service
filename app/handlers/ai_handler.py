"""ConnectRPC handler for AIService."""

from __future__ import annotations

import asyncio
import json

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

import ai.v1.ai_pb2 as ai_pb2
from ai.v1.ai_connect import AIService
import common.v1.pagination_pb2 as pagination_pb2

from app.config import Config
from app.services.gig_service import GigService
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
    def __init__(self, cfg: Config, storage: StorageService, gigs: GigService):
        self._cfg = cfg
        self._storage = storage
        self._gigs = gigs

    async def initiate_gig_post_video_analysis_upload(
        self,
        request: ai_pb2.InitiateGigPostVideoAnalysisUploadRequest,
        ctx: RequestContext,
    ) -> ai_pb2.InitiateGigPostVideoAnalysisUploadResponse:
        user_id = _require_user_id(ctx)
        if request.content_type not in self._cfg.service.supported_content_types:
            raise ConnectError(Code.INVALID_ARGUMENT, "unsupported content type")
        if request.file_size <= 0 or request.file_size > self._cfg.service.max_video_size:
            raise ConnectError(Code.INVALID_ARGUMENT, "invalid file size")

        payload = await asyncio.to_thread(
            self._storage.initiate_upload,
            user_id,
            request.filename,
            request.content_type,
            request.file_size,
        )

        resp = ai_pb2.InitiateGigPostVideoAnalysisUploadResponse(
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

    async def submit_gig_post_video_analysis(
        self,
        request: ai_pb2.SubmitGigPostVideoAnalysisRequest,
        ctx: RequestContext,
    ) -> ai_pb2.SubmitGigPostVideoAnalysisResponse:
        user_id = _require_user_id(ctx)
        if ".." in request.s3_key or not request.s3_key.startswith(f"ai/gig-post/{user_id}/"):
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
        await asyncio.to_thread(
            self._storage.head_object,
            request.s3_bucket,
            request.s3_key,
        )

        row, deduped = await self._gigs.submit_gig(
            user_id=user_id,
            s3_bucket=request.s3_bucket,
            s3_key=request.s3_key,
            upload_session_id=request.upload_session_id,
            client_request_id=request.client_request_id,
            force_rerun=request.force_rerun,
            location_latitude=request.location_latitude,
            location_longitude=request.location_longitude,
        )
        return ai_pb2.SubmitGigPostVideoAnalysisResponse(
            gig=_to_proto_gig(row),
            deduplicated=deduped,
        )

    async def get_gig_post_video_analysis_gig(
        self,
        request: ai_pb2.GetGigPostVideoAnalysisGigRequest,
        ctx: RequestContext,
    ) -> ai_pb2.GetGigPostVideoAnalysisGigResponse:
        user_id = _require_user_id(ctx)
        row = await self._gigs.get_gig(request.gig_id)
        if not row:
            raise ConnectError(Code.NOT_FOUND, "gig not found")
        if row["user_id"] != user_id:
            raise ConnectError(Code.PERMISSION_DENIED, "access denied")
        return ai_pb2.GetGigPostVideoAnalysisGigResponse(gig=_to_proto_gig(row))

    async def list_my_gig_post_video_analysis_gigs(
        self,
        request: ai_pb2.ListMyGigPostVideoAnalysisGigsRequest,
        ctx: RequestContext,
    ) -> ai_pb2.ListMyGigPostVideoAnalysisGigsResponse:
        user_id = _require_user_id(ctx)
        page = request.pagination.page or 1
        page_size = request.pagination.page_size or 20
        status = None
        if request.HasField("status_filter"):
            status = _status_to_db(request.status_filter)
        rows, total = await self._gigs.list_gigs(user_id, status, page, page_size)
        total_pages = (total + page_size - 1) // page_size if page_size > 0 else 1
        resp = ai_pb2.ListMyGigPostVideoAnalysisGigsResponse(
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
            resp.gigs.append(_to_proto_gig(row))
        return resp


def _status_to_db(status: int) -> str | None:
    mapping = {
        ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_QUEUED: "queued",
        ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_PROCESSING: "processing",
        ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_SUCCEEDED: "succeeded",
        ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_FAILED: "failed",
        ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_CANCELLED: "cancelled",
    }
    return mapping.get(status)


def _status_to_proto(status: str) -> int:
    mapping = {
        "queued": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_QUEUED,
        "processing": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_PROCESSING,
        "succeeded": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_SUCCEEDED,
        "failed": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_FAILED,
        "cancelled": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_CANCELLED,
    }
    return mapping.get(status, ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_UNSPECIFIED)


def _to_proto_gig(row: dict) -> ai_pb2.GigPostVideoAnalysisGig:
    gig = ai_pb2.GigPostVideoAnalysisGig(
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
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except json.JSONDecodeError:
            result = None
    if isinstance(result, dict):
        tags = result.get("tags", [])
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        gigsite = _gigsite_to_proto(result.get("gigsite"))
        urgency = _urgency_to_proto(result.get("urgency"))
        gig.result.CopyFrom(
            ai_pb2.TaskAnalysisResult(
                category=result.get("category", ""),
                title=result.get("title", ""),
                description=result.get("description", ""),
                estimated_price=int(result.get("estimated_price", result.get("predicted_price", 0))),
                currency=result.get("currency", "INR"),
                tags=tags,
                gigsite=gigsite,
                estimated_duration=result.get("estimated_duration", ""),
                urgency=urgency,
            )
        )
    return gig


def _gigsite_to_proto(value) -> int:
    if isinstance(value, int):
        return value
    token = str(value or "").strip().upper()
    mapping = {
        "GIGSITE_ONSITE": ai_pb2.GIGSITE_ONSITE,
        "ONSITE": ai_pb2.GIGSITE_ONSITE,
        "GIGSITE_OFFSITE": ai_pb2.GIGSITE_OFFSITE,
        "OFFSITE": ai_pb2.GIGSITE_OFFSITE,
        "GIGSITE_HYBRID": ai_pb2.GIGSITE_HYBRID,
        "HYBRID": ai_pb2.GIGSITE_HYBRID,
    }
    return mapping.get(token, ai_pb2.GIGSITE_UNSPECIFIED)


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
