from __future__ import annotations

import sys
import types
import unittest

import ai.v1.ai_pb2 as ai_pb2

from app.config import Config, DatabaseConfig, NatsConfig, S3Config, ServerConfig, ServiceConfig

_ai_connect_stub = types.ModuleType("ai.v1.ai_connect")
_ai_connect_stub.AIService = object
_ai_connect_stub.InternalAIService = object
sys.modules.setdefault("ai.v1.ai_connect", _ai_connect_stub)

from connectrpc.errors import ConnectError

from app.handlers.ai_handler import AIHandler
from app.handlers.internal_ai_handler import InternalAIHandler


class _FakeRequestContext:
    def request_headers(self):
        return {"X-User-ID": "user-1", "X-Authenticated": "true"}


class _FakeInternalRequestContext:
    def __init__(self, headers):
        self._headers = headers

    def request_headers(self):
        return self._headers


class _FakeStorageService:
    def head_object(self, bucket: str, key: str) -> None:
        self.last_head = (bucket, key)


class _FakeJobService:
    async def submit_job(self, **kwargs):
        self.last_submit = kwargs
        return (
            {
                "id": "job-1",
                "user_id": kwargs["user_id"],
                "job_type": kwargs["job_type"],
                "status": "succeeded",
                "s3_bucket": kwargs["s3_bucket"],
                "s3_key": kwargs["s3_key"],
                "upload_session_id": kwargs["upload_session_id"],
                "client_request_id": kwargs["client_request_id"],
                "deduplicated": False,
                "error_message": "",
                "created_at": 1,
                "updated_at": 2,
                "started_at": 3,
                "completed_at": 4,
                "result_json": {
                    "audio_language": {
                        "primary_locale": "en-IN",
                        "confidence": 0.91,
                        "alternatives": ["hi-IN"],
                        "speech_present": True,
                        "is_mixed_language": False,
                    },
                    "gig_post": {
                        "category": "repair",
                        "title": "MacBook Performance Repair",
                        "description": "Diagnose and improve a slow MacBook.",
                        "estimated_price": 1200,
                        "currency": "USD",
                        "hashtags": ["macbook", "repair"],
                        "gig_type": "onsite",
                        "estimated_duration": "3 hours",
                        "urgency": "high_priority",
                    },
                },
            },
            False,
        )


class AIHandlerTest(unittest.IsolatedAsyncioTestCase):
    async def test_submit_post_media_analysis_maps_submit_response(self) -> None:
        job_service = _FakeJobService()
        handler = AIHandler(
            Config(
                server=ServerConfig(),
                database=DatabaseConfig(url="postgresql://test"),
                nats=NatsConfig(auth_token="token"),
                s3=S3Config(
                    endpoint="https://example.com",
                    region="auto",
                    access_key_id="key",
                    secret_access_key="secret",
                    media_bucket="bucket",
                    media_cdn_domain="https://cdn.example.com",
                ),
                service=ServiceConfig(max_video_size=25 * 1024 * 1024),
            ),
            _FakeStorageService(),
            job_service,
        )

        response = await handler.submit_post_media_analysis(
            ai_pb2.SubmitPostMediaAnalysisRequest(
                job_type=ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
                s3_bucket="bucket",
                s3_key="ai/post-media/gig-post/user-1/abc/source/video.mp4",
                upload_session_id="upload-session-1",
                client_request_id="client-1",
            ),
            _FakeRequestContext(),
        )

        self.assertEqual(response.job.id, "job-1")
        self.assertEqual(response.job.job_type, ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST)
        self.assertEqual(response.job.result.audio_language.primary_locale, "en-IN")
        self.assertEqual(response.job.result.gig_post.currency, "USD")
        self.assertEqual(list(response.job.result.gig_post.hashtags), ["macbook", "repair"])
        self.assertEqual(job_service.last_submit["job_type"], "gig_post")


class InternalAIHandlerAuthTest(unittest.TestCase):
    def test_require_internal_accepts_service_name_without_token(self) -> None:
        handler = InternalAIHandler(Config(), _FakeJobService())

        handler._require_internal(_FakeInternalRequestContext({"X-Service-Name": "vihi-verification-service"}))

    def test_require_internal_rejects_missing_service_name(self) -> None:
        handler = InternalAIHandler(Config(), _FakeJobService())

        with self.assertRaises(ConnectError):
            handler._require_internal(_FakeInternalRequestContext({}))


if __name__ == "__main__":
    unittest.main()
