"""Strict contracts for Gemini post media analysis results."""

from __future__ import annotations

import re
from typing import Any, Final

JOB_TYPE_NORMAL_POST: Final[str] = "normal_post"
JOB_TYPE_GIG_POST: Final[str] = "gig_post"
JOB_TYPE_SELFIE_LIVENESS: Final[str] = "selfie_liveness"
JOB_TYPE_GOVERNMENT_ID_FACE_MATCH: Final[str] = "government_id_face_match"
SUPPORTED_JOB_TYPES: Final[frozenset[str]] = frozenset({
    JOB_TYPE_NORMAL_POST,
    JOB_TYPE_GIG_POST,
    JOB_TYPE_SELFIE_LIVENESS,
    JOB_TYPE_GOVERNMENT_ID_FACE_MATCH,
})

SUPPORTED_AUDIO_LOCALES: Final[tuple[str, ...]] = (
    "en-IN",
    "hi-IN",
    "ta-IN",
    "te-IN",
    "bn-IN",
    "mr-IN",
    "gu-IN",
    "kn-IN",
    "ml-IN",
)

CANONICAL_GIG_TYPES: Final[frozenset[str]] = frozenset({"onsite", "remote", "hybrid"})
CANONICAL_URGENCY: Final[frozenset[str]] = frozenset({"urgent", "high_priority", "regular"})
CANONICAL_CATEGORIES: Final[frozenset[str]] = frozenset({"makeup", "decor"})

_CURRENCY_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{3}$")
_LOCALE_BY_BASE: Final[dict[str, str]] = {code.split("-", 1)[0]: code for code in SUPPORTED_AUDIO_LOCALES}
_SUPPORTED_LOCALE_SET: Final[frozenset[str]] = frozenset(SUPPORTED_AUDIO_LOCALES)

_AUDIO_LANGUAGE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": [
        "primary_locale",
        "confidence",
        "alternatives",
        "speech_present",
        "is_mixed_language",
    ],
    "properties": {
        # Gemini response_schema rejects empty string enum values. Keep the schema
        # permissive here and enforce supported/empty semantics in validation.
        "primary_locale": {"type": "string"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "alternatives": {
            "type": "array",
            "items": {"type": "string", "enum": list(SUPPORTED_AUDIO_LOCALES)},
        },
        "speech_present": {"type": "boolean"},
        "is_mixed_language": {"type": "boolean"},
    },
}

NORMAL_POST_RESPONSE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": ["audio_language", "normal_post"],
    "properties": {
        "audio_language": _AUDIO_LANGUAGE_SCHEMA,
        "normal_post": {
            "type": "object",
            "required": ["suggested_description", "hashtags", "topics", "category"],
            "properties": {
                "suggested_description": {"type": "string", "minLength": 1},
                "hashtags": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                },
                "topics": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                },
                "category": {"type": "string", "minLength": 1},
            },
        },
    },
}

GIG_POST_RESPONSE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": ["audio_language", "gig_post"],
    "properties": {
        "audio_language": _AUDIO_LANGUAGE_SCHEMA,
        "gig_post": {
            "type": "object",
            "required": [
                "category",
                "title",
                "description",
                "estimated_price",
                "currency",
                "hashtags",
                "gig_type",
                "estimated_duration",
                "urgency",
            ],
            "properties": {
                "category": {"type": "string", "enum": sorted(CANONICAL_CATEGORIES)},
                "title": {"type": "string", "minLength": 1},
                "description": {"type": "string", "minLength": 1},
                "estimated_price": {"type": "integer", "minimum": 1},
                "currency": {"type": "string", "pattern": r"^[A-Z]{3}$"},
                "hashtags": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                },
                "gig_type": {"type": "string", "enum": sorted(CANONICAL_GIG_TYPES)},
                "estimated_duration": {"type": "string", "minLength": 1},
                "urgency": {"type": "string", "enum": sorted(CANONICAL_URGENCY)},
            },
        },
    },
}

SELFIE_LIVENESS_RESPONSE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": [
        "result",
        "score",
        "face_count",
        "liveness_completed",
        "observed_sequence",
        "step_confidences",
        "quality_score",
        "spoof_suspicion_score",
        "spoof_signals",
        "failure_code",
        "failure_reasons",
    ],
    "properties": {
        "result": {"type": "string", "enum": ["PASS", "FAIL"]},
        "score": {"type": "number", "minimum": 0, "maximum": 1},
        "face_count": {"type": "integer", "minimum": 0},
        "liveness_completed": {"type": "boolean"},
        "observed_sequence": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": [
                    "face_quality",
                    "tracking_stability",
                    "passive_liveness",
                    "telemetry_video_match",
                    "blink",
                    "motion_detected",
                    "face_lost",
                    "multiple_faces",
                    "fallback_blink_prompted",
                    "look_straight",
                ],
            },
        },
        "step_confidences": {
            "type": "array",
            "items": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "quality_score": {"type": "number", "minimum": 0, "maximum": 1},
        "spoof_suspicion_score": {"type": "number", "minimum": 0, "maximum": 1},
        "spoof_signals": {
            "type": "array",
            "items": {"type": "string"},
        },
        # Gemini response_schema cannot express empty-or-enum cleanly here. The
        # validator below enforces the value.
        "failure_code": {"type": "string"},
        "failure_reasons": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}

