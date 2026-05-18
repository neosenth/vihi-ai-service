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
from app.result_mapper import to_proto_government_id_face_match_job, to_proto_selfie_liveness_job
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
            liveness_mode=request.liveness_mode,
            capture_profile_version=request.capture_profile_version,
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

    async def create_government_id_face_match_job(
        self,
        request: ai_pb2.CreateGovernmentIdFaceMatchJobRequest,
        ctx: RequestContext,
    ) -> ai_pb2.CreateGovernmentIdFaceMatchJobResponse:
        self._require_internal(ctx)
        self._validate_government_id_face_match_request(request)

        row, deduped = await self._jobs.submit_government_id_face_match_job(
            attempt_id=request.attempt_id,
            user_id=request.user_id,
            selfie_artifact_id=request.selfie_artifact_id,
            aadhaar_portrait_artifact_id=request.aadhaar_portrait_artifact_id,
            selfie_s3_bucket=request.selfie_s3_bucket,
            selfie_s3_key=request.selfie_s3_key,
            aadhaar_portrait_s3_bucket=request.aadhaar_portrait_s3_bucket,
            aadhaar_portrait_s3_key=request.aadhaar_portrait_s3_key,
            provider=request.provider,
            min_similarity=request.min_similarity,
            metadata=_decode_json_object(request.metadata_json, "metadata_json"),
            client_request_id=request.client_request_id,
            force_rerun=request.force_rerun,
        )
        return ai_pb2.CreateGovernmentIdFaceMatchJobResponse(
            job=to_proto_government_id_face_match_job(row),
            deduplicated=deduped,
        )

    async def get_government_id_face_match_job(
        self,
        request: ai_pb2.GetGovernmentIdFaceMatchJobRequest,
        ctx: RequestContext,
    ) -> ai_pb2.GetGovernmentIdFaceMatchJobResponse:
        self._require_internal(ctx)
        row = await self._jobs.get_job(request.job_id)
        if not row:
            raise ConnectError(Code.NOT_FOUND, "government ID face match job not found")
        if row["job_type"] != "government_id_face_match":
            raise ConnectError(Code.NOT_FOUND, "government ID face match job not found")
        return ai_pb2.GetGovernmentIdFaceMatchJobResponse(job=to_proto_government_id_face_match_job(row))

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
            "liveness_mode": request.liveness_mode,
            "capture_profile_version": request.capture_profile_version,
        }
        missing = [name for name, value in required.items() if not str(value or "").strip()]
        if missing:
            raise ConnectError(Code.INVALID_ARGUMENT, f"missing required fields: {', '.join(missing)}")
        if request.s3_bucket != self._cfg.s3.verification_bucket:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid liveness video bucket")
        if not request.s3_key.startswith("verification/selfie/") or ".." in request.s3_key:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid liveness video object key")
        if request.liveness_mode != "passive_mlkit":
            raise ConnectError(Code.INVALID_ARGUMENT, "unsupported liveness_mode")
        if request.capture_profile_version != "selfie-native-adaptive-v1":
            raise ConnectError(Code.INVALID_ARGUMENT, "unsupported capture_profile_version")
        if request.client_capture_completed_at and request.client_capture_started_at:
            if request.client_capture_completed_at <= request.client_capture_started_at:
                raise ConnectError(Code.INVALID_ARGUMENT, "capture timestamps are invalid")
        _decode_json_object(request.ml_kit_telemetry_json, "ml_kit_telemetry_json")

    def _validate_government_id_face_match_request(self, request: ai_pb2.CreateGovernmentIdFaceMatchJobRequest) -> None:
        required = {
            "attempt_id": request.attempt_id,
            "user_id": request.user_id,
            "selfie_artifact_id": request.selfie_artifact_id,
            "aadhaar_portrait_artifact_id": request.aadhaar_portrait_artifact_id,
            "selfie_s3_bucket": request.selfie_s3_bucket,
            "selfie_s3_key": request.selfie_s3_key,
            "aadhaar_portrait_s3_bucket": request.aadhaar_portrait_s3_bucket,
            "aadhaar_portrait_s3_key": request.aadhaar_portrait_s3_key,
            "provider": request.provider,
        }
        missing = [name for name, value in required.items() if not str(value or "").strip()]
        if missing:
            raise ConnectError(Code.INVALID_ARGUMENT, f"missing required fields: {', '.join(missing)}")
        if request.provider != "aws_rekognition":
            raise ConnectError(Code.INVALID_ARGUMENT, "unsupported face match provider")
        if request.selfie_s3_bucket != self._cfg.s3.verification_bucket:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid selfie artifact bucket")
        if request.aadhaar_portrait_s3_bucket != self._cfg.s3.verification_bucket:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid Aadhaar portrait artifact bucket")
        if not request.selfie_s3_key.startswith("verification/selfie/") or ".." in request.selfie_s3_key:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid selfie artifact object key")
        if not request.aadhaar_portrait_s3_key.startswith("verification/provider/digio/") or ".." in request.aadhaar_portrait_s3_key:
            raise ConnectError(Code.PERMISSION_DENIED, "invalid Aadhaar portrait object key")
        if request.min_similarity < 0 or request.min_similarity > 100:
            raise ConnectError(Code.INVALID_ARGUMENT, "min_similarity must be between 0 and 100")
        _decode_json_object(request.metadata_json, "metadata_json")


def _decode_json_object(raw: str, field_name: str) -> dict[str, Any]:
    if not raw:
        raise ConnectError(Code.INVALID_ARGUMENT, f"{field_name} is required")
    if len(raw) > 256_000:
        raise ConnectError(Code.INVALID_ARGUMENT, f"{field_name} is too large")
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConnectError(Code.INVALID_ARGUMENT, f"{field_name} must be valid JSON") from exc
    if not isinstance(decoded, dict):
        raise ConnectError(Code.INVALID_ARGUMENT, f"{field_name} must be a JSON object")
    return decoded
