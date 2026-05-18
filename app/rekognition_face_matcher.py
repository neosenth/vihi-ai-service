"""AWS Rekognition face matching for government ID verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FaceMatchInput:
    selfie_bytes: bytes
    aadhaar_portrait_bytes: bytes
    min_similarity: float


class RekognitionFaceMatcher:
    def __init__(self, client: Any, *, min_face_confidence: float, quality_filter: str) -> None:
        self._client = client
        self._min_face_confidence = min_face_confidence
        self._quality_filter = quality_filter

    def compare(self, req: FaceMatchInput) -> dict[str, Any]:
        selfie_faces = self._detect_faces(req.selfie_bytes)
        aadhaar_faces = self._detect_faces(req.aadhaar_portrait_bytes)

        selfie_count = len(selfie_faces)
        aadhaar_count = len(aadhaar_faces)
        selfie_confidence = _top_confidence(selfie_faces)
        aadhaar_confidence = _top_confidence(aadhaar_faces)

        provider_summary = {
            "selfie_detect_faces_count": selfie_count,
            "aadhaar_detect_faces_count": aadhaar_count,
            "compare_faces_match_count": 0,
            "compare_faces_unmatched_count": 0,
            "max_similarity": 0.0,
            "min_similarity": req.min_similarity,
        }

        if selfie_count != 1:
            return _failed(
                "selfie_face_count_invalid",
                "The saved selfie must contain exactly one clear face.",
                selfie_count,
                aadhaar_count,
                selfie_confidence,
                aadhaar_confidence,
                self._quality_filter,
                provider_response_summary=provider_summary,
            )
        if aadhaar_count != 1:
            return _failed(
                "aadhaar_face_count_invalid",
                "The Aadhaar photo must contain exactly one clear face.",
                selfie_count,
                aadhaar_count,
                selfie_confidence,
                aadhaar_confidence,
                self._quality_filter,
                provider_response_summary=provider_summary,
            )
        if selfie_confidence < self._min_face_confidence:
            return _failed(
                "selfie_face_confidence_low",
                "The saved selfie is not clear enough for face matching.",
                selfie_count,
                aadhaar_count,
                selfie_confidence,
                aadhaar_confidence,
                self._quality_filter,
                provider_response_summary=provider_summary,
            )
        if aadhaar_confidence < self._min_face_confidence:
            return _failed(
                "aadhaar_face_confidence_low",
                "The Aadhaar photo is not clear enough for face matching.",
                selfie_count,
                aadhaar_count,
                selfie_confidence,
                aadhaar_confidence,
                self._quality_filter,
                provider_response_summary=provider_summary,
            )

        response = self._client.compare_faces(
            SourceImage={"Bytes": req.selfie_bytes},
            TargetImage={"Bytes": req.aadhaar_portrait_bytes},
            SimilarityThreshold=req.min_similarity,
            QualityFilter=self._quality_filter,
        )
        matches = response.get("FaceMatches") or []
        unmatched = response.get("UnmatchedFaces") or []
        similarity = 0.0
        if matches:
            similarity = max(float(match.get("Similarity") or 0.0) for match in matches)
        provider_summary.update({
            "compare_faces_match_count": len(matches),
            "compare_faces_unmatched_count": len(unmatched),
            "max_similarity": similarity,
        })
        if similarity < req.min_similarity:
            return _failed(
                "face_match_below_threshold",
                "The Aadhaar photo did not match the verified selfie.",
                selfie_count,
                aadhaar_count,
                selfie_confidence,
                aadhaar_confidence,
                self._quality_filter,
                similarity=similarity,
                provider_response_summary=provider_summary,
            )
        return {
            "result": "PASS",
            "similarity": similarity,
            "selfie_face_count": selfie_count,
            "aadhaar_face_count": aadhaar_count,
            "selfie_face_confidence": selfie_confidence,
            "aadhaar_face_confidence": aadhaar_confidence,
            "provider": "aws_rekognition",
            "quality_filter": self._quality_filter,
            "failure_code": "",
            "failure_reasons": [],
            "provider_response_summary": provider_summary,
        }

    def _detect_faces(self, image_bytes: bytes) -> list[dict[str, Any]]:
        response = self._client.detect_faces(
            Image={"Bytes": image_bytes},
            Attributes=["DEFAULT"],
        )
        return list(response.get("FaceDetails") or [])


def _top_confidence(faces: list[dict[str, Any]]) -> float:
    if not faces:
        return 0.0
    return max(float(face.get("Confidence") or 0.0) for face in faces)


def _failed(
    code: str,
    reason: str,
    selfie_count: int,
    aadhaar_count: int,
    selfie_confidence: float,
    aadhaar_confidence: float,
    quality_filter: str,
    *,
    similarity: float = 0.0,
    provider_response_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "result": "FAIL",
        "similarity": similarity,
        "selfie_face_count": selfie_count,
        "aadhaar_face_count": aadhaar_count,
        "selfie_face_confidence": selfie_confidence,
        "aadhaar_face_confidence": aadhaar_confidence,
        "provider": "aws_rekognition",
        "quality_filter": quality_filter,
        "failure_code": code,
        "failure_reasons": [reason],
        "provider_response_summary": provider_response_summary or {},
    }