GOVERNMENT_ID_FACE_MATCH_RESPONSE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": [
        "result",
        "similarity",
        "selfie_face_count",
        "aadhaar_face_count",
        "selfie_face_confidence",
        "aadhaar_face_confidence",
        "provider",
        "quality_filter",
        "failure_code",
        "failure_reasons",
        "provider_response_summary",
    ],
    "properties": {
        "result": {"type": "string", "enum": ["PASS", "FAIL"]},
        "similarity": {"type": "number", "minimum": 0, "maximum": 100},
        "selfie_face_count": {"type": "integer", "minimum": 0},
        "aadhaar_face_count": {"type": "integer", "minimum": 0},
        "selfie_face_confidence": {"type": "number", "minimum": 0, "maximum": 100},
        "aadhaar_face_confidence": {"type": "number", "minimum": 0, "maximum": 100},
        "provider": {"type": "string", "minLength": 1},
        "quality_filter": {"type": "string", "minLength": 1},
        "failure_code": {"type": "string"},
        "failure_reasons": {
            "type": "array",
            "items": {"type": "string"},
        },
        "provider_response_summary": {"type": "object"},
    },
}

ANALYSIS_RESPONSE_SCHEMAS: Final[dict[str, dict[str, Any]]] = {
    JOB_TYPE_NORMAL_POST: NORMAL_POST_RESPONSE_SCHEMA,
    JOB_TYPE_GIG_POST: GIG_POST_RESPONSE_SCHEMA,
    JOB_TYPE_SELFIE_LIVENESS: SELFIE_LIVENESS_RESPONSE_SCHEMA,
    JOB_TYPE_GOVERNMENT_ID_FACE_MATCH: GOVERNMENT_ID_FACE_MATCH_RESPONSE_SCHEMA,
}


def normalize_job_type(value: str) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_")
    if normalized not in SUPPORTED_JOB_TYPES:
        raise ValueError("job_type must be normal_post, gig_post, selfie_liveness, or government_id_face_match")
    return normalized


