import pytest

from hitcronet import requests


def test_one_shot_and_environment(stub_path, stub, monkeypatch):
    monkeypatch.setenv("HITCRONET_LIBRARY", str(stub_path))
    assert requests.get("https://stub/ok").json() == {"hello": "world"}
    assert requests.request("DELETE", "https://stub/echo").text == "DELETE"
    assert requests.head("https://stub/ok").content == b""
    assert stub.Stub_objects() == 0


def test_session_headers_and_reuse(stub_path, stub):
    count = stub.Stub_engines_started()
    with requests.Session(stub_path) as session:
        session.headers.update({"X-Test": "default"})
        assert session.get("https://stub/echo").text == "default"
        assert session.get("https://stub/echo", headers={"x-test": "override"}).text == "override"
        assert session.get("https://stub/redirect", allow_redirects=False).status_code == 302
        assert session.get("https://stub/redirect").url == "https://stub/final"
        with pytest.raises(requests.Timeout):
            session.get("https://stub/hang", timeout=0.02)
        assert stub.Stub_engines_started() == count + 1
    assert stub.Stub_objects() == 0


def test_params_and_head_default(stub_path, stub, monkeypatch):
    with requests.Session(stub_path) as session:
        calls = []
        monkeypatch.setattr(session._client, "request", lambda *args, **kwargs: calls.append((args, kwargs)))
        session.get("https://stub/ok?existing=1#fragment", params={"q": "你好 世界", "tag": ["a", None, "b"], "omit": None})
        assert calls[-1][0][1] == "https://stub/ok?existing=1&q=%E4%BD%A0%E5%A5%BD+%E4%B8%96%E7%95%8C&tag=a&tag=b#fragment"
        session.head("https://stub/ok")
        assert calls[-1][1]["follow_redirects"] is False
        session.head("https://stub/ok", allow_redirects=True)
        assert calls[-1][1]["follow_redirects"] is True
        session.post("https://stub/ok", json={"x": 1})
        assert calls[-1][1]["json"] == {"x": 1}
