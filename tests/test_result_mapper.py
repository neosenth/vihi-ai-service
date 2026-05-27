from __future__ import annotations

import unittest

import ai.v1.ai_pb2 as ai_pb2
import gig.v1.gig_pb2 as gig_pb2

from app.analysis_contract import normalize_audio_locale
from app.result_mapper import (
    gig_type_to_proto,
    to_proto_government_id_face_match_job,
    to_proto_job,
    to_proto_selfie_liveness_job,
    urgency_to_proto,
)


def _row(*, status: str = "succeeded", job_type: str = "gig_post", result_json: dict | None = None) -> dict:
    return {
        "id": "job-1",
        "user_id": "user-1",
        "job_type": job_type,
        "status": status,
        "s3_bucket": "bucket",
        "s3_key": f"ai/post-media/{job_type.replace('_', '-')}/user-1/abc/source/video.mp4",
        "upload_session_id": "upload-session-1",
        "client_request_id": "client-1",
        "deduplicated": False,
        "error_message": "",
        "archive_status": "stored",
        "archive_error_message": "",
        "media_sha256": "a" * 64,
        "media_size_bytes": 123,
        "content_type": "video/mp4",
        "created_at": 1,
        "updated_at": 2,
        "started_at": 3,
        "completed_at": 4,
        "result_json": result_json,
    }


