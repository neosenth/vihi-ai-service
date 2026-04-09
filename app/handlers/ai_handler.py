"""ConnectRPC handler for AIService."""

from __future__ import annotations

import asyncio

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

import ai.v1.ai_pb2 as ai_pb2
from ai.v1.ai_connect import AIService
import common.v1.pagination_pb2 as pagination_pb2

from app.config import Config
from app.result_mapper import to_proto_gig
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
            gig=to_proto_gig(row),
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
        return ai_pb2.GetGigPostVideoAnalysisGigResponse(gig=to_proto_gig(row))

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
            resp.gigs.append(to_proto_gig(row))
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
