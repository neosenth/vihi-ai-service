"""Pure mapping helpers for AI analysis responses."""

from __future__ import annotations

import json

import ai.v1.ai_pb2 as ai_pb2
import gig.v1.gig_pb2 as gig_pb2

from app.analysis_contract import (
    JOB_TYPE_GIG_POST,
    JOB_TYPE_GOVERNMENT_ID_FACE_MATCH,
    JOB_TYPE_NORMAL_POST,
    JOB_TYPE_SELFIE_LIVENESS,
    validate_analysis_result,
)


def status_to_proto(status: str) -> int:
    mapping = {
        "queued": ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_QUEUED,
        "processing": ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_PROCESSING,
        "succeeded": ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_SUCCEEDED,
        "failed": ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_FAILED,
        "cancelled": ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_CANCELLED,
    }
    return mapping.get(status, ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_UNSPECIFIED)


def archive_status_to_proto(status: str) -> int:
    mapping = {
        "pending": ai_pb2.POST_MEDIA_ANALYSIS_ARCHIVE_STATUS_PENDING,
        "stored": ai_pb2.POST_MEDIA_ANALYSIS_ARCHIVE_STATUS_STORED,
        "failed": ai_pb2.POST_MEDIA_ANALYSIS_ARCHIVE_STATUS_FAILED,
    }
    return mapping.get(status, ai_pb2.POST_MEDIA_ANALYSIS_ARCHIVE_STATUS_UNSPECIFIED)


def job_type_to_proto(job_type: str) -> int:
    mapping = {
        JOB_TYPE_NORMAL_POST: ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_NORMAL_POST,
        JOB_TYPE_GIG_POST: ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
    }
    return mapping.get(job_type, ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_UNSPECIFIED)


def gig_type_to_proto(value: str) -> int:
    mapping = {
        "onsite": gig_pb2.GIG_TYPE_ONSITE,
        "remote": gig_pb2.GIG_TYPE_REMOTE,
        "hybrid": gig_pb2.GIG_TYPE_HYBRID,
    }
    return mapping.get(value, gig_pb2.GIG_TYPE_UNSPECIFIED)


def urgency_to_proto(value: str) -> int:
    mapping = {
        "urgent": gig_pb2.GIG_URGENCY_URGENT,
        "high_priority": gig_pb2.GIG_URGENCY_HIGH_PRIORITY,
        "regular": gig_pb2.GIG_URGENCY_REGULAR,
    }
    return mapping.get(value, gig_pb2.GIG_URGENCY_UNSPECIFIED)


def to_proto_job(row: dict) -> ai_pb2.PostMediaAnalysisJob:
    status = status_to_proto(row["status"])
    error_message = row["error_message"]
    parsed_result: dict | None = None

    if row["status"] == "succeeded":
        try:
            parsed_result = validate_analysis_result(decode_result_json(row.get("result_json")), row["job_type"])
        except ValueError as exc:
            status = ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_FAILED
            error_message = sanitize_contract_error(str(exc))

    job = ai_pb2.PostMediaAnalysisJob(
        id=row["id"],
        user_id=row["user_id"],
        job_type=job_type_to_proto(row["job_type"]),
        status=status,
        s3_bucket=row.get("s3_bucket", ""),
        s3_key=row.get("s3_key", ""),
        upload_session_id=row.get("upload_session_id", ""),
        client_request_id=row.get("client_request_id", ""),
        deduplicated=row.get("deduplicated", False),
        error_message=error_message,
        archive_status=archive_status_to_proto(row.get("archive_status", "")),
        archive_error_message=row.get("archive_error_message", ""),
        media_sha256=row.get("media_sha256", ""),
        media_size_bytes=int(row.get("media_size_bytes") or 0),
        content_type=row.get("content_type", ""),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )
    if parsed_result is not None:
        job.result.CopyFrom(analysis_result_to_proto(parsed_result))
    return job


def selfie_liveness_status_to_proto(status: str) -> int:
    mapping = {
        "queued": ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_QUEUED,
        "processing": ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_PROCESSING,
        "succeeded": ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_SUCCEEDED,
        "failed": ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_FAILED,
        "cancelled": ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_CANCELLED,
    }
    return mapping.get(status, ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_UNSPECIFIED)


def to_proto_selfie_liveness_job(row: dict) -> ai_pb2.SelfieLivenessAnalysisJob:
    status = selfie_liveness_status_to_proto(row["status"])
    error_message = row["error_message"]
    parsed_result: dict | None = None

    if row["status"] == "succeeded":
        try:
            parsed_result = validate_analysis_result(decode_result_json(row.get("result_json")), JOB_TYPE_SELFIE_LIVENESS)
        except ValueError as exc:
            status = ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_FAILED
            error_message = sanitize_contract_error(str(exc))

    job = ai_pb2.SelfieLivenessAnalysisJob(
        id=row["id"],
        attempt_id=row.get("attempt_id", ""),
        user_id=row["user_id"],
        status=status,
        s3_bucket=row["s3_bucket"],
        s3_key=row["s3_key"],
        video_sha256=row.get("video_sha256", ""),
        client_request_id=row["client_request_id"],
        error_message=error_message,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )
    if parsed_result is not None:
        job.result.CopyFrom(selfie_liveness_result_to_proto(parsed_result))
    return job


def government_id_face_match_status_to_proto(status: str) -> int:
    mapping = {
        "queued": ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_QUEUED,
        "processing": ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_PROCESSING,
        "succeeded": ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_SUCCEEDED,
        "failed": ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_FAILED,
        "cancelled": ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_CANCELLED,
    }
    return mapping.get(status, ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_UNSPECIFIED)


