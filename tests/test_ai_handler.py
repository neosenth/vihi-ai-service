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

_gemini_analyzer_stub = types.ModuleType("app.gemini_analyzer")
_gemini_analyzer_stub.GeminiAnalyzer = object
sys.modules.setdefault("app.gemini_analyzer", _gemini_analyzer_stub)

from connectrpc.errors import ConnectError

from app.handlers.ai_handler import AIHandler
from app.handlers.internal_ai_handler import InternalAIHandler

sys.modules.pop("app.gemini_analyzer", None)


class _FakeRequestContext:
    def request_headers(self):
        return {"X-User-ID": "user-1", "X-Authenticated": "true"}


class _FakeInternalRequestContext:
    def __init__(self, headers):
        self._headers = headers

    def request_headers(self):
        return self._headers


class _FakeStorageService:
    def __init__(self, *, fail_archive: bool = False):
        self.fail_archive = fail_archive
        self.archive_calls = []

    def post_analysis_archive_location(self, *, user_id: str, job_id: str, job_type: str, filename: str) -> dict:
        ext = filename[filename.rfind(".") :] if "." in filename else ".mp4"
        return {
            "s3_bucket": "bucket",
            "s3_key": f"ai/post-media/{job_type.replace('_', '-')}/{user_id}/{job_id}/source/preview{ext}",
        }

    def put_post_analysis_archive(
        self,
        *,
        user_id: str,
        job_id: str,
        job_type: str,
        filename: str,
        content_type: str,
        media: bytes,
    ) -> dict:
        self.archive_calls.append(
            {
                "user_id": user_id,
                "job_id": job_id,
                "job_type": job_type,
                "filename": filename,
                "content_type": content_type,
                "media": media,
            }
        )
        if self.fail_archive:
            raise RuntimeError("R2 timeout")
        return self.post_analysis_archive_location(
            user_id=user_id,
            job_id=job_id,
            job_type=job_type,
            filename=filename,
        )


class _FakeJobService:
    def __init__(self, *, existing_row: dict | None = None):
        self.row = existing_row or _row()
        self.last_create = None
        self.repair_events = []

    async def create_direct_post_job(self, **kwargs):
        self.last_create = kwargs
        if self.row["status"] == "new":
            self.row.update(
                {
                    "status": "processing",
                    "user_id": kwargs["user_id"],
                    "job_type": kwargs["job_type"],
                    "client_request_id": kwargs["client_request_id"],
                    "archive_status": "pending",
                    "media_sha256": kwargs["media_sha256"],
                    "media_size_bytes": kwargs["media_size_bytes"],
                    "content_type": kwargs["content_type"],
                }
            )
            return dict(self.row), False
        return dict(self.row), True

    async def mark_succeeded(self, job_id: str, result_json: dict):
        self.row["status"] = "succeeded"
        self.row["result_json"] = result_json
        self.row["completed_at"] = 4
        return dict(self.row)

    async def mark_failed(self, job_id: str, error_message: str):
        self.row["status"] = "failed"
        self.row["error_message"] = error_message
        return dict(self.row)

    async def mark_archive_stored(self, job_id: str, *, s3_bucket: str, s3_key: str):
        self.row["archive_status"] = "stored"
        self.row["archive_error_message"] = ""
        self.row["s3_bucket"] = s3_bucket
        self.row["s3_key"] = s3_key
        return dict(self.row)

    async def mark_archive_failed(self, job_id: str, error_message: str):
        self.row["archive_status"] = "failed"
        self.row["archive_error_message"] = error_message
        return dict(self.row)

    async def publish_archive_repair_requested(self, row: dict):
        self.repair_events.append(row)

    async def get_job(self, job_id: str):
        return dict(self.row)


class _FakeAnalyzer:
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.calls = []

    async def analyze_inline_bytes(self, video_bytes: bytes, filename: str, content_type: str, **kwargs):
        self.calls.append(
            {
                "video_bytes": video_bytes,
                "filename": filename,
                "content_type": content_type,
                **kwargs,
            }
        )
        if self.fail:
            raise RuntimeError("Gemini unavailable")
        return _analysis_result()


def _analysis_result() -> dict:
    return {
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
    }


def _row(**overrides) -> dict:
    row = {
        "id": "job-1",
        "user_id": "user-1",
        "job_type": "gig_post",
        "status": "new",
        "s3_bucket": "",
        "s3_key": "",
        "upload_session_id": "",
        "client_request_id": "client-1",
        "deduplicated": False,
        "error_message": "",
        "archive_status": "pending",
        "archive_error_message": "",
        "media_sha256": "",
        "media_size_bytes": 0,
        "content_type": "",
        "created_at": 1,
        "updated_at": 2,
        "started_at": 3,
        "completed_at": 0,
        "result_json": None,
        "location_latitude": None,
        "location_longitude": None,
    }
    row.update(overrides)
    return row


