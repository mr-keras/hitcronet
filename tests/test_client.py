import asyncio
import gc
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor

import pytest

from hitcronet import (
    AsyncClient, Client, ClientClosedError, InitializationError, RequestCancelled,
    RequestError, RequestTimeout, TooManyRedirects,
)


def test_get_reuses_engine_and_releases_everything(stub_path, stub):
    count = stub.Stub_engines_started()
    with Client(stub_path, buffer_size=3) as client:
        for _ in range(5):
            response = client.get("https://stub/ok")
            assert response.json() == {"hello": "world"}
            assert response.get_headers("set-cookie") == ["a=1", "b=2"]
            assert response.status_code == 200
            assert response.protocol == "h2"
        assert stub.Stub_engines_started() == count + 1
    assert client.is_closed
    client.close()
    with pytest.raises(ClientClosedError):
        client.get("https://stub/ok")


def test_headers_and_methods(stub_path, stub):
    with Client(stub_path, headers={"X-Test": "default"}) as client:
        assert client.get("https://stub/echo").text == "default"
        assert client.get("https://stub/echo", headers=[("x-test", "override")]).text == "override"
        assert client.head("https://stub/ok").content == b""
    with Client(stub_path) as client:
        assert client.request("delete", "https://stub/echo").text == "DELETE"


@pytest.mark.parametrize("path,status,body", [("empty", 200, b""), ("404", 404, b'{"hello":"world"}')])
def test_http_responses(stub_path, stub, path, status, body):
    with Client(stub_path) as client:
        response = client.get("https://stub/" + path)
        assert response.status_code == status
        assert response.content == body


def test_redirects(stub_path, stub):
    with Client(stub_path) as client:
        assert client.get("https://stub/redirect").url == "https://stub/final"
        response = client.get("https://stub/redirect", follow_redirects=False)
        assert response.status_code == 302
        assert response.content == b""
        with pytest.raises(TooManyRedirects):
            client.get("https://stub/redirect-loop", max_redirects=2)
        assert client.get("https://stub/ok").status_code == 200


@pytest.mark.parametrize("path,code", [("init-error", -100), ("start-error", -200),
                                       ("fail", 7), ("read-fail", 7)])
def test_request_errors_are_cleaned(stub_path, stub, path, code):
    with Client(stub_path) as client:
        with pytest.raises(RequestError) as caught:
            client.get("https://stub/" + path)
        assert caught.value.code == code
        assert caught.value.url == "https://stub/" + path
        if code == 7:
            assert caught.value.internal_code == -102


def test_timeout_and_native_timeout(stub_path, stub):
    with Client(stub_path, timeout=0.03) as client:
        with pytest.raises(RequestTimeout):
            client.get("https://stub/hang")
        with pytest.raises(RequestTimeout) as caught:
            client.get("https://stub/fail-timeout")
        assert caught.value.code == 4
        assert client.get("https://stub/ok", timeout=None).status_code == 200


def test_close_cancels_pending_requests(stub_path, stub):
    client = Client(stub_path, timeout=None)
    pending = client._prepare("GET", "https://stub/hang", None, None, None, None)
    client.close()
    with pytest.raises(RequestCancelled):
        pending.future.result(timeout=2)
    assert not client._core._requests


def test_concurrent_requests_and_close(stub_path, stub):
    client = Client(stub_path, buffer_size=2)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: client.get("https://stub/ok").status_code, range(40)))
        assert results == [200] * 40
        list(pool.map(lambda _: client.close(), range(8)))


def test_callbacks_survive_gc(stub_path, stub):
    with Client(stub_path, timeout=None) as client:
        pending = client._prepare("GET", "https://stub/hang", None, None, None, None)
        client._core.executor.submit(lambda: None).result(timeout=2)
        gc.collect()
        pending.cancel()
        with pytest.raises(RequestCancelled):
            pending.future.result(timeout=2)


def test_initialization_errors(stub_path, stub):
    stub.Stub_fail_start()
    with pytest.raises(InitializationError, match="Engine_StartWithParams"):
        Client(stub_path)
    stub.Stub_fail_allocation()
    with pytest.raises(InitializationError, match="allocate"):
        Client(stub_path)


def test_failed_shutdown_can_be_retried(stub_path, stub):
    client = Client(stub_path)
    stub.Stub_fail_shutdown()
    with pytest.raises(InitializationError, match="Engine_Shutdown"):
        client.close()
    assert client.is_closed
    client.close()


def test_request_allocation_failure(stub_path, stub):
    with Client(stub_path) as client:
        stub.Stub_fail_allocation()
        with pytest.raises(RequestError, match="returned NULL"):
            client.get("https://stub/ok")
        assert client.get("https://stub/ok").status_code == 200


