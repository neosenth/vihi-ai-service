from __future__ import annotations

import unittest

from app.analysis_contract import (
    CANONICAL_CATEGORIES,
    GIG_POST_RESPONSE_SCHEMA,
    JOB_TYPE_GIG_POST,
    JOB_TYPE_GOVERNMENT_ID_FACE_MATCH,
    JOB_TYPE_SELFIE_LIVENESS,
    NORMAL_POST_RESPONSE_SCHEMA,
    SELFIE_LIVENESS_RESPONSE_SCHEMA,
    SUPPORTED_AUDIO_LOCALES,
    validate_analysis_result,
)


def _valid_gig_payload(**gig_overrides: object) -> dict:
    gig_post = {
        "category": "makeup",
        "title": "Bridal makeup artist for wedding",
        "description": "Need a makeup artist for a bridal celebration.",
        "estimated_price": 500,
        "currency": "INR",
        "hashtags": ["bridalmakeup"],
        "gig_type": "onsite",
        "estimated_duration": "1 hour",
        "urgency": "regular",
    }
    gig_post.update(gig_overrides)
    return {
        "audio_language": {
            "primary_locale": "en-IN",
            "confidence": 0.9,
            "alternatives": [],
            "speech_present": True,
            "is_mixed_language": False,
        },
        "gig_post": gig_post,
    }


class AnalysisContractTest(unittest.TestCase):
    def test_response_schema_does_not_send_empty_locale_enum_to_gemini(self) -> None:
        for schema in (NORMAL_POST_RESPONSE_SCHEMA, GIG_POST_RESPONSE_SCHEMA):
            primary_locale = schema["properties"]["audio_language"]["properties"]["primary_locale"]
            self.assertNotIn("enum", primary_locale)

            alternatives = schema["properties"]["audio_language"]["properties"]["alternatives"]["items"]
            self.assertEqual(alternatives["enum"], list(SUPPORTED_AUDIO_LOCALES))
            self.assertNotIn("", alternatives["enum"])

    def test_no_speech_may_have_empty_primary_locale(self) -> None:
        result = validate_analysis_result(
            {
                "audio_language": {
                    "primary_locale": "",
                    "confidence": 0,
                    "alternatives": [],
                    "speech_present": False,
                    "is_mixed_language": False,
                },
                "normal_post": {
                    "suggested_description": "A quiet sunset by the lake.",
                    "hashtags": ["sunset"],
                    "topics": ["nature"],
                    "category": "lifestyle",
                },
            },
            "normal_post",
        )

        self.assertEqual(result["audio_language"]["primary_locale"], "")

    def test_speech_requires_supported_primary_locale(self) -> None:
        with self.assertRaises(ValueError):
            validate_analysis_result(
                {
                    "audio_language": {
                        "primary_locale": "",
                        "confidence": 0.5,
                        "alternatives": [],
                        "speech_present": True,
                        "is_mixed_language": False,
                    },
                    "gig_post": {
                        "category": "makeup",
                        "title": "Bridal makeup artist for wedding",
                        "description": "Need a makeup artist for a bridal celebration.",
                        "estimated_price": 500,
                        "currency": "INR",
                        "hashtags": ["bridalmakeup"],
                        "gig_type": "onsite",
                        "estimated_duration": "1 hour",
                        "urgency": "regular",
                    },
                },
                "gig_post",
            )

    def test_selfie_liveness_schema_and_validation_are_pass_fail_only(self) -> None:
        self.assertEqual(SELFIE_LIVENESS_RESPONSE_SCHEMA["properties"]["result"]["enum"], ["PASS", "FAIL"])

        result = validate_analysis_result(
            {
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
            JOB_TYPE_SELFIE_LIVENESS,
        )

        self.assertEqual(result["result"], "PASS")
        self.assertEqual(result["face_count"], 1)

    def test_selfie_liveness_fail_requires_failure_code(self) -> None:
        with self.assertRaises(ValueError):
            validate_analysis_result(
                {
                    "result": "FAIL",
                    "score": 0.2,
                    "face_count": 0,
                    "liveness_completed": False,
                    "observed_sequence": [],
                    "step_confidences": [],
                    "quality_score": 0.2,
                    "spoof_suspicion_score": 0.8,
                    "spoof_signals": ["static_image"],
                    "failure_code": "",
                    "failure_reasons": ["No usable face was visible."],
                },
                JOB_TYPE_SELFIE_LIVENESS,
            )

    def test_government_id_face_match_schema_and_validation(self) -> None:
        result = validate_analysis_result(
            {
                "result": "PASS",
                "similarity": 96.4,
                "selfie_face_count": 1,
                "aadhaar_face_count": 1,
                "selfie_face_confidence": 99.1,
                "aadhaar_face_confidence": 98.2,
                "provider": "aws_rekognition",
                "quality_filter": "AUTO",
                "failure_code": "",
                "failure_reasons": [],
                "provider_response_summary": {
                    "compare_faces_match_count": 1,
                    "compare_faces_unmatched_count": 0,
                    "max_similarity": 96.4,
                },
            },
            JOB_TYPE_GOVERNMENT_ID_FACE_MATCH,
        )

        self.assertEqual(result["result"], "PASS")
        self.assertEqual(result["provider"], "aws_rekognition")
        self.assertAlmostEqual(result["similarity"], 96.4, places=5)

    def test_government_id_face_match_fail_requires_failure_code(self) -> None:
        with self.assertRaises(ValueError):
            validate_analysis_result(
                {
                    "result": "FAIL",
                    "similarity": 0,
                    "selfie_face_count": 1,
                    "aadhaar_face_count": 0,
                    "selfie_face_confidence": 99.1,
                    "aadhaar_face_confidence": 0,
                    "provider": "aws_rekognition",
                    "quality_filter": "AUTO",
                    "failure_code": "",
                    "failure_reasons": ["No clear Aadhaar face was detected."],
                    "provider_response_summary": {},
                },
                JOB_TYPE_GOVERNMENT_ID_FACE_MATCH,
            )


    def test_gig_category_schema_uses_curated_enum(self) -> None:
        category = GIG_POST_RESPONSE_SCHEMA["properties"]["gig_post"]["properties"]["category"]
        self.assertEqual(category["enum"], sorted(CANONICAL_CATEGORIES))
        self.assertNotIn("minLength", category)
        self.assertEqual(set(category["enum"]), {"makeup", "decor"})

    def test_gig_curated_category_is_accepted(self) -> None:
        for category in sorted(CANONICAL_CATEGORIES):
            with self.subTest(category=category):
                result = validate_analysis_result(_valid_gig_payload(category=category), JOB_TYPE_GIG_POST)
                self.assertEqual(result["gig_post"]["category"], category)

    def test_gig_category_is_normalized_to_clean_token(self) -> None:
        result = validate_analysis_result(_valid_gig_payload(category="  MakeUp  "), JOB_TYPE_GIG_POST)
        self.assertEqual(result["gig_post"]["category"], "makeup")

    def test_gig_non_curated_category_raises(self) -> None:
        for category in ("repair", "cleaning", "photography", "catering", ""):
            with self.subTest(category=category):
                with self.assertRaises(ValueError):
                    validate_analysis_result(_valid_gig_payload(category=category), JOB_TYPE_GIG_POST)

    def test_gig_non_string_category_raises(self) -> None:
        with self.assertRaises(ValueError):
            validate_analysis_result(_valid_gig_payload(category=123), JOB_TYPE_GIG_POST)


if __name__ == "__main__":
    unittest.main()
