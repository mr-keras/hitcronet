import json

import pytest

from hitcronet import Response


def test_headers_keep_duplicates_and_order():
    response = Response("https://test", 200, [("Set-Cookie", "a=1"), ("set-cookie", "b=2")])
    assert response.headers == (("Set-Cookie", "a=1"), ("set-cookie", "b=2"))
    assert response.get_header("SET-cookie") == "a=1"
    assert response.get_headers("SET-cookie") == ["a=1", "b=2"]
    assert response.get_header("missing", "default") == "default"
    assert response.get_headers("missing") == []


def test_encoding_detection_and_override():
    response = Response("https://test", 200, (("Content-Type", 'text/plain; charset="gb18030"'),),
                        "浣犲ソ".encode("gb18030"))
    assert response.text == "浣犲ソ"
    response.content = b"\xe9"
    response.encoding = "latin-1"
    assert response.text == "é"
    response.encoding = "nonexistent-encoding"
    assert response.text == "�"


def test_json_bom_and_errors():
    response = Response("https://test", 200, content='{"a":1}'.encode("utf-16"))
    assert response.json() == {"a": 1}
    response.content = b"bad json"
    with pytest.raises(json.JSONDecodeError):
        response.json()
