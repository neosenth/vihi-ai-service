"""Pure mapping helpers for AI analysis gig responses."""

from __future__ import annotations

import json

import ai.v1.ai_pb2 as ai_pb2
import gig.v1.gig_pb2 as gig_pb2

from app.analysis_contract import validate_task_analysis_result


def status_to_proto(status: str) -> int:
    mapping = {
        "queued": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_QUEUED,
        "processing": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_PROCESSING,
        "succeeded": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_SUCCEEDED,
        "failed": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_FAILED,
        "cancelled": ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_CANCELLED,
    }
    return mapping.get(status, ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_UNSPECIFIED)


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


def to_proto_gig(row: dict) -> ai_pb2.GigPostVideoAnalysisGig:
    status = status_to_proto(row["status"])
    error_message = row["error_message"]
    parsed_result: dict | None = None

    if row["status"] == "succeeded":
        try:
            parsed_result = validate_task_analysis_result(
                decode_result_json(row.get("result_json"))
            )
        except ValueError as exc:
            status = ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_FAILED
            error_message = sanitize_contract_error(str(exc))

    gig = ai_pb2.GigPostVideoAnalysisGig(
        id=row["id"],
        user_id=row["user_id"],
        status=status,
        s3_bucket=row["s3_bucket"],
        s3_key=row["s3_key"],
        client_request_id=row["client_request_id"],
        deduplicated=row["deduplicated"],
        error_message=error_message,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )
    if parsed_result is not None:
        gig.result.CopyFrom(task_result_to_proto(parsed_result))
    return gig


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


def task_result_to_proto(result: dict) -> ai_pb2.TaskAnalysisResult:
    return ai_pb2.TaskAnalysisResult(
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
