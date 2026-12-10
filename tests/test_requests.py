import io

import pytest
import requests as upstream
from urllib3.util import Retry

from hitcronet import requests


def test_one_shot_and_environment(stub_path, stub, monkeypatch):
    monkeypatch.setenv("HITCRONET_LIBRARY", str(stub_path))
    assert requests.get("https://stub/ok").json() == {"hello": "world"}
    assert requests.head("https://stub/ok").content == b""
    assert stub.Stub_objects() == 0


def test_session_headers_and_reuse(stub_path, stub):
    count = stub.Stub_engines_started()
    with requests.Session(stub_path) as session:
        session.trust_env = False
        session.headers.clear()  # The stub echoes its first header.
        session.headers.update({"X-Test": "default"})
        assert session.get("https://stub/echo").text == "default"
        assert session.get("https://stub/echo", headers={"x-test": "override"}).text == "override"
        assert session.get("https://stub/redirect", allow_redirects=False).status_code == 302
        response = session.get("https://stub/redirect")
        assert response.url == "https://stub/final"
        assert [r.status_code for r in response.history] == [302]
        with pytest.raises(requests.Timeout):
            session.get("https://stub/hang", timeout=0.02)
        assert stub.Stub_engines_started() == count + 1
    assert stub.Stub_objects() == 0


def test_prepared_request_and_hooks(stub_path, stub):
    with requests.Session(stub_path) as session:
        session.trust_env = False
        session.params = {"default": "yes"}
        session.auth = ("user", "pass")
        calls = []
        session.hooks["response"].append(lambda r, **kw: calls.append(r))
        prepared = session.prepare_request(requests.Request(
            "POST", "https://stub/upload?existing=1#fragment",
            params={"q": "你好 世界", "tag": ["a", None, "b"], "omit": None},
            json={"x": 1}))
        assert prepared.url == "https://stub/upload?existing=1&default=yes&q=%E4%BD%A0%E5%A5%BD+%E4%B8%96%E7%95%8C&tag=a&tag=b#fragment"
        assert prepared.headers["Authorization"] == "Basic dXNlcjpwYXNz"
        response = session.send(prepared)
        assert response.json() == {"x": 1}
        assert calls == [response]
        assert response.request is prepared
        assert isinstance(response, upstream.Response)
        assert response.headers["content-type"].startswith("application/json")
        assert response.cookies.get_dict() == {"a": "1", "b": "2"}
        assert session.cookies.get_dict() == {"a": "1", "b": "2"}
        assert response.get_headers("Set-Cookie") == ["a=1", "b=2"]


def test_upload_forms_generators_and_files(stub_path, stub):
    with requests.Session(stub_path) as session:
        session.trust_env = False
        assert session.post("https://stub/upload", data=(x for x in [b"a", b"b"])).content == b"ab"
        assert session.post("https://stub/upload", data={"x": [1, 2]}).content == b"x=1&x=2"
        response = session.post("https://stub/upload", files={
            "file": ("a.txt", io.BytesIO(b"hello"), "text/plain", {"X-Part": "yes"})})
        assert b"X-Part: yes\r\n" in response.content
        assert b"hello" in response.content
        response = session.get("https://stub/ok", stream=True)
        assert list(response.iter_lines(decode_unicode=True)) == ['{"hello":"world"}']


def test_retry_and_errors(stub_path, stub, monkeypatch):
    with requests.Session(stub_path) as session:
        session.trust_env = False
        adapter = requests.HTTPAdapter(library_path=stub_path,
            max_retries=Retry(total=2, status_forcelist=[404], backoff_factor=0))
        session.mount("https://", adapter)
        client = adapter._client_for(None, True)
        original = client.request
        calls = []
        def send(*args, **kw):
            calls.append(args)
            return original(*args, **kw)
        monkeypatch.setattr(client, "request", send)
        with pytest.raises(requests.exceptions.RetryError):
            session.get("https://stub/404")
        assert len(calls) == 3
        calls.clear()
        with pytest.raises(requests.ConnectionError):
            session.get("https://stub/fail")
        assert len(calls) == 3
        adapter.max_retries = Retry(total=0, raise_on_status=False, status_forcelist=[404])
        assert session.get("https://stub/404").status_code == 404
        session.max_redirects = 1
        with pytest.raises(requests.TooManyRedirects):
            session.get("https://stub/redirect-loop")
        with pytest.raises(requests.exceptions.MissingSchema):
            session.get("invalid")


