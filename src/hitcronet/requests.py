"""Requests API with a Cronet transport and Requests' own compatibility layer.

Transport options unavailable in the native ABI use the standard HTTPAdapter.
See README.md for the transport selection rules.
"""

import io
import sys
import tempfile
import threading
import types
from email.message import Message
from types import SimpleNamespace

import requests as _requests
from requests import *  # noqa: F401,F403 - preserve Requests' public exports
from requests import adapters, api, auth, compat, cookies, exceptions, hooks, models, packages, sessions, status_codes, structures, utils
from requests.adapters import HTTPAdapter as _HTTPAdapter
from requests.exceptions import ConnectionError, ReadTimeout, RequestException, RetryError, Timeout
from requests.utils import select_proxy
from urllib3.exceptions import MaxRetryError, ProtocolError, ReadTimeoutError
from urllib3.response import HTTPResponse
from urllib3.util import Timeout as UrllibTimeout

from ._body import Body
from ._timeouts import PhaseTimeout
from .client import Client, _DEFAULT
from .exceptions import (HTTPError as NativeHTTPError, InitializationError,
                         RequestError as NativeError, RequestTimeout as NativeTimeout)

_ENGINE_OPTIONS = {
    "http2", "timeout", "user_agent", "accept_language", "enable_quic", "enable_http2",
    "enable_brotli", "buffer_size", "tls", "ja3", "ja4", "fingerprint", "profile", "random",
}
_FINGERPRINT_OPTIONS = {"tls", "ja3", "ja4", "fingerprint", "profile", "http2"}


def _transport_error(error, request=None):
    cls = ReadTimeout if isinstance(error, NativeTimeout) else ConnectionError
    if error.internal_code is not None and -299 <= error.internal_code <= -200:
        cls = _requests.exceptions.SSLError
    result = cls(str(error), request=request)
    result.__cause__ = error
    return result


class _NoCookies:
    # Cookie ownership belongs entirely to Requests' preparation/send pipeline.
    def header(self, url, overrides=None):
        return ""

    def extract(self, response):
        pass


class _Raw(io.RawIOBase):
    """Expose Cronet's already-decoded stream using urllib3's response protocol."""

    def __init__(self, response, request):
        super().__init__()
        self.response = response
        self.request = request
        self.status = response.status_code
        self.reason = response.reason
        self.headers = HTTPResponse(headers=response.headers).headers
        location = getattr(response, "_redirect_url", None)
        if location and "Location" not in self.headers:
            self.headers.add("Location", location)
        message = Message()
        for key, value in response.headers:
            message[key] = value
        self._original_response = SimpleNamespace(msg=message)
        self._iterator = response.iter_content(65536)
        self._pending = b""
        self._eof = False
        self._on_close = None
        self._bytes_read = 0

    def readable(self):
        return True

    def read(self, amt=None, decode_content=None, cache_content=False):
        if amt is not None and amt < 0:
            amt = None
        if amt == 0 or self.closed:
            return b""
        try:
            while not self._eof and (amt is None or len(self._pending) < amt):
                try:
                    self._pending += next(self._iterator)
                except StopIteration:
                    self._eof = True
            if amt is None:
                result, self._pending = self._pending, b""
            else:
                result, self._pending = self._pending[:amt], self._pending[amt:]
            self._bytes_read += len(result)
            if self._eof and not self._pending:
                self.close()
            return result
        except NativeError as exc:
            self.close()
            raise _transport_error(exc, self.request) from exc
        except BaseException:
            self.close()
            raise

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)

    def stream(self, amt=65536, decode_content=None):
        while True:
            data = self.read(amt, decode_content=decode_content)
            if not data:
                return
            yield data

    def tell(self):
        return self._bytes_read

    def release_conn(self):
        if self._eof:
            self.close()

    def close(self):
        if self.closed:
            return
        try:
            self.response.close()
        finally:
            super().close()
            callback, self._on_close = self._on_close, None
            if callback:
                callback()


class HTTPError(_requests.exceptions.HTTPError, NativeHTTPError):
    def __init__(self, message, *, response):
        # Keep catch compatibility with both public exception families.
        _requests.exceptions.RequestException.__init__(self, message, response=response)
        self.url, self.code = response.url, response.status_code
        self.internal_code = None