def to_proto_government_id_face_match_job(row: dict) -> ai_pb2.GovernmentIdFaceMatchJob:
    status = government_id_face_match_status_to_proto(row["status"])
    error_message = row["error_message"]
    parsed_result: dict | None = None

    if row["status"] == "succeeded":
        try:
            parsed_result = validate_analysis_result(
                decode_result_json(row.get("result_json")),
                JOB_TYPE_GOVERNMENT_ID_FACE_MATCH,
            )
        except ValueError as exc:
            status = ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_FAILED
            error_message = sanitize_contract_error(str(exc))

    job = ai_pb2.GovernmentIdFaceMatchJob(
        id=row["id"],
        attempt_id=row.get("attempt_id", ""),
        user_id=row["user_id"],
        status=status,
        selfie_artifact_id=row.get("face_match_selfie_artifact_id", ""),
        aadhaar_portrait_artifact_id=row.get("face_match_aadhaar_portrait_artifact_id", ""),
        selfie_s3_bucket=row.get("face_match_selfie_s3_bucket", ""),
        selfie_s3_key=row.get("face_match_selfie_s3_key", ""),
        aadhaar_portrait_s3_bucket=row.get("face_match_aadhaar_portrait_s3_bucket", ""),
        aadhaar_portrait_s3_key=row.get("face_match_aadhaar_portrait_s3_key", ""),
        provider=row.get("face_match_provider", ""),
        min_similarity=float(row.get("face_match_min_similarity") or 0.0),
        client_request_id=row["client_request_id"],
        error_message=error_message,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )
    if parsed_result is not None:
        job.result.CopyFrom(government_id_face_match_result_to_proto(parsed_result))
    return job


def decode_result_json(result: object) -> dict:
    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        try:
            decoded = json.loads(result)
        except json.JSONDecodeError as exc:
            raise ValueError("stored analysis result contains invalid JSON") from exc
        if isinstance(decoded, dict):
            return decoded
    raise ValueError("stored analysis result must be a JSON object")


def analysis_result_to_proto(result: dict) -> ai_pb2.PostMediaAnalysisResult:
    proto = ai_pb2.PostMediaAnalysisResult()
    proto.audio_language.CopyFrom(audio_language_to_proto(result["audio_language"]))
    if JOB_TYPE_NORMAL_POST in result:
        proto.normal_post.CopyFrom(normal_post_to_proto(result[JOB_TYPE_NORMAL_POST]))
    if JOB_TYPE_GIG_POST in result:
        proto.gig_post.CopyFrom(gig_post_to_proto(result[JOB_TYPE_GIG_POST]))
    return proto


def selfie_liveness_result_to_proto(result: dict) -> ai_pb2.SelfieLivenessAnalysisResult:
    decision = ai_pb2.SELFIE_LIVENESS_ANALYSIS_DECISION_PASS
    if result["result"] != "PASS":
        decision = ai_pb2.SELFIE_LIVENESS_ANALYSIS_DECISION_FAIL
    return ai_pb2.SelfieLivenessAnalysisResult(
        decision=decision,
        score=float(result["score"]),
        face_count=int(result["face_count"]),
        liveness_completed=bool(result["liveness_completed"]),
        observed_sequence=result["observed_sequence"],
        step_confidences=[float(value) for value in result["step_confidences"]],
        quality_score=float(result["quality_score"]),
        spoof_suspicion_score=float(result["spoof_suspicion_score"]),
        spoof_signals=result["spoof_signals"],
        failure_code=result["failure_code"],
        failure_reasons=result["failure_reasons"],
    )


def government_id_face_match_result_to_proto(result: dict) -> ai_pb2.GovernmentIdFaceMatchResult:
    decision = ai_pb2.GOVERNMENT_ID_FACE_MATCH_DECISION_PASS
    if result["result"] != "PASS":
        decision = ai_pb2.GOVERNMENT_ID_FACE_MATCH_DECISION_FAIL
    return ai_pb2.GovernmentIdFaceMatchResult(
        decision=decision,
        similarity=float(result["similarity"]),
        selfie_face_count=int(result["selfie_face_count"]),
        aadhaar_face_count=int(result["aadhaar_face_count"]),
        selfie_face_confidence=float(result["selfie_face_confidence"]),
        aadhaar_face_confidence=float(result["aadhaar_face_confidence"]),
        provider=result["provider"],
        quality_filter=result["quality_filter"],
        failure_code=result["failure_code"],
        failure_reasons=result["failure_reasons"],
    )


def audio_language_to_proto(result: dict) -> ai_pb2.AudioLanguageAnalysis:
    return ai_pb2.AudioLanguageAnalysis(
        primary_locale=result["primary_locale"],
        confidence=float(result["confidence"]),
        alternatives=result["alternatives"],
        speech_present=result["speech_present"],
        is_mixed_language=result["is_mixed_language"],
    )


def normal_post_to_proto(result: dict) -> ai_pb2.NormalPostAnalysisResult:
    return ai_pb2.NormalPostAnalysisResult(
        suggested_description=result["suggested_description"],
        hashtags=result["hashtags"],
        topics=result["topics"],
        category=result["category"],
    )


def gig_post_to_proto(result: dict) -> ai_pb2.GigPostAnalysisResult:
    return ai_pb2.GigPostAnalysisResult(
        category=result["category"],
        title=result["title"],
        description=result["description"],
        estimated_price=result["estimated_price"],
        currency=result["currency"],
        hashtags=result["hashtags"],
        gig_type=gig_type_to_proto(result["gig_type"]),
        estimated_duration=result["estimated_duration"],
        urgency=urgency_to_proto(result["urgency"]),
    )


def sanitize_contract_error(message: str, max_len: int = 500) -> str:
    sanitized = message.strip()
    return sanitized[:max_len] if len(sanitized) > max_len else sanitized