class AIHandlerTest(unittest.IsolatedAsyncioTestCase):
    def _handler(self, *, storage=None, jobs=None, analyzer=None, max_bytes: int = 25 * 1024 * 1024) -> AIHandler:
        return AIHandler(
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
                service=ServiceConfig(inline_preview_max_bytes=max_bytes),
            ),
            storage or _FakeStorageService(),
            jobs or _FakeJobService(),
            analyzer or _FakeAnalyzer(),
        )

    async def test_analyze_post_media_preview_runs_inline_analysis_and_archive(self) -> None:
        job_service = _FakeJobService()
        storage = _FakeStorageService()
        analyzer = _FakeAnalyzer()
        handler = self._handler(storage=storage, jobs=job_service, analyzer=analyzer)

        response = await handler.analyze_post_media_preview(
            ai_pb2.AnalyzePostMediaPreviewRequest(
                job_type=ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
                filename="preview.mp4",
                content_type="video/mp4",
                media=b"preview-bytes",
                client_request_id="client-1",
            ),
            _FakeRequestContext(),
        )

        self.assertEqual(response.job.id, "job-1")
        self.assertEqual(response.job.job_type, ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST)
        self.assertEqual(response.job.result.audio_language.primary_locale, "en-IN")
        self.assertEqual(response.job.result.gig_post.currency, "USD")
        self.assertEqual(list(response.job.result.gig_post.hashtags), ["macbook", "repair"])
        self.assertEqual(response.job.archive_status, ai_pb2.POST_MEDIA_ANALYSIS_ARCHIVE_STATUS_STORED)
        self.assertEqual(response.job.content_type, "video/mp4")
        self.assertEqual(job_service.last_create["job_type"], "gig_post")
        self.assertEqual(job_service.last_create["media_size_bytes"], len(b"preview-bytes"))
        self.assertEqual(storage.archive_calls[0]["media"], b"preview-bytes")
        self.assertEqual(analyzer.calls[0]["content_type"], "video/mp4")

    async def test_analyze_post_media_preview_accepts_webm_archive_and_analysis(self) -> None:
        job_service = _FakeJobService()
        storage = _FakeStorageService()
        analyzer = _FakeAnalyzer()
        handler = self._handler(storage=storage, jobs=job_service, analyzer=analyzer)

        response = await handler.analyze_post_media_preview(
            ai_pb2.AnalyzePostMediaPreviewRequest(
                job_type=ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
                filename="preview.webm",
                content_type="video/webm",
                media=b"webm-preview-bytes",
                client_request_id="client-1",
            ),
            _FakeRequestContext(),
        )

        self.assertEqual(response.job.content_type, "video/webm")
        self.assertEqual(job_service.last_create["content_type"], "video/webm")
        self.assertEqual(storage.archive_calls[0]["filename"], "preview.webm")
        self.assertEqual(storage.archive_calls[0]["content_type"], "video/webm")
        self.assertIn("/source/preview.webm", job_service.row["s3_key"])
        self.assertEqual(analyzer.calls[0]["filename"], "preview.webm")
        self.assertEqual(analyzer.calls[0]["content_type"], "video/webm")

    async def test_analyze_post_media_preview_returns_stored_deduped_result(self) -> None:
        job_service = _FakeJobService(
            existing_row=_row(
                status="succeeded",
                archive_status="stored",
                s3_bucket="bucket",
                s3_key="ai/post-media/gig-post/user-1/job-1/source/preview.mp4",
                result_json=_analysis_result(),
                content_type="video/mp4",
                media_size_bytes=10,
            )
        )
        storage = _FakeStorageService()
        analyzer = _FakeAnalyzer()
        handler = self._handler(storage=storage, jobs=job_service, analyzer=analyzer)

        response = await handler.analyze_post_media_preview(
            ai_pb2.AnalyzePostMediaPreviewRequest(
                job_type=ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
                filename="preview.mp4",
                content_type="video/mp4",
                media=b"preview-bytes",
                client_request_id="client-1",
            ),
            _FakeRequestContext(),
        )

        self.assertTrue(response.deduplicated)
        self.assertEqual(response.job.id, "job-1")
        self.assertEqual(storage.archive_calls, [])
        self.assertEqual(analyzer.calls, [])

    async def test_analyze_post_media_preview_archive_failure_is_retryable(self) -> None:
        job_service = _FakeJobService()
        handler = self._handler(
            storage=_FakeStorageService(fail_archive=True),
            jobs=job_service,
            analyzer=_FakeAnalyzer(),
        )

        with self.assertRaises(ConnectError):
            await handler.analyze_post_media_preview(
                ai_pb2.AnalyzePostMediaPreviewRequest(
                    job_type=ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
                    filename="preview.mp4",
                    content_type="video/mp4",
                    media=b"preview-bytes",
                    client_request_id="client-1",
                ),
                _FakeRequestContext(),
            )

        self.assertEqual(job_service.row["status"], "succeeded")
        self.assertEqual(job_service.row["archive_status"], "failed")
        self.assertTrue(job_service.repair_events)

    async def test_analyze_post_media_preview_gemini_failure_marks_job_failed(self) -> None:
        job_service = _FakeJobService()
        handler = self._handler(
            storage=_FakeStorageService(),
            jobs=job_service,
            analyzer=_FakeAnalyzer(fail=True),
        )

        with self.assertRaises(ConnectError):
            await handler.analyze_post_media_preview(
                ai_pb2.AnalyzePostMediaPreviewRequest(
                    job_type=ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
                    filename="preview.mp4",
                    content_type="video/mp4",
                    media=b"preview-bytes",
                    client_request_id="client-1",
                ),
                _FakeRequestContext(),
            )

        self.assertEqual(job_service.row["status"], "failed")
        self.assertIn("Gemini unavailable", job_service.row["error_message"])

    async def test_analyze_post_media_preview_rejects_oversized_media(self) -> None:
        handler = self._handler(max_bytes=3)

        with self.assertRaises(ConnectError):
            await handler.analyze_post_media_preview(
                ai_pb2.AnalyzePostMediaPreviewRequest(
                    job_type=ai_pb2.POST_MEDIA_ANALYSIS_JOB_TYPE_GIG_POST,
                    filename="preview.mp4",
                    content_type="video/mp4",
                    media=b"too-large",
                    client_request_id="client-1",
                ),
                _FakeRequestContext(),
            )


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