class Response(_requests.Response):
    """Requests Response with the existing hitcronet convenience methods."""

    def raise_for_status(self):
        try:
            super().raise_for_status()
        except _requests.exceptions.HTTPError as exc:
            raise HTTPError(str(exc), response=self) from exc

    def get_header(self, name, default=None):
        return self.headers.get(name, default)

    def get_headers(self, name):
        raw_headers = getattr(self.raw, "headers", None)
        if hasattr(raw_headers, "getlist"):
            return raw_headers.getlist(name)
        value = self.headers.get(name)
        return [] if value is None else [value]

    def save(self, destination, chunk_size=65536):
        import os
        owned = isinstance(destination, (str, bytes, os.PathLike))
        output = open(destination, "wb") if owned else destination
        try:
            for chunk in self.iter_content(chunk_size):
                output.write(chunk)
        finally:
            if owned:
                output.close()
        return destination


class HTTPAdapter(_HTTPAdapter):
    """Requests adapter using Cronet where supported by the native ABI.

    Tuple/urllib3 timeouts, custom CA bundles, client certificates and socks5h
    use Requests' standard transport. Fingerprint settings forbid this fallback.
    Native clients are cached per effective proxy and verification setting.
    """

    __attrs__ = _HTTPAdapter.__attrs__ + ["library_path", "client_options", "proxy"]

    def __setstate__(self, state):
        self._clients = {}
        self._lock = threading.RLock()
        super().__setstate__(state)

    def __init__(self, pool_connections=10, pool_maxsize=10, max_retries=0,
                 pool_block=False, *, library_path=None, **client_options):
        self.library_path = library_path
        self.proxy = client_options.pop("proxy", None)
        from .profiles import resolve_profile
        profile = resolve_profile(client_options.get('profile'), random=client_options.pop('random', False))
        if profile is not None:
            client_options['profile'] = profile
        self.client_options = client_options
        self._clients = {}
        self._lock = threading.RLock()
        super().__init__(pool_connections, pool_maxsize, max_retries, pool_block)

    def _client_for(self, proxy, verify):
        key = (proxy, verify)
        with self._lock:
            if key not in self._clients:
                self._clients[key] = Client(self.library_path, proxy=proxy or self.proxy, verify=verify,
                                             **self.client_options)
                self._clients[key]._cookies = _NoCookies()
            return self._clients[key]

    def build_response(self, req, resp):
        response = super().build_response(req, resp)
        response.__class__ = Response
        response.protocol = getattr(getattr(resp, "response", None), "protocol", "")
        return response

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        proxy = select_proxy(request.url, proxies or {})
        fallback = (not isinstance(verify, bool) or bool(cert))
        if fallback:
            if any(self.client_options.get(key) is not None for key in _FINGERPRINT_OPTIONS):
                raise _requests.exceptions.InvalidSchema(
                    "This transport option requires Requests' standard transport, which "
                    "cannot apply Cronet TLS/fingerprint settings", request=request)
            return super().send(request, stream=stream, timeout=timeout,
                                verify=verify, cert=cert, proxies=proxies)
        if isinstance(timeout, tuple):
            try:
                connect, read = timeout
                parsed_timeout = UrllibTimeout(connect=connect, read=read)
            except (ValueError, TypeError) as exc:
                raise ValueError("timeout must be a number, None, or a (connect, read) tuple") from exc
        elif isinstance(timeout, UrllibTimeout):
            parsed_timeout = timeout.clone()
        else:
            parsed_timeout = UrllibTimeout(connect=timeout, read=timeout)
        parsed_timeout.start_connect()
        native_timeout = PhaseTimeout(parsed_timeout.connect_timeout, parsed_timeout.read_timeout)
        try:
            client = self._client_for(proxy, verify)
        except InitializationError as exc:
            if "requires the hitcronet native extension patch" not in str(exc):
                raise
            if any(self.client_options.get(key) is not None for key in _FINGERPRINT_OPTIONS):
                raise
            return super().send(request, stream=stream, timeout=timeout,
                                verify=verify, cert=cert, proxies=proxies)
        body = request.body
        owned = None
        position = None
        headers = dict(request.headers)
        headers = {key: value.decode("latin-1") if isinstance(value, bytes) else value
                   for key, value in headers.items()}
        # Cronet's upload ABI requires a known length and a rewindable source.
        # Spooling preserves support for Requests generators and non-seek streams.
        if body is not None and not isinstance(body, (str, bytes, bytearray)):
            try:
                if isinstance(body, io.TextIOBase):
                    raise OSError("Text streams must be encoded before native upload")
                position = body.tell()
                body.seek(position)
            except (AttributeError, OSError, ValueError):
                owned = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
                try:
                    if hasattr(body, "read"):
                        def read_chunks():
                            while True:
                                chunk = body.read(65536)
                                if not chunk:
                                    return
                                yield chunk
                        chunks = read_chunks()
                    else:
                        chunks = iter(body)
                    for chunk in chunks:
                        owned.write(chunk.encode("utf-8") if isinstance(chunk, str) else chunk)
                    owned.seek(0)
                    body, position = owned, 0
                except BaseException:
                    owned.close()
                    raise
            headers = {key: value for key, value in headers.items()
                       if key.lower() != "transfer-encoding"}
        # Encoding already happened in PreparedRequest. Do not let the native
        # convenience encoder synthesize a Content-Type for raw bytes/files.
        if isinstance(body, str):
            body = body.encode("utf-8")
        if isinstance(body, (bytes, bytearray)):
            body = io.BytesIO(body)
            position = 0
        def finish(response, raw):
            nonlocal owned
            try:
                result = self.build_response(request, raw)
            except BaseException:
                raw.close()
                raise
            if owned is not None:
                upload, owned = owned, None
                native_stream = response._stream
                if native_stream is not None:
                    native_stream.future.add_done_callback(lambda _, source=upload: source.close())
                else:
                    upload.close()
            return result

        retries = self.max_retries
        try:
            while True:
                if position is not None:
                    body.seek(position)
                try:
                    # Requests owns redirects, auth and cookies, including hook resends.
                    # Isolate native cookie storage so deleted cookies cannot reappear.
                    response = client.request(request.method, request.url, headers=headers,
                                              data=Body(body) if body is not None else None, timeout=native_timeout,
                                              follow_redirects=False, stream=True, cookies={})
                except NativeError as exc:
                    error = (ReadTimeoutError(None, request.url, str(exc))
                             if isinstance(exc, NativeTimeout) else ProtocolError(str(exc)))
                    try:
                        retries = retries.increment(request.method, request.url, error=error)
                    except (MaxRetryError, ReadTimeoutError, ProtocolError):
                        raise _transport_error(exc, request) from exc
                    retries.sleep()
                    continue
                raw = _Raw(response, request)
                if not retries.is_retry(request.method, response.status_code,
                                        "Retry-After" in raw.headers):
                    return finish(response, raw)
                retry_response = HTTPResponse(status=response.status_code, headers=response.headers)
                try:
                    next_retries = retries.increment(request.method, request.url, response=retry_response)
                except MaxRetryError as exc:
                    if not retries.raise_on_status:
                        return finish(response, raw)
                    raw.close()
                    raise RetryError(exc, request=request) from exc
                raw.close()
                retries = next_retries
                retries.sleep(retry_response)
        finally:
            if owned is not None:
                owned.close()

    def close(self):
        with self._lock:
            for client in self._clients.values():
                client.close()
            self._clients.clear()
        super().close()


