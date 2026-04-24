from __future__ import annotations

import unittest

from app.config import Config, DatabaseConfig, NatsConfig, S3Config, ServerConfig, ServiceConfig
from app.services.job_service import JobService


class _FakeJobRepository:
    def __init__(self, *, deduped: bool = False, status: str = "queued") -> None:
        self.deduped = deduped
        self.status = status
        self.last_submit_kwargs: dict | None = None

    async def submit_job_atomic(self, **kwargs):
        self.last_submit_kwargs = kwargs
        return (
            {
                "id": "job-1",
                "user_id": kwargs["user_id"],
                "job_type": kwargs["job_type"],
                "status": self.status,
                "s3_bucket": kwargs["s3_bucket"],
                "s3_key": kwargs["s3_key"],
                "upload_session_id": kwargs["upload_session_id"],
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
            self.deduped,
        )


class JobServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_submit_job_preserves_zero_latitude_when_longitude_present(self) -> None:
        repo = _FakeJobRepository()
        service = JobService(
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

        await service.submit_job(
            user_id="user-1",
            job_type="normal_post",
            s3_bucket="bucket",
            s3_key="ai/post-media/normal-post/user-1/abc/source/video.mp4",
            upload_session_id="upload-session-1",
            client_request_id="client-1",
            force_rerun=False,
            location_latitude=0.0,
            location_longitude=77.5946,
        )

        self.assertIsNotNone(repo.last_submit_kwargs)
        self.assertEqual(repo.last_submit_kwargs["location_latitude"], 0.0)
        self.assertEqual(repo.last_submit_kwargs["location_longitude"], 77.5946)
        self.assertEqual(repo.last_submit_kwargs["job_type"], "normal_post")

    async def test_submit_job_republishes_deduped_queued_jobs(self) -> None:
        repo = _FakeJobRepository(deduped=True, status="queued")
        service = JobService(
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
                ),
                service=ServiceConfig(),
            ),
            repo,
        )
        published: list[dict] = []

        async def capture_publish(row: dict) -> None:
            published.append(row)

        service._publish_submitted = capture_publish  # type: ignore[method-assign]

        row, deduped = await service.submit_job(
            user_id="user-1",
            job_type="normal_post",
            s3_bucket="bucket",
            s3_key="ai/post-media/normal-post/user-1/abc/source/video.mp4",
            upload_session_id="upload-session-1",
            client_request_id="client-1",
            force_rerun=False,
            location_latitude=0.0,
            location_longitude=0.0,
        )

        self.assertTrue(deduped)
        self.assertEqual(row["status"], "queued")
        self.assertEqual(len(published), 1)


if __name__ == "__main__":
    unittest.main()
