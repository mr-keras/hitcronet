import asyncio
import io
import time

import pytest

from hitcronet import AsyncClient, Client, HTTPError, RequestError, RequestTimeout, TLSConfig, requests
from hitcronet._cookies import Cookies
from hitcronet.response import Response


def test_upload_callback_bytes_and_files(stub_path, stub):
    with Client(stub_path, buffer_size=3) as client:
        payload = bytes(range(256)) * 8
        assert client.post("https://stub/upload", data=payload).content == payload
        assert client.post("https://stub/upload", json={"hello": "world"}).json() == {"hello": "world"}
        assert client.post("https://stub/upload", data={"tag": ["a", "b"]}).content == b"tag=a&tag=b"
        source = io.BytesIO(b"prefix-data")
        source.seek(7)
        assert client.put("https://stub/upload", data=source).content == b"data"
        assert not source.closed
        assert client.post("https://stub/upload", data=b"").content == b""
        with pytest.raises(ValueError, match="combined"):
            client.post("https://stub/upload", data=b"x", json={})
        with pytest.raises(RequestError):
            client.post("https://stub/upload", data=io.StringIO("text"))


def test_stream_ownership_and_timeout(stub_path, stub):
    with Client(stub_path, buffer_size=2) as client:
        with client.get("https://stub/ok", stream=True) as response:
            assert b"".join(response.iter_content(1)) == b'{"hello":"world"}'
            with pytest.raises(RuntimeError, match="consumed"):
                list(response.iter_content())
        with client.get("https://stub/ok", stream=True) as response:
            assert response.json() == {"hello": "world"}
        response = client.get("https://stub/ok", stream=True, timeout=0.02)
        time.sleep(0.04)
        with pytest.raises(RequestTimeout):
            list(response.iter_content())
    with requests.get("https://stub/ok", library_path=stub_path, stream=True) as response:
        assert response.content == b'{"hello":"world"}'


def test_status_error(stub_path, stub):
    response = requests.get("https://stub/404", library_path=stub_path)
    assert not response.ok
    with pytest.raises(HTTPError) as caught:
        response.raise_for_status()
    assert caught.value.response is response


def test_cookie_domain_path_and_overrides():
    cookies = Cookies({"initial": "yes"})
    assert cookies.header("https://example.com/") == "initial=yes"
    assert cookies.header("https://other.test/") == ""
    assert cookies.header("https://sub.example.com/") == ""
    cookies.extract(Response("https://example.com/a", 200, headers=(
        ("Set-Cookie", "scoped=yes; Path=/a"), ("Set-Cookie", "secret=yes; Secure; Path=/"),
        ("Set-Cookie", "foreign=yes; Domain=other.test; Path=/"))))
    assert "secret=yes" not in cookies.header("http://example.com/")
    assert "scoped=yes" not in cookies.header("https://example.com/ab")
    assert "scoped=yes" in cookies.header("https://example.com/a/b")
    assert "foreign=yes" not in cookies.header("https://other.test/")
    assert "initial=no" in cookies.header("https://example.com/", {"initial": "no"})
    assert "initial=yes" in cookies.header("https://example.com/")


def test_async_upload_and_cancel_stream(stub_path, stub):
    async def run():
        async with AsyncClient(stub_path, buffer_size=2) as client:
            response = await client.post("https://stub/upload", data=b"async")
            assert response.content == b"async"
            response = await client.get("https://stub/ok", stream=True)
            assert await response.aread() == b'{"hello":"world"}'
            response = await client.get("https://stub/ok", stream=True)
            await response.aclose()
        assert not client._core._requests
    asyncio.run(run(), debug=True)


def test_tls_options_reject_unsupported():
    with pytest.raises(ValueError, match="TLS 1.3"):
        TLSConfig(cipher_suites=("TLS_AES_128_GCM_SHA256",)).options()
    with pytest.raises(ValueError, match="curve"):
        TLSConfig(curves=("unknown",)).options()
