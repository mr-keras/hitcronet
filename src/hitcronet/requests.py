"""Requests-style synchronous API backed by Cronet.

Sessions reuse an engine and persist cookies using the standard CookieJar.
"""

from collections.abc import Mapping
from urllib.parse import urlencode, urlsplit, urlunsplit

from .client import Client, _DEFAULT, _headers
from .exceptions import RequestError as RequestException, RequestTimeout as Timeout
from .exceptions import HTTPError


def _query_url(url, params):
    if params is None:
        return url
    if isinstance(params, bytes):
        query = params.decode("ascii")
    elif isinstance(params, str):
        query = params
    else:
        pairs = params.items() if isinstance(params, Mapping) else params
        cleaned = []
        for key, value in pairs:
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                value = [item for item in value if item is not None]
            cleaned.append((key, value))
        query = urlencode(cleaned, doseq=True)
    parts = urlsplit(url)
    return urlunsplit(parts._replace(query="&".join(p for p in (parts.query, query) if p)))


class Session:
    """Reuse a Cronet engine; headers can be changed with session.headers.update()."""

    def __init__(self, library_path=None, *, headers=None, **client_options):
        self.headers = dict(_headers(headers))
        self._client = Client(library_path, **client_options)
        self.cookies = self._client.cookies

    def request(self, method, url, *, params=None, headers=None, timeout=_DEFAULT,
                allow_redirects=True, data=None, json=None, files=None, cookies=None,
                stream=False):
        defaults = _headers(self.headers)
        overrides = _headers(headers)
        names = {name.lower() for name, _ in overrides}
        merged = [pair for pair in defaults if pair[0].lower() not in names]
        merged.extend(overrides)
        return self._client.request(
            method, _query_url(url, params), headers=merged, timeout=timeout,
            follow_redirects=allow_redirects, data=data, json=json, files=files,
            cookies=cookies, stream=stream)

    def get(self, url, params=None, **kwargs):
        return self.request("GET", url, params=params, **kwargs)

    def head(self, url, **kwargs):
        kwargs.setdefault("allow_redirects", False)
        return self.request("HEAD", url, **kwargs)

    def post(self, url, data=None, json=None, **kwargs):
        return self.request("POST", url, data=data, json=json, **kwargs)

    def put(self, url, data=None, **kwargs):
        return self.request("PUT", url, data=data, **kwargs)

    def patch(self, url, data=None, **kwargs):
        return self.request("PATCH", url, data=data, **kwargs)

    def delete(self, url, **kwargs):
        return self.request("DELETE", url, **kwargs)

    def options(self, url, **kwargs):
        return self.request("OPTIONS", url, **kwargs)

    def websocket(self, url, **kwargs):
        return self._client.websocket(url, **kwargs)

    def close(self):
        self._client.close()

    def __enter__(self):
        self._client.__enter__()
        return self

    def __exit__(self, *_exc):
        self.close()


def request(method, url, *, library_path=None, **kwargs):
    """Send one request and close its engine. Use Session for repeated calls."""
    client_options = {key: kwargs.pop(key) for key in ("proxy", "verify", "tls", "ja3", "ja4", "fingerprint", "profile", "user_agent") if key in kwargs}
    session = Session(library_path, **client_options)
    try:
        response = session.request(method, url, **kwargs)
        if kwargs.get("stream"):
            response._close_callback = session.close
        else:
            session.close()
        return response
    except BaseException:
        session.close()
        raise


def get(url, params=None, **kwargs):
    return request("GET", url, params=params, **kwargs)


def head(url, **kwargs):
    kwargs.setdefault("allow_redirects", False)
    return request("HEAD", url, **kwargs)


def post(url, data=None, json=None, **kwargs):
    return request("POST", url, data=data, json=json, **kwargs)


def put(url, data=None, **kwargs):
    return request("PUT", url, data=data, **kwargs)


def patch(url, data=None, **kwargs):
    return request("PATCH", url, data=data, **kwargs)


def delete(url, **kwargs):
    return request("DELETE", url, **kwargs)


def options(url, **kwargs):
    return request("OPTIONS", url, **kwargs)


__all__ = ["Session", "request", "get", "head", "post", "put", "patch", "delete", "options",
           "RequestException", "Timeout", "HTTPError"]
