"""Tests for WORKER_MODE gating and in-process worker startup/shutdown."""

from __future__ import annotations

import asyncio
import os
import threading
import unittest
from unittest import mock

from botocore.exceptions import ClientError
from nats.errors import TimeoutError as NATSTimeoutError

import app.worker as worker_module
from app.config import Config, NatsConfig, WorkerConfig
from app.worker_mode import (
    WORKER_MODE_ENV,
    WORKER_MODE_INPROCESS,
    WORKER_MODE_SERVER,
    WORKER_MODE_WORKER,
    resolve_worker_mode,
    should_run_server,
    should_run_worker_in_process,
)


class WorkerModeGatingTest(unittest.TestCase):
    def test_default_is_inprocess(self) -> None:
        with mock.patch.dict("os.environ", {}, clear=False):
            import os

            os.environ.pop(WORKER_MODE_ENV, None)
            self.assertEqual(resolve_worker_mode(), WORKER_MODE_INPROCESS)

    def test_empty_env_is_inprocess(self) -> None:
        with mock.patch.dict("os.environ", {WORKER_MODE_ENV: ""}):
            self.assertEqual(resolve_worker_mode(), WORKER_MODE_INPROCESS)

    def test_reads_env(self) -> None:
        with mock.patch.dict("os.environ", {WORKER_MODE_ENV: "server"}):
            self.assertEqual(resolve_worker_mode(), WORKER_MODE_SERVER)

    def test_explicit_values_normalized(self) -> None:
        self.assertEqual(resolve_worker_mode("  INPROCESS "), WORKER_MODE_INPROCESS)
        self.assertEqual(resolve_worker_mode("Server"), WORKER_MODE_SERVER)
        self.assertEqual(resolve_worker_mode("worker"), WORKER_MODE_WORKER)

    def test_invalid_value_raises(self) -> None:
        with self.assertRaises(ValueError):
            resolve_worker_mode("both")

    def test_should_run_server(self) -> None:
        self.assertTrue(should_run_server(WORKER_MODE_INPROCESS))
        self.assertTrue(should_run_server(WORKER_MODE_SERVER))
        self.assertFalse(should_run_server(WORKER_MODE_WORKER))

    def test_should_run_worker_in_process(self) -> None:
        self.assertTrue(should_run_worker_in_process(WORKER_MODE_INPROCESS))
        self.assertFalse(should_run_worker_in_process(WORKER_MODE_SERVER))
        self.assertFalse(should_run_worker_in_process(WORKER_MODE_WORKER))


