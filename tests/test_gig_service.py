from __future__ import annotations

import unittest

from app.config import Config, DatabaseConfig, NatsConfig, S3Config, ServerConfig, ServiceConfig
from app.services.gig_service import GigService


class _FakeGigRepository:
    def __init__(self) -> None:
        self.last_submit_kwargs: dict | None = None

    async def submit_gig_atomic(self, **kwargs):
        self.last_submit_kwargs = kwargs
        return (
            {
                "id": "gig-1",
                "user_id": kwargs["user_id"],
                "status": "queued",
                "s3_bucket": kwargs["s3_bucket"],
                "s3_key": kwargs["s3_key"],
                "client_request_id": kwargs["client_request_id"],
                "deduplicated": False,
                "error_message": "",
                "result_json": None,
                "location_latitude": kwargs["location_latitude"],
                "location_longitude": kwargs["location_longitude"],
                "created_at": None,
                "updated_at": None,
                "started_at": None,
                "completed_at": None,
            },
            False,
        )


class GigServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_submit_gig_preserves_zero_latitude_when_longitude_present(self) -> None:
        repo = _FakeGigRepository()
        service = GigService(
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
                service=ServiceConfig(),
            ),
            repo,
        )

        await service.submit_gig(
            user_id="user-1",
            s3_bucket="bucket",
            s3_key="ai/gig-post/user-1/abc/source/video.mp4",
            upload_session_id="upload-session-1",
            client_request_id="client-1",
            force_rerun=False,
            location_latitude=0.0,
            location_longitude=77.5946,
        )

        self.assertIsNotNone(repo.last_submit_kwargs)
        self.assertEqual(repo.last_submit_kwargs["location_latitude"], 0.0)
        self.assertEqual(repo.last_submit_kwargs["location_longitude"], 77.5946)


if __name__ == "__main__":
    unittest.main()
