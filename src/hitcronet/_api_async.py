"""One-shot async requests with explicit ownership of streaming engines."""

from .client import AsyncClient


_CLIENT_OPTIONS = {
    "library_path", "headers", "user_agent", "accept_language", "enable_quic",
    "enable_http2", "enable_brotli", "buffer_size", "proxy", "verify", "tls",
    "ja3", "ja4", "fingerprint", "profile", "http2", "base_url", "random",
}


async def async_request(method, url, **kwargs):
    """Use AsyncClient for a single request; close streaming responses explicitly.

    Reuse AsyncClient when issuing multiple requests to share connections.
    """
    options = {key: kwargs.pop(key) for key in tuple(kwargs) if key in _CLIENT_OPTIONS}
    client = AsyncClient(**options)
    try:
        response = await client.request(method, url, **kwargs)
        if kwargs.get("stream"):
            response._close_callback = client._core.close
        else:
            await client.aclose()
        return response
    except BaseException:
        await client.aclose()
        raise


async def async_get(url, **kwargs):
    return await async_request("GET", url, **kwargs)


async def async_head(url, **kwargs):
    return await async_request("HEAD", url, **kwargs)


async def async_post(url, data=None, json=None, **kwargs):
    return await async_request("POST", url, data=data, json=json, **kwargs)


async def async_put(url, data=None, **kwargs):
    return await async_request("PUT", url, data=data, **kwargs)


async def async_patch(url, data=None, **kwargs):
    return await async_request("PATCH", url, data=data, **kwargs)


async def async_delete(url, **kwargs):
    return await async_request("DELETE", url, **kwargs)


async def async_options(url, **kwargs):
    return await async_request("OPTIONS", url, **kwargs)
