import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import threading

import pytest

from hitcronet import AsyncClient, Client, ClientClosedError, RequestCancelled, RequestError, RequestTimeout, RetryConfig
from test_extensions import running


@pytest.fixture
def retry_server():
    calls = []
    attempted = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            calls.append((self.command, self.path, body, self.headers.get("Cookie")))
            attempted.set()
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/always")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path == "/broken-stream":
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                self.wfile.write(b"partial")
                self.close_connection = True
                return
            status = 503 if self.path.startswith("/always") or len(calls) == 1 else 200
            self.send_response(status)
            self.send_header("Content-Length", str(len(body) or 2))
            self.send_header("Set-Cookie", "attempt=yes; Path=/")
            if self.path == "/always-wait":
                self.send_header("Retry-After", "30")
            self.end_headers()
            self.wfile.write(body or b"ok")

        do_POST = do_PUT = do_GET

        def log_message(self, *_args):
            pass

    with running(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as server:
        yield f"http://127.0.0.1:{server.server_port}", calls, attempted


@pytest.mark.parametrize("stream", [False, True])
def test_sync_retry_cookies_and_budget(real_library, retry_server, stream):
    url, calls, _ = retry_server
    with Client(real_library, retry=RetryConfig(max_retries=2, backoff_factor=0)) as client:
        with client.get(url, stream=stream) as response:
            assert response.status_code == 200
            assert response.retry_count == 1
            assert response.content == b"ok"
        assert len(calls) == 2
        assert calls[-1][3] == "attempt=yes"
        assert client.get(url + "/always").status_code == 503
        assert len(calls) == 5
        assert client.get(url + "/always", retry=None).retry_count == 0
        assert len(calls) == 6


def test_retry_default_and_post_are_not_replayed(real_library, retry_server):
    url, calls, _ = retry_server
    with Client(real_library) as client:
        assert client.get(url + "/always").status_code == 503
        assert len(calls) == 1
    with Client(real_library, retry=RetryConfig(backoff_factor=0)) as client:
        assert client.post(url + "/always", data=b"payment").status_code == 503
        assert len(calls) == 2


def test_retry_rewinds_upload_from_original_position(real_library, retry_server):
    url, calls, _ = retry_server
    source = io.BytesIO(b"prefix-payload")
    source.seek(7)
    with Client(real_library, retry=RetryConfig(backoff_factor=0)) as client:
        response = client.put(url, data=source)
        assert response.content == b"payload"
        assert [c[2] for c in calls] == [b"payload", b"payload"]
        assert not source.closed


def test_explicit_post_opt_in(real_library, retry_server):
    url, calls, _ = retry_server
    with Client(real_library, retry=RetryConfig(allowed_methods=("POST",), backoff_factor=0)) as client:
        assert client.post(url, data=b"explicit-replay").content == b"explicit-replay"
        assert [c[2] for c in calls] == [b"explicit-replay", b"explicit-replay"]


def test_stream_failure_after_headers_is_not_replayed(real_library, retry_server):
    url, calls, _ = retry_server
    with Client(real_library, retry=RetryConfig(backoff_factor=0)) as client:
        with client.get(url + "/broken-stream", stream=True) as response:
            with pytest.raises(RequestError):
                _ = response.content
        assert len(calls) == 1


def test_redirect_history_and_shared_retry_budget(real_library, retry_server):
    url, calls, _ = retry_server
    with Client(real_library, retry=RetryConfig(max_retries=2, backoff_factor=0)) as client:
        response = client.get(url + "/redirect")
        assert response.status_code == 503
        assert response.retry_count == 2
        assert [r.status_code for r in response.history] == [302]
        assert [c[1] for c in calls] == ["/redirect", "/always", "/always", "/always"]


def test_retry_wait_respects_total_deadline(real_library, retry_server):
    url, calls, _ = retry_server
    with Client(real_library, retry=RetryConfig(), timeout=0.15) as client:
        with pytest.raises(RequestTimeout):
            client.get(url + "/always-wait")
        assert len(calls) == 1


def test_client_close_interrupts_retry_wait(real_library, retry_server):
    url, calls, attempted = retry_server
    errors = []
    client = Client(real_library, retry=RetryConfig(), timeout=40)

    def request():
        try:
            client.get(url + "/always-wait")
        except RequestError as error:
            errors.append(error)

    thread = threading.Thread(target=request)
    thread.start()
    try:
        assert attempted.wait(3)
        client.close()
        thread.join(3)
        assert not thread.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], (RequestCancelled, ClientClosedError))
        assert len(calls) == 1
    finally:
        client.close()
        thread.join(3)


