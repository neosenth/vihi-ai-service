from __future__ import annotations

import asyncio
import json
import unittest

from app.inline_preview_limiter import (
    ANALYZE_POST_MEDIA_PREVIEW_PATH,
    InlinePreviewConcurrencyLimiter,
)


def _scope(
    path: str = ANALYZE_POST_MEDIA_PREVIEW_PATH,
    *,
    content_length: int | None = None,
) -> dict:
    headers = []
    if content_length is not None:
        headers.append((b"content-length", str(content_length).encode("ascii")))
    return {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": headers,
    }


async def _receive() -> dict:
    raise AssertionError("rejected requests must not read the request body")


def _sender(events: list[dict]):
    async def send(message: dict) -> None:
        events.append(message)

    return send


class InlinePreviewConcurrencyLimiterTest(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_excess_requests_without_reading_body(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        app_calls = 0

        async def app(scope, receive, send):
            nonlocal app_calls
            app_calls += 1
            started.set()
            await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        limiter = InlinePreviewConcurrencyLimiter(app, max_in_flight=1, max_body_bytes=1024)
        first_events: list[dict] = []
        first_task = asyncio.create_task(
            limiter(_scope(content_length=10), _receive, _sender(first_events))
        )
        await started.wait()

        second_events: list[dict] = []
        await limiter(_scope(content_length=10), _receive, _sender(second_events))

        release.set()
        await first_task

        self.assertEqual(app_calls, 1)
        self.assertEqual(second_events[0]["status"], 429)
        body = json.loads(second_events[1]["body"].decode("utf-8"))
        self.assertEqual(body["code"], "resource_exhausted")

    async def test_rejects_oversized_content_length_without_reading_body(self) -> None:
        app_calls = 0

        async def app(scope, receive, send):
            nonlocal app_calls
            app_calls += 1

        limiter = InlinePreviewConcurrencyLimiter(app, max_in_flight=1, max_body_bytes=1024)
        events: list[dict] = []

        await limiter(_scope(content_length=2048), _receive, _sender(events))

        self.assertEqual(app_calls, 0)
        self.assertEqual(events[0]["status"], 413)
        body = json.loads(events[1]["body"].decode("utf-8"))
        self.assertEqual(body["code"], "invalid_argument")


if __name__ == "__main__":
    unittest.main()
