"""Opt-in tests against a real Cronet library and a local HTTP server."""

import asyncio
import base64
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hitcronet import AsyncClient, Client, RequestTimeout, HTTPError, requests


def test_query_and_async_convenience(real_library, http_server):
    from hitcronet import async_get, async_post

    with Client(real_library, base_url=http_server) as client:
        response = client.get("ok?existing=1", params={"tag": ["a b", "中文"]})
        assert response.status_code == 200
        assert response.url.endswith("/ok?existing=1&tag=a+b&tag=%E4%B8%AD%E6%96%87")

    async def run():
        response = await async_get(http_server + "/ok", library_path=real_library)
        assert response.json() == {"hello": "world"}
        async with await async_post(http_server + "/upload", library_path=real_library,
                                   data=b"line one\nline two", stream=True) as response:
            lines = [line async for line in response.aiter_lines(1, decode_unicode=True)]
            assert len(lines) == 1
            assert json.loads(lines[0])["method"] == "POST"
        async with await async_get(http_server + "/large", library_path=real_library,
                                  stream=True) as response:
            pass
    asyncio.run(run(), debug=True)


@pytest.fixture
def http_server():
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            if self.path == "/slow":
                time.sleep(0.2)
            body = b'{"hello":"world"}' * (10000 if self.path == "/large" else 1)
            if self.path.startswith(("/echo", "/scope")):
                body = json.dumps({"method": self.command, "cookie": self.headers.get("Cookie", ""),
                                   "authorization": self.headers.get("Authorization", "")}).encode()
            if self.path == "/cross-redirect":
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_port}/echo")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 302 if self.path == "/redirect" else 404 if self.path == "/404" else 200
            if status == 302:
                body = b""
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", "a=1")
            self.send_header("Set-Cookie", "b=2")
            if self.path == "/set-cookies":
                self.send_header("Set-Cookie", "scoped=yes; Path=/scope")
                self.send_header("Set-Cookie", "secure=yes; Secure; Path=/")
                self.send_header("Set-Cookie", "expired=yes; Max-Age=0; Path=/")
            if status == 302:
                self.send_header("Location", "/ok")
            self.end_headers()
            if self.path == "/slow-body":
                self.wfile.flush()
                time.sleep(0.3)
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path in ("/307", "/302"):
                self.send_response(int(self.path[1:]))
                self.send_header("Location", "/upload")
                self.send_header("Set-Cookie", "redirect_cookie=yes; Path=/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps({"body": base64.b64encode(data).decode(), "method": self.command,
                               "content_type": self.headers.get("Content-Type"),
                               "cookie": self.headers.get("Cookie", "")}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        do_PUT = do_POST
        do_PATCH = do_POST

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.parametrize('stream', [False, True])
def test_real_requests_read_timeout(real_library, http_server, stream):
    with requests.Session(real_library) as session:
        session.trust_env = False
        with pytest.raises(requests.Timeout):
            with session.get(http_server + '/slow-body', stream=stream,
                             timeout=(1, 0.05)) as response:
                response.content
        assert session.get(http_server + '/ok', timeout=(1, 1)).json() == {'hello': 'world'}


def test_real_cronet(real_library, http_server):
    with Client(real_library, buffer_size=4096) as client:
        response = client.get(http_server + "/ok")
        assert response.json() == {"hello": "world"}
        assert response.get_headers("set-cookie") == ["a=1", "b=2"]
        assert client.get(http_server + "/404").status_code == 404
        assert client.get(http_server + "/redirect").url == http_server + "/ok"
        assert client.get(http_server + "/redirect", follow_redirects=False).status_code == 302
        assert client.get(http_server + "/large").content == b'{"hello":"world"}' * 10000
        with pytest.raises(RequestTimeout):
            client.get(http_server + "/slow", timeout=0.03)


def test_real_async_cronet(real_library, http_server):
    async def run():
        async with AsyncClient(real_library) as client:
            responses = await asyncio.gather(*(client.get(http_server + "/ok") for _ in range(5)))
            assert all(response.status_code == 200 for response in responses)
    asyncio.run(run())