class Session(_requests.Session):
    """Requests Session, with Cronet adapters mounted for HTTP and HTTPS."""

    __attrs__ = _requests.Session.__attrs__ + ["_default_timeout", "_cronet_adapter"]

    def __init__(self, library_path=None, *, headers=None, **client_options):
        super().__init__()
        self.verify = client_options.pop("verify", True)
        proxy = client_options.pop("proxy", None)
        if proxy is not None:
            self.proxies = {} if proxy == "DIRECT" else {"http": proxy, "https": proxy}
            self.trust_env = False
        initial_cookies = client_options.pop("cookies", None)
        if initial_cookies is not None:
            self.cookies.update(initial_cookies)
        self.max_redirects = client_options.pop("max_redirects", self.max_redirects)
        self._default_timeout = client_options.pop("timeout", None)
        client_options.pop("follow_redirects", None)
        if headers is not None:
            self.headers.update(headers)
        from .profiles import resolve_profile
        profile = resolve_profile(client_options.get('profile'), random=client_options.pop('random', False))
        if profile is not None:
            client_options['profile'] = profile
            if profile.get("user_agent"):
                self.headers["User-Agent"] = profile["user_agent"]
        if client_options.get("user_agent") is not None:
            self.headers["User-Agent"] = client_options["user_agent"]
        if proxy == "DIRECT":
            client_options["proxy"] = "DIRECT"
        self._cronet_adapter = HTTPAdapter(library_path=library_path, **client_options)
        self.mount("https://", self._cronet_adapter)
        self.mount("http://", self._cronet_adapter)

    def send(self, request, **kwargs):
        kwargs.setdefault("timeout", self._default_timeout)
        return super().send(request, **kwargs)

    def request(self, method, url, params=None, data=None, headers=None,
                cookies=None, files=None, auth=None, timeout=_DEFAULT,
                allow_redirects=True, proxies=None, hooks=None, stream=None,
                verify=None, cert=None, json=None):
        return super().request(
            method, url, params=params, data=data, headers=headers, cookies=cookies,
            files=files, auth=auth,
            timeout=self._default_timeout if timeout is _DEFAULT else timeout,
            allow_redirects=allow_redirects, proxies=proxies, hooks=hooks,
            stream=stream, verify=verify, cert=cert, json=json)

    def websocket(self, url, **kwargs):
        proxy = select_proxy(url.replace("wss:", "https:").replace("ws:", "http:"), self.proxies)
        client = self._cronet_adapter._client_for(proxy, self.verify)
        from requests.cookies import get_cookie_header
        from requests import Request
        cookie_url = url.replace("wss:", "https:").replace("ws:", "http:")
        prepared = Request("GET", cookie_url, headers=self.headers).prepare()
        cookie = get_cookie_header(self.cookies, prepared)
        headers = structures.CaseInsensitiveDict(self.headers)
        headers.update(kwargs.pop("headers", {}) or {})
        if cookie and "Cookie" not in headers:
            headers["Cookie"] = cookie
        return client.websocket(url, headers=headers, **kwargs)