def test_async_retry_and_cancellation(real_library, retry_server):
    url, calls, _ = retry_server

    async def run():
        async with AsyncClient(real_library, retry=RetryConfig(backoff_factor=0)) as client:
            response = await client.get(url)
            assert response.retry_count == 1
            assert len(calls) == 2
            pending = asyncio.create_task(client.get(url + "/always-wait"))
            async def wait_attempt():
                while len(calls) < 3:
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(wait_attempt(), 3)
            await asyncio.sleep(0.05)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert len(calls) == 3
            # The cancelled backoff must leave the shared engine usable.
            assert (await client.get(url)).status_code == 200

    asyncio.run(run(), debug=True)


def test_async_retry_deadline_and_close(real_library, retry_server):
    url, calls, _ = retry_server

    async def run():
        client = AsyncClient(real_library, retry=RetryConfig(), timeout=0.15)
        try:
            with pytest.raises(RequestTimeout):
                await client.get(url + "/always-wait")
            assert len(calls) == 1
            pending = asyncio.create_task(client.get(url + "/always-wait", timeout=40))
            async def wait_attempt():
                while len(calls) < 2:
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(wait_attempt(), 3)
            await client.aclose()
            with pytest.raises((RequestCancelled, ClientClosedError)):
                await asyncio.wait_for(pending, 3)
            assert len(calls) == 2
        finally:
            await client.aclose()

    asyncio.run(run(), debug=True)


def test_transient_transport_retry_and_exhaustion(stub_path, stub, monkeypatch):
    with Client(stub_path, retry=RetryConfig(max_retries=2, backoff_factor=0)) as client:
        calls = []
        prepare = client._prepare

        def track(*args, **kwargs):
            calls.append(args)
            return prepare(*args, **kwargs)

        monkeypatch.setattr(client, "_prepare", track)
        with pytest.raises(RequestError):
            client.get("https://stub/fail")
        assert len(calls) == 3


def test_tls_errors_are_not_retried(stub_path, stub, monkeypatch):
    with Client(stub_path, retry=RetryConfig(backoff_factor=0)) as client:
        calls = []

        def certificate_error(*args, **kwargs):
            calls.append(args)
            raise RequestError("untrusted certificate", internal_code=-202)

        monkeypatch.setattr(client, "_prepare", certificate_error)
        with pytest.raises(RequestError, match="untrusted"):
            client.get("https://stub/fail")
        assert len(calls) == 1


def test_retry_after_and_backoff():
    config = RetryConfig(backoff_factor=0.5, max_delay=4)
    assert [config.delay(n) for n in (1, 2, 3, 4, 5)] == [0.5, 1, 2, 4, 4]
    assert config.delay(1, "3") == 3
    assert config.delay(1, "999") == 4
    assert config.delay(1, "invalid") == 0.5
    assert config.delay(1, "-2") == 0.5
    assert config.delay(1, format_datetime(datetime.now(timezone.utc) - timedelta(seconds=30))) == 0
    assert 2 <= config.delay(1, format_datetime(datetime.now(timezone.utc) + timedelta(seconds=4))) <= 4
    assert RetryConfig(respect_retry_after=False).delay(1, "30") == 0.5


@pytest.mark.parametrize("kwargs", [
    {"max_retries": True}, {"max_retries": -1}, {"backoff_factor": float("nan")},
    {"max_delay": -1}, {"allowed_methods": "GET"}, {"allowed_methods": ["GET\n"]},
    {"status_codes": [200]}, {"respect_retry_after": "yes"},
])
def test_invalid_retry_config(kwargs):
    with pytest.raises((ValueError, TypeError)):
        RetryConfig(**kwargs)