def validate_analysis_result(payload: object, job_type: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("analysis result must be a JSON object")

    normalized_job_type = normalize_job_type(job_type)
    if normalized_job_type == JOB_TYPE_SELFIE_LIVENESS:
        return _validate_selfie_liveness_result(payload)
    if normalized_job_type == JOB_TYPE_GOVERNMENT_ID_FACE_MATCH:
        return _validate_government_id_face_match_result(payload)

    expected_payload_keys = {"audio_language", normalized_job_type}
    _require_exact_keys(payload, expected_payload_keys, "analysis result")

    audio_language = _validate_audio_language(payload["audio_language"])
    if normalized_job_type == JOB_TYPE_NORMAL_POST:
        return {
            "audio_language": audio_language,
            "normal_post": _validate_normal_post_result(payload["normal_post"]),
        }
    return {
        "audio_language": audio_language,
        "gig_post": _validate_gig_post_result(payload["gig_post"]),
    }


def normalize_audio_locale(value: object, *, allow_empty: bool = False) -> str:
    raw = str(value or "").strip()
    if raw == "" and allow_empty:
        return ""
    normalized = raw.replace("_", "-")
    parts = normalized.split("-")
    if len(parts) >= 2:
        normalized = f"{parts[0].lower()}-{parts[1].upper()}"
    else:
        normalized = _LOCALE_BY_BASE.get(normalized.lower(), normalized)
    if normalized in _SUPPORTED_LOCALE_SET:
        return normalized
    raise ValueError(f"unsupported audio locale: {raw}")


def _validate_audio_language(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("audio_language must be a JSON object")
    _require_exact_keys(
        payload,
        {"primary_locale", "confidence", "alternatives", "speech_present", "is_mixed_language"},
        "audio_language",
    )
    speech_present = _validated_bool(payload["speech_present"], "audio_language.speech_present")
    confidence = _validated_confidence(payload["confidence"], "audio_language.confidence")
    primary_locale = normalize_audio_locale(payload["primary_locale"], allow_empty=not speech_present)
    if speech_present and not primary_locale:
        raise ValueError("audio_language.primary_locale is required when speech is present")
    alternatives = _validated_string_array(payload["alternatives"], "audio_language.alternatives")
    normalized_alternatives: list[str] = []
    for locale in alternatives:
        normalized = normalize_audio_locale(locale)
        if normalized != primary_locale and normalized not in normalized_alternatives:
            normalized_alternatives.append(normalized)
    return {
        "primary_locale": primary_locale,
        "confidence": confidence,
        "alternatives": normalized_alternatives,
        "speech_present": speech_present,
        "is_mixed_language": _validated_bool(payload["is_mixed_language"], "audio_language.is_mixed_language"),
    }


def _validate_normal_post_result(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("normal_post must be a JSON object")
    _require_exact_keys(payload, {"suggested_description", "hashtags", "topics", "category"}, "normal_post")
    return {
        "suggested_description": _validated_text(payload["suggested_description"], "normal_post.suggested_description"),
        "hashtags": _validated_string_array(payload["hashtags"], "normal_post.hashtags"),
        "topics": _validated_string_array(payload["topics"], "normal_post.topics"),
        "category": _validated_text(payload["category"], "normal_post.category"),
    }


def _validate_gig_post_result(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("gig_post must be a JSON object")
    _require_exact_keys(
        payload,
        {
            "category",
            "title",
            "description",
            "estimated_price",
            "currency",
            "hashtags",
            "gig_type",
            "estimated_duration",
            "urgency",
        },
        "gig_post",
    )

    estimated_price = payload["estimated_price"]
    if isinstance(estimated_price, bool) or not isinstance(estimated_price, int):
        raise ValueError("gig_post.estimated_price must be an integer")
    if estimated_price <= 0:
        raise ValueError("gig_post.estimated_price must be greater than 0")

    currency = payload["currency"]
    if not isinstance(currency, str) or not _CURRENCY_RE.fullmatch(currency):
        raise ValueError("gig_post.currency must be a 3-letter uppercase ISO 4217 code")

    gig_type = payload["gig_type"]
    if not isinstance(gig_type, str) or gig_type not in CANONICAL_GIG_TYPES:
        raise ValueError("gig_post.gig_type must be one of: onsite, remote, hybrid")

    urgency = payload["urgency"]
    if not isinstance(urgency, str) or urgency not in CANONICAL_URGENCY:
        raise ValueError("gig_post.urgency must be one of: urgent, high_priority, regular")

    category_raw = payload["category"]
    if not isinstance(category_raw, str):
        raise ValueError("gig_post.category must be a string")
    category = category_raw.strip().lower()
    if category not in CANONICAL_CATEGORIES:
        raise ValueError("gig_post.category must be one of: makeup, decor")

    return {
        "category": category,
        "title": _validated_text(payload["title"], "gig_post.title"),
        "description": _validated_text(payload["description"], "gig_post.description"),
        "estimated_price": estimated_price,
        "currency": currency,
        "hashtags": _validated_string_array(payload["hashtags"], "gig_post.hashtags"),
        "gig_type": gig_type,
        "estimated_duration": _validated_text(payload["estimated_duration"], "gig_post.estimated_duration"),
        "urgency": urgency,
    }


def _validate_selfie_liveness_result(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("selfie_liveness result must be a JSON object")
    _require_exact_keys(
        payload,
        {
            "result",
            "score",
            "face_count",
            "liveness_completed",
            "observed_sequence",
            "step_confidences",
            "quality_score",
            "spoof_suspicion_score",
            "spoof_signals",
            "failure_code",
            "failure_reasons",
        },
        "selfie_liveness",
    )

    result = str(payload["result"] or "").strip().upper()
    if result not in {"PASS", "FAIL"}:
        raise ValueError("selfie_liveness.result must be PASS or FAIL")

    face_count = payload["face_count"]
    if isinstance(face_count, bool) or not isinstance(face_count, int) or face_count < 0:
        raise ValueError("selfie_liveness.face_count must be a non-negative integer")

    observed_sequence = _validated_string_array_preserve_order(
        payload["observed_sequence"],
        "selfie_liveness.observed_sequence",
    )
    allowed_actions = {
        "face_quality",
        "tracking_stability",
        "passive_liveness",
        "telemetry_video_match",
        "blink",
        "motion_detected",
        "face_lost",
        "multiple_faces",
        "fallback_blink_prompted",
        "look_straight",
    }
    for action in observed_sequence:
        if action not in allowed_actions:
            raise ValueError("selfie_liveness.observed_sequence contains an unsupported action")

    step_confidences = _validated_confidence_array(
        payload["step_confidences"],
        "selfie_liveness.step_confidences",
    )
    spoof_signals = _validated_string_array(payload["spoof_signals"], "selfie_liveness.spoof_signals")
    failure_reasons = _validated_string_array(payload["failure_reasons"], "selfie_liveness.failure_reasons")
    failure_code = str(payload["failure_code"] or "").strip().lower()
    if result == "FAIL" and not failure_code:
        raise ValueError("selfie_liveness.failure_code is required when result is FAIL")
    if result == "PASS" and failure_code:
        raise ValueError("selfie_liveness.failure_code must be empty when result is PASS")

    return {
        "result": result,
        "score": _validated_confidence(payload["score"], "selfie_liveness.score"),
        "face_count": face_count,
        "liveness_completed": _validated_bool(payload["liveness_completed"], "selfie_liveness.liveness_completed"),
        "observed_sequence": observed_sequence,
        "step_confidences": step_confidences,
        "quality_score": _validated_confidence(payload["quality_score"], "selfie_liveness.quality_score"),
        "spoof_suspicion_score": _validated_confidence(
            payload["spoof_suspicion_score"],
            "selfie_liveness.spoof_suspicion_score",
        ),
        "spoof_signals": spoof_signals,
        "failure_code": failure_code,
        "failure_reasons": failure_reasons,
    }


def _validate_government_id_face_match_result(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("government_id_face_match result must be a JSON object")
    _require_exact_keys(
        payload,
        {
            "result",
            "similarity",
            "selfie_face_count",
            "aadhaar_face_count",
            "selfie_face_confidence",
            "aadhaar_face_confidence",
            "provider",
            "quality_filter",
            "failure_code",
            "failure_reasons",
            "provider_response_summary",
        },
        "government_id_face_match",
    )

    result = str(payload["result"] or "").strip().upper()
    if result not in {"PASS", "FAIL"}:
        raise ValueError("government_id_face_match.result must be PASS or FAIL")
    failure_code = str(payload["failure_code"] or "").strip().lower()
    if result == "FAIL" and not failure_code:
        raise ValueError("government_id_face_match.failure_code is required when result is FAIL")
    if result == "PASS" and failure_code:
        raise ValueError("government_id_face_match.failure_code must be empty when result is PASS")

    return {
        "result": result,
        "similarity": _validated_percentage(payload["similarity"], "government_id_face_match.similarity"),
        "selfie_face_count": _validated_non_negative_int(
            payload["selfie_face_count"],
            "government_id_face_match.selfie_face_count",
        ),
        "aadhaar_face_count": _validated_non_negative_int(
            payload["aadhaar_face_count"],
            "government_id_face_match.aadhaar_face_count",
        ),
        "selfie_face_confidence": _validated_percentage(
            payload["selfie_face_confidence"],
            "government_id_face_match.selfie_face_confidence",
        ),
        "aadhaar_face_confidence": _validated_percentage(
            payload["aadhaar_face_confidence"],
            "government_id_face_match.aadhaar_face_confidence",
        ),
        "provider": _validated_text(payload["provider"], "government_id_face_match.provider"),
        "quality_filter": _validated_text(payload["quality_filter"], "government_id_face_match.quality_filter"),
        "failure_code": failure_code,
        "failure_reasons": _validated_string_array(
            payload["failure_reasons"],
            "government_id_face_match.failure_reasons",
        ),
        "provider_response_summary": _validated_json_object(
            payload["provider_response_summary"],
            "government_id_face_match.provider_response_summary",
        ),
    }


def _require_exact_keys(payload: dict[str, Any], expected: set[str], scope: str) -> None:
    keys = set(payload.keys())
    missing = sorted(expected - keys)
    if missing:
        raise ValueError(f"{scope} missing keys: {', '.join(missing)}")
    unexpected = sorted(keys - expected)
    if unexpected:
        raise ValueError(f"{scope} has unexpected keys: {', '.join(unexpected)}")


def _validated_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


def _validated_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _validated_percentage(value: object, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a number")
    out = float(value)
    if out < 0 or out > 100:
        raise ValueError(f"{field_name} must be between 0 and 100")
    return out


def _validated_json_object(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be a JSON object")
    return dict(value)


def _validated_string_array(value: object, field_name: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be an array of strings")
    out: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name}[{index}] must be a non-empty string")
        cleaned = item.strip().lstrip("#")
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def _validated_string_array_preserve_order(value: object, field_name: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be an array of strings")
    out: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name}[{index}] must be a non-empty string")
        out.append(item.strip())
    return out


def _validated_confidence_array(value: object, field_name: str) -> list[float]:
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be an array of numbers")
    return [_validated_confidence(item, f"{field_name}[{index}]") for index, item in enumerate(value)]


def _validated_bool(value: object, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean")
    return value


def _validated_confidence(value: object, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a number")
    confidence = float(value)
    if confidence < 0 or confidence > 1:
        raise ValueError(f"{field_name} must be between 0 and 1")
    return confidence
