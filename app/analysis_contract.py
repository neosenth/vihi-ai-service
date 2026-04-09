"""Canonical AI analysis result contract."""

from __future__ import annotations

import re
from typing import Any, Final

REQUIRED_ANALYSIS_KEYS: Final[tuple[str, ...]] = (
    "category",
    "title",
    "description",
    "estimated_price",
    "currency",
    "hashtags",
    "gig_type",
    "estimated_duration",
    "urgency",
)

CANONICAL_GIG_TYPES: Final[frozenset[str]] = frozenset(
    {"onsite", "remote", "hybrid"}
)
CANONICAL_URGENCY: Final[frozenset[str]] = frozenset(
    {"urgent", "high_priority", "regular"}
)

_CURRENCY_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{3}$")


def validate_task_analysis_result(payload: object) -> dict[str, Any]:
    """Validate and sanitize the canonical stored AI analysis result."""

    if not isinstance(payload, dict):
        raise ValueError("stored analysis result must be a JSON object")

    keys = set(payload.keys())
    required = set(REQUIRED_ANALYSIS_KEYS)

    missing = sorted(required - keys)
    if missing:
        raise ValueError(
            f"stored analysis result missing keys: {', '.join(missing)}"
        )

    unexpected = sorted(keys - required)
    if unexpected:
        raise ValueError(
            f"stored analysis result has unexpected keys: {', '.join(unexpected)}"
        )

    estimated_price = payload["estimated_price"]
    if isinstance(estimated_price, bool) or not isinstance(estimated_price, int):
        raise ValueError(
            "stored analysis result field 'estimated_price' must be an integer"
        )
    if estimated_price <= 0:
        raise ValueError(
            "stored analysis result field 'estimated_price' must be greater than 0"
        )

    currency = payload["currency"]
    if not isinstance(currency, str) or not _CURRENCY_RE.fullmatch(currency):
        raise ValueError(
            "stored analysis result field 'currency' must be a 3-letter uppercase ISO 4217 code"
        )

    gig_type = payload["gig_type"]
    if not isinstance(gig_type, str) or gig_type not in CANONICAL_GIG_TYPES:
        raise ValueError(
            "stored analysis result field 'gig_type' must be one of: onsite, remote, hybrid"
        )

    urgency = payload["urgency"]
    if not isinstance(urgency, str) or urgency not in CANONICAL_URGENCY:
        raise ValueError(
            "stored analysis result field 'urgency' must be one of: urgent, high_priority, regular"
        )

    hashtags = payload["hashtags"]
    if not isinstance(hashtags, list):
        raise ValueError(
            "stored analysis result field 'hashtags' must be an array of strings"
        )

    sanitized_hashtags: list[str] = []
    for index, hashtag in enumerate(hashtags):
        if not isinstance(hashtag, str) or not hashtag.strip():
            raise ValueError(
                f"stored analysis result field 'hashtags[{index}]' must be a non-empty string"
            )
        sanitized_hashtags.append(hashtag.strip())

    return {
        "category": _validated_text(payload["category"], "category"),
        "title": _validated_text(payload["title"], "title"),
        "description": _validated_text(payload["description"], "description"),
        "estimated_price": estimated_price,
        "currency": currency,
        "hashtags": sanitized_hashtags,
        "gig_type": gig_type,
        "estimated_duration": _validated_text(
            payload["estimated_duration"], "estimated_duration"
        ),
        "urgency": urgency,
    }


def _validated_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"stored analysis result field '{field_name}' must be a non-empty string"
        )
    return value.strip()
