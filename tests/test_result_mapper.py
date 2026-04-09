from __future__ import annotations

import unittest

import ai.v1.ai_pb2 as ai_pb2
import gig.v1.gig_pb2 as gig_pb2

from app.result_mapper import gig_type_to_proto, to_proto_gig, urgency_to_proto


def _row(*, status: str = "succeeded", result_json: dict | None = None) -> dict:
    return {
        "id": "gig-1",
        "user_id": "user-1",
        "status": status,
        "s3_bucket": "bucket",
        "s3_key": "ai/gig-post/user-1/abc/source/video.mp4",
        "client_request_id": "client-1",
        "deduplicated": False,
        "error_message": "",
        "created_at": 1,
        "updated_at": 2,
        "started_at": 3,
        "completed_at": 4,
        "result_json": result_json,
    }


class ResultMapperTest(unittest.TestCase):
    def test_to_proto_gig_maps_canonical_result_exactly(self) -> None:
        row = _row(
            result_json={
                "category": "repair",
                "title": "MacBook Performance Repair",
                "description": "Diagnose and improve a slow MacBook.",
                "estimated_price": 1200,
                "currency": "INR",
                "hashtags": ["macbook", "repair"],
                "gig_type": "onsite",
                "estimated_duration": "3 hours",
                "urgency": "high_priority",
            }
        )

        gig = to_proto_gig(row)

        self.assertEqual(
            gig.status,
            ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_SUCCEEDED,
        )
        self.assertEqual(gig.result.estimated_price, 1200)
        self.assertEqual(gig.result.currency, "INR")
        self.assertEqual(list(gig.result.hashtags), ["macbook", "repair"])
        self.assertEqual(gig.result.gig_type, gig_pb2.GIG_TYPE_ONSITE)
        self.assertEqual(
            gig.result.urgency,
            gig_pb2.GIG_URGENCY_HIGH_PRIORITY,
        )

    def test_to_proto_gig_surfaces_malformed_success_as_failed(self) -> None:
        row = _row(
            result_json={
                "category": "repair",
                "title": "MacBook Performance Repair",
                "description": "Diagnose and improve a slow MacBook.",
                "estimated_price": 1200,
                "currency": "INR",
                "hashtags": ["macbook", "repair"],
                "gig_type": "onsite",
                "estimated_duration": "3 hours",
                "urgency": "normal",
            }
        )

        gig = to_proto_gig(row)

        self.assertEqual(
            gig.status,
            ai_pb2.GIG_POST_VIDEO_ANALYSIS_GIG_STATUS_FAILED,
        )
        self.assertTrue(gig.error_message)
        self.assertFalse(gig.HasField("result"))

    def test_exact_proto_mappers_do_not_accept_legacy_aliases(self) -> None:
        self.assertEqual(gig_type_to_proto("onsite"), gig_pb2.GIG_TYPE_ONSITE)
        self.assertEqual(
            gig_type_to_proto("ONSITE"),
            gig_pb2.GIG_TYPE_UNSPECIFIED,
        )
        self.assertEqual(
            gig_type_to_proto("GIGSITE_ONSITE"),
            gig_pb2.GIG_TYPE_UNSPECIFIED,
        )

        self.assertEqual(
            urgency_to_proto("urgent"),
            gig_pb2.GIG_URGENCY_URGENT,
        )
        self.assertEqual(
            urgency_to_proto("URGENT"),
            gig_pb2.GIG_URGENCY_UNSPECIFIED,
        )
        self.assertEqual(
            urgency_to_proto("URGENCY_URGENT"),
            gig_pb2.GIG_URGENCY_UNSPECIFIED,
        )


if __name__ == "__main__":
    unittest.main()