def test_real_uploads_cookies_and_status(real_library, http_server):
    with requests.Session(real_library) as session:
        result = session.post(http_server + "/upload", json={"hello": "你好"}).json()
        assert json.loads(base64.b64decode(result["body"])) == {"hello": "你好"}
        assert result["content_type"] == "application/json"
        result = session.post(http_server + "/upload", data=[("tag", "a"), ("tag", "b")]).json()
        assert base64.b64decode(result["body"]) == b"tag=a&tag=b"
        payload = bytes(range(256)) * 8192
        file = io.BytesIO(b"prefix" + payload)
        file.seek(6)
        result = session.put(http_server + "/upload", data=file).json()
        assert base64.b64decode(result["body"]) == payload
        assert not file.closed
        result = session.post(http_server + "/upload", data={"field": "value"},
                              files={"file": ("test.bin", io.BytesIO(payload))}).json()
        multipart = base64.b64decode(result["body"])
        assert b'name="field"\r\n\r\nvalue' in multipart
        assert payload in multipart
        assert result["content_type"].startswith("multipart/form-data; boundary=")
        result = session.post(http_server + "/307", data=b"repeat").json()
        assert base64.b64decode(result["body"]) == b"repeat"
        assert "redirect_cookie=yes" in result["cookie"]
        response = session.post(http_server + "/302", data=b"discard")
        assert response.history[0].status_code == 302
        session.get(http_server + "/set-cookies")
        cookie = session.get(http_server + "/scope/echo").json()["cookie"]
        assert "scoped=yes" in cookie and "secure=yes" not in cookie and "expired=yes" not in cookie
        cookie = session.get(http_server + "/echo").json()["cookie"]
        assert "scoped=yes" not in cookie
        assert "temporary=yes" in session.get(http_server + "/echo", cookies={"temporary": "yes"}).json()["cookie"]
        assert "temporary=yes" not in session.get(http_server + "/echo").json()["cookie"]
        response = session.get(http_server + "/404")
        assert not response.ok
        with pytest.raises(HTTPError) as caught:
            response.raise_for_status()
        assert caught.value.response is response


def test_real_streaming_download(real_library, http_server, tmp_path):
    expected = b'{"hello":"world"}' * 10000
    with Client(real_library, buffer_size=1024) as client:
        with client.get(http_server + "/large", stream=True) as response:
            assert response._stream._chunks == []
            parts = list(response.iter_content(333))
            assert max(map(len, parts)) <= 333
            assert b"".join(parts) == expected
        with client.get(http_server + "/large", stream=True) as response:
            assert response.content == expected
        with client.get(http_server + "/large", stream=True) as response:
            assert next(response.iter_content())
        assert client.get(http_server + "/ok").status_code == 200
        path = tmp_path / "download.bin"
        client.download(http_server + "/large", path)
        assert path.read_bytes() == expected
        response = client.get(http_server + "/large", stream=True, timeout=0.03)
        time.sleep(0.05)
        with pytest.raises(RequestTimeout):
            list(response.iter_content())
    with requests.get(http_server + "/large", stream=True, library_path=real_library) as response:
        assert response.content == expected


def test_real_async_upload_and_stream(real_library, http_server, tmp_path):
    async def run():
        async with AsyncClient(real_library, buffer_size=1024) as client:
            responses = await asyncio.gather(*(client.post(http_server + "/upload", json={"i": i}) for i in range(5)))
            assert [json.loads(base64.b64decode(r.json()["body"])) for r in responses] == [{"i": i} for i in range(5)]
            response = await client.get(http_server + "/large", stream=True)
            parts = [part async for part in response.aiter_content(333)]
            assert b"".join(parts) == b'{"hello":"world"}' * 10000
            response = await client.post(http_server + "/307", data=b"async")
            assert base64.b64decode(response.json()["body"]) == b"async"
            response = await client.get(http_server + "/ok", stream=True)
            assert await response.aread() == b'{"hello":"world"}'
            await client.download(http_server + "/large", tmp_path / "async.bin")
            assert (tmp_path / "async.bin").read_bytes() == b'{"hello":"world"}' * 10000
    asyncio.run(run(), debug=True)


def test_real_cross_host_redirect_strips_credentials(real_library, http_server):
    with Client(real_library, headers={"Authorization": "Bearer secret", "Cookie": "manual=secret"},
                cookies={"stored": "secret"}) as client:
        response = client.get(http_server + "/cross-redirect", cookies={"temporary": "secret"})
        assert response.json()["cookie"] == ""
        assert response.json()["authorization"] == ""


@pytest.fixture
def compatibility_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            authorization = self.headers.get("Authorization", "")
            if self.path == "/digest" and not authorization.startswith("Digest "):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Digest realm="test", nonce="abc", qop="auth"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps(dict(self.headers)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if self.path == "/set":
                self.send_header("Set-Cookie", "persisted=yes; Path=/")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join()


def test_requests_auth_cookies_and_fallback(real_library, compatibility_server):
    from requests.auth import HTTPDigestAuth
    with requests.Session(real_library, proxy="DIRECT") as session:
        result = session.get(compatibility_server + "/digest", auth=HTTPDigestAuth("user", "password"))
        assert result.json()["Authorization"].startswith("Digest ")
        assert [r.status_code for r in result.history] == [401]
        result = session.get(compatibility_server + "/basic", auth=("user", "password"))
        assert result.json()["Authorization"] == "Basic dXNlcjpwYXNzd29yZA=="
        session.get(compatibility_server + "/set")
        assert "persisted=yes" in session.get(compatibility_server + "/echo").json()["Cookie"]
        session.cookies.clear()
        assert "Cookie" not in session.get(compatibility_server + "/echo").json()
        result = session.get(compatibility_server + "/echo", timeout=(2, 3))
        assert result.status_code == 200
        assert isinstance(result, requests.Response)