class _FakeJobRepository:
    instances: list["_FakeJobRepository"] = []

    def __init__(self, *, dsn: str, min_size: int, max_size: int) -> None:
        self.dsn = dsn
        self.min_size = min_size
        self.max_size = max_size
        self.connected = False
        self.closed = False
        _FakeJobRepository.instances.append(self)

    async def connect(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.closed = True


class _FakeSubscription:
    def __init__(self) -> None:
        self.fetch_calls = 0

    async def fetch(self, batch: int = 1, timeout: float = 1.0):
        self.fetch_calls += 1
        await asyncio.sleep(0.005)
        raise NATSTimeoutError


class _FakeJetStream:
    def __init__(self) -> None:
        self.subscriptions: list[tuple[str, str, _FakeSubscription]] = []

    async def pull_subscribe(self, subject: str, durable: str) -> _FakeSubscription:
        sub = _FakeSubscription()
        self.subscriptions.append((subject, durable, sub))
        return sub


class _FakeNATS:
    def __init__(self) -> None:
        self.connected = False
        self.drained = False
        self.closed = False
        self.connect_kwargs: dict | None = None
        self.js = _FakeJetStream()

    async def connect(self, servers, token) -> None:
        self.connected = True
        self.connect_kwargs = {"servers": servers, "token": token}

    def jetstream(self) -> _FakeJetStream:
        return self.js

    @property
    def is_connected(self) -> bool:
        return self.connected and not self.closed

    async def drain(self) -> None:
        self.drained = True

    async def close(self) -> None:
        self.closed = True
        self.connected = False


def _test_config() -> Config:
    cfg = Config(
        nats=NatsConfig(
            servers="nats://fake:4222",
            auth_token="fake-token",
            subject_ai_events="test.ai.events",
            subject_ai_dlq="test.ai.dlq",
            subject_user_events="test.user.events",
            durable="test-durable",
        ),
        worker=WorkerConfig(concurrency=2, ack_progress_interval_seconds=10),
    )
    cfg.database.url = "postgresql://fake"
    return cfg


class WorkerStartStopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        _FakeJobRepository.instances.clear()
        patches = [
            mock.patch.object(worker_module, "JobRepository", _FakeJobRepository),
            mock.patch.object(worker_module, "GeminiAnalyzer", lambda cfg: object()),
            mock.patch.object(worker_module, "RekognitionFaceMatcher", lambda *a, **kw: object()),
            mock.patch.object(worker_module.boto3, "client", lambda *a, **kw: object()),
            mock.patch.object(worker_module, "NATS", _FakeNATS),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    async def test_start_worker_starts_loops_and_stop_drains(self) -> None:
        cfg = _test_config()
        runtime = await worker_module.start_worker(cfg)

        repo = _FakeJobRepository.instances[0]
        nc = runtime.nc
        self.assertTrue(repo.connected)
        self.assertTrue(nc.is_connected)
        self.assertEqual(nc.connect_kwargs, {"servers": ["nats://fake:4222"], "token": "fake-token"})

        # Let both consumer loops spin: subjects + durables must be unchanged.
        await asyncio.sleep(0.05)
        subs = {(subject, durable) for subject, durable, _ in nc.js.subscriptions}
        self.assertEqual(
            subs,
            {
                ("test.ai.events", "test-durable"),
                ("test.user.events", "test-durable-account-deletion"),
            },
        )
        self.assertFalse(runtime.consume_task.done())
        self.assertFalse(runtime.deletion_task.done())
        main_sub = next(s for subj, _, s in nc.js.subscriptions if subj == "test.ai.events")
        self.assertGreater(main_sub.fetch_calls, 0)

        await runtime.stop()
        self.assertTrue(runtime.consume_task.done())
        self.assertTrue(runtime.deletion_task.done())
        self.assertTrue(nc.drained)
        self.assertTrue(nc.closed)
        self.assertTrue(repo.closed)

        # stop() is idempotent.
        await runtime.stop()

    async def test_start_worker_cleans_up_on_subscribe_failure(self) -> None:
        async def _boom(subject, durable):
            raise RuntimeError("subscribe failed")

        with mock.patch.object(_FakeJetStream, "pull_subscribe", staticmethod(_boom)):
            with self.assertRaises(RuntimeError):
                await worker_module.start_worker(_test_config())
        repo = _FakeJobRepository.instances[0]
        self.assertTrue(repo.closed)

    async def test_start_in_process_worker_raises_on_startup_failure(self) -> None:
        # Fatal semantics: the caller (app.main) must see the failure and exit
        # non-zero instead of degrading to server-only.
        with mock.patch.object(worker_module, "load_config", side_effect=ValueError("GEMINI_API_KEY is required")):
            with self.assertRaises(ValueError):
                await worker_module.start_in_process_worker()

    async def test_start_in_process_worker_uses_worker_config(self) -> None:
        cfg = _test_config()
        with mock.patch.object(worker_module, "load_config", return_value=cfg) as load_mock:
            runtime = await worker_module.start_in_process_worker()
        self.assertIsNotNone(runtime)
        load_mock.assert_called_once_with(require_worker_dependencies=True)
        await runtime.stop()

    async def _wait_for(self, predicate, timeout: float = 1.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while not predicate():
            if asyncio.get_running_loop().time() > deadline:
                self.fail("condition not reached within timeout")
            await asyncio.sleep(0.005)

    async def test_fatal_callback_fires_when_analysis_loop_dies(self) -> None:
        runtime = await worker_module.start_worker(_test_config())
        fatal_calls: list[str] = []
        runtime.add_fatal_callbacks(fatal_calls.append)

        await self._wait_for(lambda: len(runtime.nc.js.subscriptions) == 2)
        main_sub = next(s for subj, _, s in runtime.nc.js.subscriptions if subj == "test.ai.events")

        async def _boom(batch: int = 1, timeout: float = 1.0):
            raise RuntimeError("consume loop crashed")

        main_sub.fetch = _boom
        with self.assertLogs("app.worker", level="CRITICAL"):
            await self._wait_for(lambda: bool(fatal_calls))
        self.assertEqual(fatal_calls, ["analysis-consumer"])
        await runtime.stop()

    async def test_fatal_callback_fires_when_deletion_loop_dies(self) -> None:
        runtime = await worker_module.start_worker(_test_config())
        fatal_calls: list[str] = []
        runtime.add_fatal_callbacks(fatal_calls.append)

        await self._wait_for(lambda: len(runtime.nc.js.subscriptions) == 2)
        deletion_sub = next(s for subj, _, s in runtime.nc.js.subscriptions if subj == "test.user.events")

        async def _boom(batch: int = 1, timeout: float = 1.0):
            raise RuntimeError("deletion loop crashed")

        deletion_sub.fetch = _boom
        with self.assertLogs("app.worker", level="CRITICAL"):
            await self._wait_for(lambda: bool(fatal_calls))
        self.assertEqual(fatal_calls, ["account-deletion-consumer"])
        await runtime.stop()

    async def test_fatal_callback_not_fired_on_graceful_stop(self) -> None:
        runtime = await worker_module.start_worker(_test_config())
        fatal_calls: list[str] = []
        runtime.add_fatal_callbacks(fatal_calls.append)
        await asyncio.sleep(0.02)
        await runtime.stop()
        await asyncio.sleep(0)  # let any pending done-callbacks run
        self.assertEqual(fatal_calls, [])


class DeleteS3ObjectTest(unittest.IsolatedAsyncioTestCase):
    async def test_delete_runs_off_event_loop_thread(self) -> None:
        calls: list[tuple[str, str, threading.Thread]] = []

        class _S3:
            def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803 - boto3 API
                calls.append((Bucket, Key, threading.current_thread()))

        loop_thread = threading.current_thread()
        await worker_module._delete_s3_object_if_present(_S3(), "bucket", "key")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ("bucket", "key"))
        self.assertIsNot(calls[0][2], loop_thread)

    async def test_delete_skips_blank_bucket_or_key(self) -> None:
        class _S3:
            def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803 - boto3 API
                raise AssertionError("must not be called")

        await worker_module._delete_s3_object_if_present(_S3(), "", "key")
        await worker_module._delete_s3_object_if_present(_S3(), "bucket", "  ")

    async def test_delete_swallows_not_found(self) -> None:
        class _S3:
            def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803 - boto3 API
                raise ClientError({"Error": {"Code": "NoSuchKey"}}, "DeleteObject")

        await worker_module._delete_s3_object_if_present(_S3(), "bucket", "key")

    async def test_delete_raises_other_client_errors(self) -> None:
        class _S3:
            def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803 - boto3 API
                raise ClientError({"Error": {"Code": "AccessDenied"}}, "DeleteObject")

        with self.assertRaises(ClientError):
            await worker_module._delete_s3_object_if_present(_S3(), "bucket", "key")


class DrainTimeoutTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        _FakeJobRepository.instances.clear()

    def _runtime(self, in_flight: set[asyncio.Task]) -> worker_module.WorkerRuntime:
        repo = _FakeJobRepository(dsn="postgresql://fake", min_size=1, max_size=2)

        async def _forever() -> None:
            await asyncio.sleep(60)

        return worker_module.WorkerRuntime(
            repo=repo,
            nc=_FakeNATS(),
            consume_task=asyncio.ensure_future(_forever()),
            deletion_task=asyncio.ensure_future(_forever()),
            in_flight=in_flight,
        )

    async def test_stop_logs_stranded_jobs_and_continues_on_drain_timeout(self) -> None:
        async def _hung_job() -> None:
            await asyncio.sleep(60)

        hung = asyncio.ensure_future(_hung_job())
        hung.set_name("ai-analysis-job:job-123")
        runtime = self._runtime({hung})

        with mock.patch.dict(os.environ, {worker_module.DRAIN_SECONDS_ENV: "0.05"}):
            with self.assertLogs("app.worker", level="ERROR") as logs:
                await runtime.stop()

        self.assertTrue(any("ai-analysis-job:job-123" in line for line in logs.output))
        self.assertTrue(runtime.repo.closed)
        await asyncio.gather(hung, return_exceptions=True)
        self.assertTrue(hung.cancelled())

    async def test_stop_drains_fast_tasks_without_timeout(self) -> None:
        done: list[str] = []

        async def _quick_job() -> None:
            await asyncio.sleep(0.01)
            done.append("job")

        quick = asyncio.ensure_future(_quick_job())
        runtime = self._runtime({quick})

        with mock.patch.dict(os.environ, {worker_module.DRAIN_SECONDS_ENV: "5"}):
            with self.assertNoLogs("app.worker", level="ERROR"):
                await runtime.stop()

        self.assertEqual(done, ["job"])
        self.assertTrue(runtime.repo.closed)

    def test_drain_seconds_env_parsing(self) -> None:
        with mock.patch.dict(os.environ, {worker_module.DRAIN_SECONDS_ENV: "7.5"}):
            self.assertEqual(worker_module._shutdown_drain_seconds(), 7.5)
        with mock.patch.dict(os.environ, {worker_module.DRAIN_SECONDS_ENV: ""}):
            self.assertEqual(worker_module._shutdown_drain_seconds(), worker_module.DEFAULT_DRAIN_SECONDS)
        with mock.patch.dict(os.environ, {worker_module.DRAIN_SECONDS_ENV: "nonsense"}):
            self.assertEqual(worker_module._shutdown_drain_seconds(), worker_module.DEFAULT_DRAIN_SECONDS)
        with mock.patch.dict(os.environ, {worker_module.DRAIN_SECONDS_ENV: "-3"}):
            self.assertEqual(worker_module._shutdown_drain_seconds(), worker_module.DEFAULT_DRAIN_SECONDS)


if __name__ == "__main__":
    unittest.main()
