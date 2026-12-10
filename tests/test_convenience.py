import asyncio

import pytest

from hitcronet import AsyncClient, Client, Response, async_get, async_post


def test_query_params_and_base_url(stub_path, stub):
    with Client(stub_path, base_url="https://stub/api") as client:
        response = client.get("../ok?existing=1#fragment", params=[
            ("tag", ["a b", "中文"]), ("tag", "c"), ("skip", None), ("zero", 0),
        ])
        assert response.url == "https://stub/ok?existing=1&tag=a+b&tag=%E4%B8%AD%E6%96%87&tag=c&zero=0#fragment"
        assert client.get("/ok", params="raw=%2F").url == "https://stub/ok?raw=%2F"
        assert client.get("https://stub/ok").status_code == 200
    with pytest.raises(ValueError, match="base_url"):
        Client(stub_path, base_url="https://stub/?token=secret")


def test_line_decoding_boundaries():
    response = Response("https://test", 200, content="你\r\n\n好\n末".encode())
    assert list(response.iter_lines(1, decode_unicode=True)) == ["你", "", "好", "末"]
    assert list(response.iter_lines(1)) == ["你".encode(), b"", "好".encode(), "末".encode()]
    response.content = "你<END><END>好<END>".encode()
    assert list(response.iter_lines(1, True, "<END>")) == ["你", "", "好"]
    with pytest.raises(ValueError, match="delimiter"):
        list(response.iter_lines(delimiter=b""))


def test_async_helpers_own_engine_and_handle_failure(stub_path, stub):
    async def run():
        assert (await async_get("https://stub/ok", library_path=stub_path)).status_code == 200
        async with await async_post("https://stub/upload", library_path=stub_path,
                                   data="你\r\n好\n".encode(), stream=True, buffer_size=1) as response:
            assert [line async for line in response.aiter_lines(1, True)] == ["你", "好"]
        assert response._close_callback is None
        async with await async_get("https://stub/ok", library_path=stub_path, stream=True) as response:
            pass  # Early close must release the request and its engine.
        with pytest.raises(ValueError):
            await async_get("ftp://stub/ok", library_path=stub_path)
        async with AsyncClient(stub_path, base_url="https://stub/api/") as client:
            response = await client.get("../ok", params={"page": [1, 2]})
            assert response.url == "https://stub/ok?page=1&page=2"
    asyncio.run(run(), debug=True)


def test_async_lines_early_close(stub_path, stub):
    async def run():
        response = await async_post("https://stub/upload", library_path=stub_path,
                                    data=b"one\ntwo\n", stream=True, buffer_size=2)
        lines = response.aiter_lines(1)
        assert await lines.__anext__() == b"one"
        await lines.aclose()
        assert response._stream.future.done()
        assert response._close_callback is None
    asyncio.run(run(), debug=True)