def test_public_modules_and_custom_adapter():
    from hitcronet.requests.adapters import HTTPAdapter
    from hitcronet.requests.sessions import Session
    from hitcronet.requests.auth import HTTPDigestAuth
    assert HTTPAdapter is requests.HTTPAdapter
    assert Session is requests.Session
    assert HTTPDigestAuth is upstream.auth.HTTPDigestAuth
    assert upstream.adapters.HTTPAdapter is not HTTPAdapter
    class Adapter(upstream.adapters.BaseAdapter):
        def send(self, request, **kwargs):
            response = upstream.Response()
            response.status_code = 200
            response._content = b"custom"
            return response
        def close(self):
            pass
    with Session() as session:
        session.mount("custom://", Adapter())
        assert session.get("custom://host").text == "custom"


def test_fallback_selection(stub_path, monkeypatch):
    calls = []
    def send(self, request, **kwargs):
        calls.append(kwargs)
        response = upstream.Response()
        response.status_code = 200
        response._content = b"fallback"
        return response
    monkeypatch.setattr(upstream.adapters.HTTPAdapter, "send", send)
    with requests.Session(stub_path) as session:
        session.trust_env = False
        assert session.get("https://stub/ok", timeout=(1, 2)).json() == {"hello": "world"}
        session.get("https://stub/ok", verify="ca.pem")
        session.get("https://stub/ok", cert=("cert.pem", "key.pem"))
        assert len(calls) == 2
        assert session._cronet_adapter._clients
    with requests.Session(profile="chrome158") as session:
        session.trust_env = False
        with pytest.raises(requests.exceptions.InvalidSchema, match="fingerprint"):
            session.get("https://stub/ok", verify="ca.pem")


def test_pickled_session(stub_path, stub):
    import pickle
    with requests.Session(stub_path, timeout=2) as original:
        original.trust_env = False
        original.headers["X-Test"] = "persisted"
        with pickle.loads(pickle.dumps(original)) as restored:
            assert restored.get("https://stub/ok").json() == {"hello": "world"}
            assert restored.headers["X-Test"] == "persisted"
            assert restored._default_timeout == 2


def test_environment_proxies(stub_path, monkeypatch):
    observed = []
    def send(self, request, **kwargs):
        observed.append(kwargs)
        response = upstream.Response()
        response.status_code = 200
        response._content = b"ok"
        return response
    monkeypatch.setattr(requests.HTTPAdapter, "send", send)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("NO_PROXY", "")
    with requests.Session(stub_path) as session:
        session.get("https://example.test/")
        assert observed[-1]["proxies"]["https"] == "http://127.0.0.1:8888"
        session.trust_env = False
        session.get("https://example.test/")
        assert not observed[-1]["proxies"]


def test_stream_failure_and_raw_read(stub_path, stub):
    with requests.Session(stub_path) as session:
        session.trust_env = False
        with session.get("https://stub/ok", stream=True) as response:
            buffer = bytearray(4)
            assert response.raw.readinto(buffer) == 4
            assert bytes(buffer) == b'{"he'
            assert response.raw.read() == b'llo":"world"}'
            assert response.raw.tell() == 17
        with session.get("https://stub/read-fail", stream=True) as response:
            with pytest.raises(requests.ConnectionError):
                response.content
        response = session.get("https://stub/404")
        with pytest.raises(upstream.HTTPError):
            response.raise_for_status()


def test_prepared_upload_preserves_headers(stub_path, stub, monkeypatch):
    with requests.Session(stub_path) as session:
        session.trust_env = False
        client = session._cronet_adapter._client_for(None, True)
        original = client._prepare
        observed = []
        def prepare(*args, **kwargs):
            observed.append(dict(args[2]))
            return original(*args, **kwargs)
        monkeypatch.setattr(client, "_prepare", prepare)
        assert session.post("https://stub/upload", data=b"raw").content == b"raw"
        assert not any(key.lower() == "content-type" for key in observed[-1])
        assert session.post("https://stub/upload", data=io.StringIO("text")).content == b"text"


def test_large_generator_stream_ownership(stub_path, stub):
    payload = b"x" * (2 * 1024 * 1024)
    with requests.Session(stub_path) as session:
        session.trust_env = False
        with session.post("https://stub/upload", data=iter([payload]), stream=True) as response:
            assert response.content == payload
        # Requests permits positional request options as well as keywords.
        assert session.request("POST", "https://stub/upload", None, b"positional").content == b"positional"


def test_native_phase_timeouts_and_top_level_api(stub_path, stub):
    import time
    import hitcronet
    with hitcronet.session(stub_path) as session:
        session.trust_env = False
        with pytest.raises(requests.Timeout):
            session.get('https://stub/hang', timeout=(0.02, 1))
        with session.get('https://stub/read-hang', stream=True, timeout=(1, 0.02)) as response:
            with pytest.raises(requests.Timeout):
                response.content
        with session.get('https://stub/ok', stream=True, timeout=(1, 0.02)) as response:
            time.sleep(0.04)
            assert response.json() == {'hello': 'world'}
    assert hitcronet.get('https://stub/ok', library_path=stub_path).status_code == 200