class ResultMapperTest(unittest.TestCase):
    def test_to_proto_job_maps_gig_result_with_audio_language(self) -> None:
        row = _row(
            result_json={
                "audio_language": {
                    "primary_locale": "hi-IN",
                    "confidence": 0.82,
                    "alternatives": ["en-IN"],
                    "speech_present": True,
                    "is_mixed_language": True,
                },
                "gig_post": {
                    "category": "repair",
                    "title": "MacBook Performance Repair",
                    "description": "Diagnose and improve a slow MacBook.",
                    "estimated_price": 1200,
                    "currency": "INR",
                    "hashtags": ["macbook", "repair"],
                    "gig_type": "onsite",
                    "estimated_duration": "3 hours",
                    "urgency": "high_priority",
                },
            }
        )

        job = to_proto_job(row)

        self.assertEqual(job.status, ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_SUCCEEDED)
        self.assertEqual(job.result.audio_language.primary_locale, "hi-IN")
        self.assertAlmostEqual(job.result.audio_language.confidence, 0.82, places=5)
        self.assertEqual(job.result.gig_post.estimated_price, 1200)
        self.assertEqual(job.result.gig_post.currency, "INR")
        self.assertEqual(list(job.result.gig_post.hashtags), ["macbook", "repair"])
        self.assertEqual(job.result.gig_post.gig_type, gig_pb2.GIG_TYPE_ONSITE)
        self.assertEqual(job.result.gig_post.urgency, gig_pb2.GIG_URGENCY_HIGH_PRIORITY)
        self.assertEqual(job.archive_status, ai_pb2.POST_MEDIA_ANALYSIS_ARCHIVE_STATUS_STORED)
        self.assertEqual(job.media_sha256, "a" * 64)
        self.assertEqual(job.media_size_bytes, 123)
        self.assertEqual(job.content_type, "video/mp4")

    def test_to_proto_job_maps_normal_post_result(self) -> None:
        row = _row(
            job_type="normal_post",
            result_json={
                "audio_language": {
                    "primary_locale": "ta-IN",
                    "confidence": 0.74,
                    "alternatives": [],
                    "speech_present": True,
                    "is_mixed_language": False,
                },
                "normal_post": {
                    "suggested_description": "A peaceful evening walk by the lake.",
                    "hashtags": ["evening", "lake"],
                    "topics": ["lifestyle", "travel"],
                    "category": "lifestyle",
                },
            },
        )

        job = to_proto_job(row)

        self.assertEqual(job.job_type, ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_NORMAL_POST)
        self.assertEqual(job.result.audio_language.primary_locale, "ta-IN")
        self.assertEqual(job.result.normal_post.suggested_description, "A peaceful evening walk by the lake.")
        self.assertEqual(list(job.result.normal_post.hashtags), ["evening", "lake"])

    def test_to_proto_job_surfaces_malformed_success_as_failed(self) -> None:
        row = _row(
            result_json={
                "audio_language": {
                    "primary_locale": "hi-IN",
                    "confidence": 0.82,
                    "alternatives": [],
                    "speech_present": True,
                    "is_mixed_language": False,
                },
                "gig_post": {
                    "category": "repair",
                    "title": "MacBook Performance Repair",
                    "description": "Diagnose and improve a slow MacBook.",
                    "estimated_price": 1200,
                    "currency": "INR",
                    "hashtags": ["macbook", "repair"],
                    "gig_type": "onsite",
                    "estimated_duration": "3 hours",
                    "urgency": "normal",
                },
            }
        )

        job = to_proto_job(row)

        self.assertEqual(job.status, ai_pb2.POST_MEDIA_ANALYSIS_JOB_STATUS_FAILED)
        self.assertTrue(job.error_message)
        self.assertFalse(job.HasField("result"))

    def test_locale_normalization_and_enum_mappers_are_strict(self) -> None:
        self.assertEqual(normalize_audio_locale("hi"), "hi-IN")
        self.assertEqual(normalize_audio_locale("hi_in"), "hi-IN")
        with self.assertRaises(ValueError):
            normalize_audio_locale("fr-FR")

        self.assertEqual(gig_type_to_proto("onsite"), gig_pb2.GIG_TYPE_ONSITE)
        self.assertEqual(gig_type_to_proto("ONSITE"), gig_pb2.GIG_TYPE_UNSPECIFIED)
        self.assertEqual(urgency_to_proto("urgent"), gig_pb2.GIG_URGENCY_URGENT)
        self.assertEqual(urgency_to_proto("URGENT"), gig_pb2.GIG_URGENCY_UNSPECIFIED)

    def test_to_proto_selfie_liveness_job_maps_pass_result(self) -> None:
        row = _row(
            job_type="selfie_liveness",
            result_json={
                "result": "PASS",
                "score": 0.91,
                "face_count": 1,
                "liveness_completed": True,
                "observed_sequence": [
                    "face_quality",
                    "tracking_stability",
                    "passive_liveness",
                    "telemetry_video_match",
                ],
                "step_confidences": [0.95, 0.88, 0.9, 0.94],
                "quality_score": 0.87,
                "spoof_suspicion_score": 0.08,
                "spoof_signals": [],
                "failure_code": "",
                "failure_reasons": [],
            },
        )
        row["attempt_id"] = "attempt-1"
        row["video_sha256"] = "a" * 64

        job = to_proto_selfie_liveness_job(row)

        self.assertEqual(job.status, ai_pb2.SELFIE_LIVENESS_ANALYSIS_JOB_STATUS_SUCCEEDED)
        self.assertEqual(job.result.decision, ai_pb2.SELFIE_LIVENESS_ANALYSIS_DECISION_PASS)
        self.assertAlmostEqual(job.result.score, 0.91, places=5)
        self.assertTrue(job.result.liveness_completed)
        self.assertEqual(
            list(job.result.observed_sequence),
            [
                "face_quality",
                "tracking_stability",
                "passive_liveness",
                "telemetry_video_match",
            ],
        )

    def test_to_proto_government_id_face_match_job_maps_pass_result(self) -> None:
        row = _row(
            job_type="government_id_face_match",
            result_json={
                "result": "PASS",
                "similarity": 94.7,
                "selfie_face_count": 1,
                "aadhaar_face_count": 1,
                "selfie_face_confidence": 99.0,
                "aadhaar_face_confidence": 98.6,
                "provider": "aws_rekognition",
                "quality_filter": "AUTO",
                "failure_code": "",
                "failure_reasons": [],
                "provider_response_summary": {
                    "compare_faces_match_count": 1,
                    "max_similarity": 94.7,
                },
            },
        )
        row.update({
            "attempt_id": "attempt-1",
            "face_match_selfie_artifact_id": "selfie-artifact-1",
            "face_match_aadhaar_portrait_artifact_id": "aadhaar-portrait-1",
            "face_match_selfie_s3_bucket": "verification-bucket",
            "face_match_selfie_s3_key": "verification/selfie/user/attempt/selfie.jpg",
            "face_match_aadhaar_portrait_s3_bucket": "verification-bucket",
            "face_match_aadhaar_portrait_s3_key": "verification/provider/digio/user/attempt/aadhaar.jpg",
            "face_match_provider": "aws_rekognition",
            "face_match_min_similarity": 90.0,
        })

        job = to_proto_government_id_face_match_job(row)

        self.assertEqual(job.status, ai_pb2.GOVERNMENT_ID_FACE_MATCH_JOB_STATUS_SUCCEEDED)
        self.assertEqual(job.result.decision, ai_pb2.GOVERNMENT_ID_FACE_MATCH_DECISION_PASS)
        self.assertAlmostEqual(job.result.similarity, 94.7, places=5)
        self.assertEqual(job.result.selfie_face_count, 1)
        self.assertEqual(job.provider, "aws_rekognition")


if __name__ == "__main__":
    unittest.main()