def test_callback_failure_is_reported_and_cleaned(stub_path, stub, monkeypatch):
    from hitcronet._request import Request

    def fail(self, info):
        raise ValueError("response conversion failed")

    with Client(stub_path) as client:
        monkeypatch.setattr(Request, "_response", fail)
        with pytest.raises(RequestError, match="response conversion failed") as caught:
            client.get("https://stub/ok")
        assert isinstance(caught.value.__cause__, ValueError)


def test_cancel_while_buffer_is_owned_by_cronet(stub_path, stub):
    with Client(stub_path, timeout=None) as client:
        original = client._core.native.UrlRequest_Read
        read_called = threading.Event()
        def read(request, buffer):
            result = original(request, buffer)
            read_called.set()
            # Queue cancellation immediately after the pending read callback.
            pending.cancel()
            return result
        # Pause the worker until the test has the Request instance.
        release = threading.Event()
        client._core.executor.submit(lambda: release.wait(3))
        pending = client._prepare("GET", "https://stub/ok", None, None, None, None)
        client._core.native.UrlRequest_Read = read
        release.set()
        with pytest.raises(RequestCancelled):
            pending.future.result(timeout=3)
        assert read_called.is_set()


def test_deadline_includes_time_in_executor_queue(stub_path, stub):
    with Client(stub_path) as client:
        release = threading.Event()
        client._core.executor.submit(lambda: release.wait(3))
        pending = client._prepare("GET", "https://stub/ok", None, 0.01, None, None)
        # The timer enqueues cancel after _start; _start must check its deadline.
        assert pending._timer.finished.wait(2)
        release.set()
        with pytest.raises(RequestTimeout):
            pending.future.result(timeout=3)


def test_idle_executor_does_not_retain_last_request(stub_path, stub):
    with Client(stub_path, timeout=None) as client:
        pending = client._prepare("GET", "https://stub/ok", None, None, None, None)
        assert pending.future.result(timeout=3).status_code == 200
        reference = weakref.ref(pending)
        del pending
        deadline = time.monotonic() + 1
        while reference() is not None and time.monotonic() < deadline:
            gc.collect()
            time.sleep(0.01)
        assert reference() is None


@pytest.mark.parametrize("kwargs", [{"timeout": 0}, {"timeout": -1}, {"timeout": float("inf")},
                                   {"timeout": float("nan")}, {"buffer_size": 0}, {"max_redirects": -1}])
def test_invalid_client_options(stub_path, stub, kwargs):
    with pytest.raises(ValueError):
        Client(stub_path, **kwargs)


@pytest.mark.parametrize("url,kwargs", [
    ("file:///tmp/test", {}), ("https://stub/\x00", {}), ("https://stub/ bad", {}),
    ("https://stub/ok", {"headers": {"Bad\nName": "x"}}),
    ("https://stub/ok", {"headers": {"X-Test": "a\r\nb"}}),
    ("https://stub/ok", {"timeout": -1}),
])
def test_invalid_request_options(stub_path, stub, url, kwargs):
    with Client(stub_path) as client:
        with pytest.raises(ValueError):
            client.get(url, **kwargs)


def test_async_concurrency_and_cancellation(stub_path, stub):
    async def run():
        async with AsyncClient(stub_path, buffer_size=2) as client:
            responses = await asyncio.gather(*(client.get("https://stub/ok") for _ in range(30)))
            assert all(r.json() == {"hello": "world"} for r in responses)
            task = asyncio.create_task(client.get("https://stub/hang", timeout=None))
            await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with pytest.raises(RequestTimeout):
                await client.get("https://stub/hang", timeout=0.02)
        await client.close()
        with pytest.raises(ClientClosedError):
            await client.get("https://stub/ok")
    asyncio.run(run(), debug=True)


def test_async_close_cancels_requests(stub_path, stub):
    async def run():
        client = AsyncClient(stub_path, timeout=None)
        task = asyncio.create_task(client.get("https://stub/hang"))
        await asyncio.sleep(0.01)
        await client.aclose()
        with pytest.raises(RequestCancelled):
            await task
    asyncio.run(run(), debug=True)


def test_close_does_not_block_event_loop(stub_path, stub):
    async def run():
        client = AsyncClient(stub_path)
        entered = threading.Event()
        release = threading.Event()
        def block():
            entered.set()
            assert release.wait(3)
        client._core.executor.submit(block)
        assert await asyncio.to_thread(entered.wait, 2)
        close = asyncio.create_task(client.aclose())
        await asyncio.sleep(0.01)
        release.set()
        await asyncio.wait_for(close, 3)
    asyncio.run(run(), debug=True)
