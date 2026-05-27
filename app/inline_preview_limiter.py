"""ASGI admission control for inline AI preview analysis."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any


logger = logging.getLogger(__name__)

ANALYZE_POST_MEDIA_PREVIEW_PATH = "/ai.v1.AIService/AnalyzePostMediaPreview"

Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[dict[str, Any], Receive, Send], Awaitable[None]]


class InlinePreviewConcurrencyLimiter:
    """Rejects excess preview-analysis calls before reading large request bodies."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_in_flight: int,
        max_body_bytes: int,
    ) -> None:
        if max_in_flight <= 0:
            raise ValueError("max_in_flight must be positive")
        if max_body_bytes <= 0:
            raise ValueError("max_body_bytes must be positive")
        self._app = app
        self._max_in_flight = max_in_flight
        self._max_body_bytes = max_body_bytes
        self._active = 0
        self._lock = asyncio.Lock()

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if not self._should_limit(scope):
            await self._app(scope, receive, send)
            return

        content_length = _content_length(scope)
        if content_length is not None and content_length > self._max_body_bytes:
            await _send_connect_error(
                send,
                status=413,
                code="invalid_argument",
                message="AI preview exceeds inline analysis size limit.",
            )
            return

        admitted = await self._try_admit()
        if not admitted:
            logger.info(
                "Rejecting inline preview analysis: active=%s limit=%s",
                self._active,
                self._max_in_flight,
            )
            await _send_connect_error(
                send,
                status=429,
                code="resource_exhausted",
                message="AI analysis capacity is full. Please retry shortly.",
                retry_after_seconds=3,
            )
            return

        try:
            await self._app(scope, receive, send)
        finally:
            await self._release()

    def _should_limit(self, scope: dict[str, Any]) -> bool:
        return (
            scope.get("type") == "http"
            and scope.get("method") == "POST"
            and str(scope.get("path", "")) == ANALYZE_POST_MEDIA_PREVIEW_PATH
        )

    async def _try_admit(self) -> bool:
        async with self._lock:
            if self._active >= self._max_in_flight:
                return False
            self._active += 1
            return True

    async def _release(self) -> None:
        async with self._lock:
            self._active = max(0, self._active - 1)


def _content_length(scope: dict[str, Any]) -> int | None:
    for key, value in scope.get("headers", []):
        if key.lower() == b"content-length":
            try:
                return int(value.decode("ascii"))
            except ValueError:
                return None
    return None


async def _send_connect_error(
    send: Send,
    *,
    status: int,
    code: str,
    message: str,
    retry_after_seconds: int | None = None,
) -> None:
    body = json.dumps(
        {
            "code": code,
            "message": message,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if retry_after_seconds is not None:
        headers.append((b"retry-after", str(retry_after_seconds).encode("ascii")))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
