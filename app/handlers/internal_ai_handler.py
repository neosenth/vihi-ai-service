"""Internal ConnectRPC handler for service-to-service AI jobs."""

from __future__ import annotations

import json
from typing import Any

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

import ai.v1.ai_pb2 as ai_pb2
from ai.v1.ai_connect import InternalAIService

from app.config import Config
from app.result_mapper import to_proto_selfie_liveness_job
from app.services.job_service import JobService


def _header_get(ctx: RequestContext, key: str) -> str:
    headers = ctx.request_headers()
    val = headers.get(key, "")
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore")
    return str(val) if val else ""


class InternalAIHandler(InternalAIService):
    def __init__(self, cfg: Config, jobs: JobService):
        self._cfg = cfg
        self._jobs = jobs

    async def create_selfie_liveness_analysis_job(
        self,
        request: ai_pb2.CreateSelfieLivenessAnalysisJobRequest,
        ctx: RequestContext,
    ) -> ai_pb2.CreateSelfieLivenessAnalysisJobResponse:
        self._require_internal(ctx)
        self._validate_liveness_request(request)

        row, deduped = await self._jobs.submit_selfie_liveness_job(
            attempt_id=request.attempt_id,
            user_id=request.user_id,
            s3_bucket=request.s3_bucket,
            s3_key=request.s3_key,
            video_sha256=request.video_sha256,
            challenge_sequence=list(request.challenge_sequence),
            challenge_nonce=request.challenge_nonce,
            challenge_expires_at=request.challenge_expires_at,
            prompt_timing_windows=[
                {"action": w.action, "start_ms": w.start_ms, "end_ms": w.end_ms}
                for w in request.prompt_timing_windows
            ],
            ml_kit_telemetry=_decode_json_object(request.ml_kit_telemetry_json, "ml_kit_telemetry_json"),
            client_capture_started_at=request.client_capture_started_at,
            client_capture_completed_at=request.client_capture_completed_at,
            client_request_id=request.client_request_id,
            force_rerun=request.force_rerun,
            location_latitude=request.location_latitude,
            location_longitude=request.location_longitude,
        )
        return ai_pb2.CreateSelfieLivenessAnalysisJobResponse(
            job=to_proto_selfie_liveness_job(row),
            deduplicated=deduped,
        )

    async def get_selfie_liveness_analysis_job(
        self,
        request: ai_pb2.GetSelfieLivenessAnalysisJobRequest,
        ctx: RequestContext,
    ) -> ai_pb2.GetSelfieLivenessAnalysisJobResponse:
        self._require_internal(ctx)
        row = await self._jobs.get_job(request.job_id)
        if not row:
            raise ConnectError(Code.NOT_FOUND, "selfie liveness analysis job not found")
        if row["job_type"] != "selfie_liveness":
            raise ConnectError(Code.NOT_FOUND, "selfie liveness analysis job not found")
        return ai_pb2.GetSelfieLivenessAnalysisJobResponse(job=to_proto_selfie_liveness_job(row))

    def _require_internal(self, ctx: RequestContext) -> None:
        token = _header_get(ctx, "X-Service-Token")
        service_name = _header_get(ctx, "X-Service-Name")
        if not service_name or token != self._cfg.server.internal_api_token:
            raise ConnectError(Code.UNAUTHENTICATED, "internal service authentication required")

    def _validate_liveness_request(self, request: ai_pb2.CreateSelfieLivenessAnalysisJobRequest) -> None:
        required = {
            "attempt_id": request.attempt_id,
            "user_id": request.user_id,
            "s3_bucket": request.s3_bucket,
            "s3_key": request.s3_key,
            "video_sha256": request.video_sha256,
            "challenge_nonce": request.challenge_nonce,
        }
        missing = [name for name, value in required.items() if not str(value or "").strip()]
        if missing:
            raise ConnectError(Code.INVALID_ARGUMENT, f"missing required fields: {', '.join(missing)}")
        if request.s3_bucket != self._cfg.s3.verification_bucket:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid liveness video bucket")
        if not request.s3_key.startswith("verification/selfie/") or ".." in request.s3_key:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid liveness video object key")
        if len(request.challenge_sequence) < 3:
            raise ConnectError(Code.INVALID_ARGUMENT, "challenge_sequence is too short")
        if not request.prompt_timing_windows:
            raise ConnectError(Code.INVALID_ARGUMENT, "prompt_timing_windows is required")
        if request.client_capture_completed_at and request.client_capture_started_at:
            if request.client_capture_completed_at <= request.client_capture_started_at:
                raise ConnectError(Code.INVALID_ARGUMENT, "capture timestamps are invalid")
        _decode_json_object(request.ml_kit_telemetry_json, "ml_kit_telemetry_json")


def _decode_json_object(raw: str, field_name: str) -> dict[str, Any]:
    if not raw:
        return {}
    if len(raw) > 64_000:
        raise ConnectError(Code.INVALID_ARGUMENT, f"{field_name} is too large")
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConnectError(Code.INVALID_ARGUMENT, f"{field_name} must be valid JSON") from exc
    if not isinstance(decoded, dict):
        raise ConnectError(Code.INVALID_ARGUMENT, f"{field_name} must be a JSON object")
    return decoded