def request(method, url, **kwargs):
    """Send one request, keeping streaming engines alive until response.close()."""
    options = {key: kwargs.pop(key) for key in tuple(kwargs)
               if key in (_ENGINE_OPTIONS - {"timeout"}) | {"library_path", "proxy"}}
    session = Session(**options)
    try:
        response = session.request(method, url, **kwargs)
        if kwargs.get("stream") and isinstance(response.raw, _Raw) and not response.raw.closed:
            response.raw._on_close = session.close
        else:
            session.close()
        return response
    except BaseException:
        session.close()
        raise


def get(url, params=None, **kwargs):
    return request("get", url, params=params, **kwargs)


def options(url, **kwargs):
    return request("options", url, **kwargs)


def head(url, **kwargs):
    kwargs.setdefault("allow_redirects", False)
    return request("head", url, **kwargs)


def post(url, data=None, json=None, **kwargs):
    return request("post", url, data=data, json=json, **kwargs)


def put(url, data=None, **kwargs):
    return request("put", url, data=data, **kwargs)


def patch(url, data=None, **kwargs):
    return request("patch", url, data=data, **kwargs)


def delete(url, **kwargs):
    return request("delete", url, **kwargs)


def session(*args, **kwargs):
    return Session(*args, **kwargs)


# Keep familiar submodule imports usable, including `from ...adapters import ...`.
# Clone the modules we customize so upstream Requests remains untouched.
for _name in ("adapters", "api", "auth", "compat", "cookies", "exceptions", "hooks",
              "models", "packages", "sessions", "status_codes", "structures", "utils"):
    _module = getattr(_requests, _name)
    if _name in ("adapters", "api", "models", "sessions"):
        _copy = types.ModuleType(__name__ + "." + _name)
        _copy.__dict__.update(_module.__dict__)
        _module = _copy
    globals()[_name] = _module
    sys.modules[__name__ + "." + _name] = _module
adapters.HTTPAdapter = HTTPAdapter
models.Response = Response
sessions.Session = Session
sessions.session = session
for _name in ("request", "get", "options", "head", "post", "put", "patch", "delete"):
    setattr(api, _name, globals()[_name])
__version__ = _requests.__version__
__all__ = [name for name in dir(_requests) if not name.startswith("_")] + ["HTTPAdapter"]
