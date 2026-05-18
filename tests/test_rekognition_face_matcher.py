from __future__ import annotations

import unittest

from app.rekognition_face_matcher import FaceMatchInput, RekognitionFaceMatcher


class FakeRekognitionClient:
    def __init__(self, *, face_counts: list[int], similarity: float) -> None:
        self._face_counts = face_counts
        self._similarity = similarity
        self.compare_calls = 0

    def detect_faces(self, **_: object) -> dict:
        count = self._face_counts.pop(0)
        return {
            "FaceDetails": [
                {"Confidence": 99.0 - index}
                for index in range(count)
            ]
        }

    def compare_faces(self, **_: object) -> dict:
        self.compare_calls += 1
        if self._similarity <= 0:
            return {"FaceMatches": [], "UnmatchedFaces": [{}]}
        return {
            "FaceMatches": [{"Similarity": self._similarity}],
            "UnmatchedFaces": [],
        }


class RekognitionFaceMatcherTest(unittest.TestCase):
    def test_passes_when_exactly_one_face_matches_threshold(self) -> None:
        client = FakeRekognitionClient(face_counts=[1, 1], similarity=94.2)
        matcher = RekognitionFaceMatcher(client, min_face_confidence=95.0, quality_filter="AUTO")

        result = matcher.compare(
            FaceMatchInput(
                selfie_bytes=b"selfie",
                aadhaar_portrait_bytes=b"aadhaar",
                min_similarity=90.0,
            )
        )

        self.assertEqual(result["result"], "PASS")
        self.assertAlmostEqual(result["similarity"], 94.2, places=5)
        self.assertEqual(result["provider_response_summary"]["compare_faces_match_count"], 1)

    def test_fails_without_calling_compare_when_face_count_is_invalid(self) -> None:
        client = FakeRekognitionClient(face_counts=[2, 1], similarity=99.0)
        matcher = RekognitionFaceMatcher(client, min_face_confidence=95.0, quality_filter="AUTO")

        result = matcher.compare(
            FaceMatchInput(
                selfie_bytes=b"selfie",
                aadhaar_portrait_bytes=b"aadhaar",
                min_similarity=90.0,
            )
        )

        self.assertEqual(result["result"], "FAIL")
        self.assertEqual(result["failure_code"], "selfie_face_count_invalid")
        self.assertEqual(client.compare_calls, 0)

    def test_fails_when_similarity_is_below_threshold(self) -> None:
        client = FakeRekognitionClient(face_counts=[1, 1], similarity=82.5)
        matcher = RekognitionFaceMatcher(client, min_face_confidence=95.0, quality_filter="AUTO")

        result = matcher.compare(
            FaceMatchInput(
                selfie_bytes=b"selfie",
                aadhaar_portrait_bytes=b"aadhaar",
                min_similarity=90.0,
            )
        )

        self.assertEqual(result["result"], "FAIL")
        self.assertEqual(result["failure_code"], "face_match_below_threshold")
        self.assertAlmostEqual(result["similarity"], 82.5, places=5)


if __name__ == "__main__":
    unittest.main()
