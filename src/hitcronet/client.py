"""Reusable synchronous and asyncio clients backed by a Cronet engine."""

import asyncio
import math
import json as json_module
import re
import threading
import time
from collections.abc import Mapping
from urllib.parse import urljoin, urlsplit, urlunsplit, urlencode

from ._timeouts import PhaseTimeout
from ._executor import Executor
from ._native import Native
from ._request import Request
from ._body import encode_body
from ._cookies import Cookies
from .exceptions import ClientClosedError, InitializationError, RequestCancelled, RequestError, RequestTimeout, TooManyRedirects
from .retry import retry_config
from .tls import TLSConfig

_DEFAULT = object()
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


def _timeout(value):
    if value is None or isinstance(value, PhaseTimeout):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("timeout must be a positive number or None")
    if not math.isfinite(value) or value <= 0:
        raise ValueError("timeout must be finite and positive")
    return float(value)


def _text(value, name):
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str")
    if "\x00" in value:
        raise ValueError(f"{name} cannot contain NUL")
    return value


def _headers(value):
    if value is None:
        return ()
    result = []
    for name, text in (value.items() if isinstance(value, Mapping) else value):
        _text(name, "header name")
        _text(text, "header value")
        if not _TOKEN.fullmatch(name):
            raise ValueError(f"Invalid header name: {name!r}")
        if any(ord(char) < 32 and char != "\t" or ord(char) == 127 for char in text):
            raise ValueError("Header values cannot contain control characters")
        result.append((name, text))
    return tuple(result)


class _Core:
    def __init__(self, library_path, *, user_agent, accept_language, enable_quic,
                 enable_http2, enable_brotli, buffer_size, proxy=None, verify=True, tls=None, http2=None):
        if isinstance(buffer_size, bool) or not isinstance(buffer_size, int) or not 1 <= buffer_size <= 2**31 - 1:
            raise ValueError("buffer_size must be an integer between 1 and 2147483647")
        if user_agent is not None:
            _text(user_agent, "user_agent")
        if accept_language is not None:
            _text(accept_language, "accept_language")
        self.native = Native(library_path)
        if not isinstance(verify, bool):
            raise TypeError("verify must be bool; custom CA bundles are not supported")
        if proxy is not None:
            _text(proxy, "proxy")
            if proxy != "DIRECT":
                parsed = urlsplit(proxy)
                if parsed.scheme not in ("http", "https", "socks5", "socks5h") or not parsed.hostname or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
                    raise ValueError("proxy must be DIRECT or an http://, https:// socks5:// or socks5h:// URL")
                if parsed.port is not None and not 1 <= parsed.port <= 65535:
                    raise ValueError("Invalid proxy port")
            if not hasattr(self.native, "EngineParams_proxy_rules_set"):
                raise InitializationError("proxy requires the hitcronet native extension patch")
        if not verify and not hasattr(self.native, "EngineParams_skip_cert_verify_set"):
            raise InitializationError("verify=False requires the hitcronet native extension patch")
        if tls is not None and not isinstance(tls, TLSConfig):
            raise TypeError("tls must be a TLSConfig")
        tls_options = tls.options() if tls is not None else {}
        if http2 is not None:
            if not hasattr(self.native, "HitcronetFingerprintVersion") or self.native.HitcronetFingerprintVersion() < 2:
                raise InitializationError("HTTP2Config requires hitcronet native fingerprint patch v2")
            if not enable_http2:
                raise ValueError("HTTP2Config requires enable_http2=True")
            tls_options.update(http2.options())
        if tls is not None and tls.has_fingerprint:
            if not hasattr(self.native, "HitcronetFingerprintVersion") or self.native.HitcronetFingerprintVersion() < 1:
                raise InitializationError("Raw JA3/JA4 requires the hitcronet fingerprint native patch")
            if (tls.key_shares or tls.trust_anchors or tls.grease_signature_algorithms) and self.native.HitcronetFingerprintVersion() < 2:
                raise InitializationError("Extended TLS profile options require native fingerprint patch v2")
            profile = tls_options["hitcronet_tls_profile"]
            if enable_quic:
                if self.native.HitcronetFingerprintVersion() < 3:
                    raise InitializationError(
                        "QUIC TLS profiles require native fingerprint patch v3; "
                        "upgrade the native library or set enable_quic=False")
                if (profile["max_version"] < 0x0304 or
                        not {13, 16, 43, 51}.issubset(profile["extensions"]) or
                        not any(c in (4865, 4866, 4867) for c in profile["ciphers"])):
                    raise ValueError("QUIC TLS profiles require TLS 1.3 ciphers, ALPN, "
                                     "signature_algorithms, supported_versions and key_share; "
                                     "set enable_quic=False for TCP-only profiles")
            if not enable_http2 and "h2" in profile["alpn"]:
                raise ValueError("Fingerprint ALPN h2 requires enable_http2=True")
        if tls is not None and not hasattr(self.native, "EngineParams_proxy_rules_set"):
            raise InitializationError("TLSConfig requires the hitcronet native extension patch")
        self.buffer_size = buffer_size
        self.engine = None
        self.executor = None
        self._lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._requests = set()
        self._websockets = set()
        self._closing = self._closed = False
        self.closing_event = threading.Event()
        params = None
        started = False
        try:
            self.engine = self.native.Engine_Create()
            params = self.native.EngineParams_Create()
            if not self.engine or not params:
                raise InitializationError("Cannot allocate Cronet engine or parameters")
            # Return Cronet_RESULT failures to Python instead of native CHECK aborts.
            self.native.EngineParams_enable_check_result_set(params, False)
            self.native.EngineParams_enable_quic_set(params, enable_quic)
            self.native.EngineParams_enable_http2_set(params, enable_http2)
            self.native.EngineParams_enable_brotli_set(params, enable_brotli)
            self.native.EngineParams_http_cache_mode_set(params, 0)
            if proxy is not None:
                self.native.EngineParams_proxy_rules_set(params, proxy.encode("utf-8"))
            if not verify:
                self.native.EngineParams_skip_cert_verify_set(params, True)
            if tls_options:
                self.native.EngineParams_experimental_options_set(params, json_module.dumps(tls_options).encode())
            if user_agent is not None:
                self.native.EngineParams_user_agent_set(params, user_agent.encode("utf-8"))
            if accept_language is not None:
                self.native.EngineParams_accept_language_set(params, accept_language.encode("utf-8"))
            code = self.native.Engine_StartWithParams(self.engine, params)
            if code != 0:
                raise InitializationError(f"Engine_StartWithParams failed (Cronet_RESULT={code})")
            started = True
            self.executor = Executor(self.native)
        except BaseException:
            if self.engine:
                if started:
                    self.native.Engine_Shutdown(self.engine)
                self.native.Engine_Destroy(self.engine)
                self.engine = None
            raise
        finally:
            if params:
                self.native.EngineParams_Destroy(params)

    @property
    def is_closed(self):
        with self._lock:
            return self._closing

    def request(self, method, url, headers, timeout, follow_redirects, max_redirects, body=None, stream=False):
        _text(method, "method")
        if not _TOKEN.fullmatch(method):
            raise ValueError("Invalid HTTP method")
        _text(url, "url")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("url must be an absolute http:// or https:// URL")
        if any(ord(char) <= 32 or ord(char) == 127 for char in url):
            raise ValueError("URL cannot contain whitespace or control characters")
        if isinstance(max_redirects, bool) or not isinstance(max_redirects, int) or max_redirects < 0:
            raise ValueError("max_redirects must be a non-negative integer")
        request = Request(self, method.upper(), url, _headers(headers), _timeout(timeout),
                          follow_redirects, max_redirects, body, stream)
        with self._lock:
            if self._closing:
                raise ClientClosedError("Client is closed")
            self._requests.add(request)
            try:
                request.start()
            except BaseException:
                self._requests.discard(request)
                raise
        return request

    def request_finished(self, request):
        with self._lock:
            self._requests.discard(request)

    def close(self):
        if self.executor.in_worker:
            raise RuntimeError("Cannot close client from its Cronet callback thread")
        with self._close_lock:
            with self._lock:
                if self._closed:
                    return
                self._closing = True
                self.closing_event.set()
                requests = tuple(self._requests)
                sockets = tuple(self._websockets)
            for socket in sockets:
                socket.close(timeout=0)
            for request in requests:
                request.cancel(RequestCancelled("Client closed", url=request.url))
            for request in requests:
                try:
                    request.future.result()
                except BaseException:
                    # The request caller receives this failure; close still drains.
                    pass
            self.executor.submit(self._shutdown_engine).result()
            self.executor.close()
            with self._lock:
                self._closed = True

    def _shutdown_engine(self):
        code = self.native.Engine_Shutdown(self.engine)
        if code != 0:
            # Keep the engine and executor alive so close() can be retried safely.
            raise InitializationError(f"Engine_Shutdown failed (Cronet_RESULT={code})")
        self.native.Engine_Destroy(self.engine)
        self.engine = None


class Client:
    """Reusable HTTP client with uploads, cookies and optional streaming."""

    def __init__(self, library_path=None, *, timeout=30.0, headers=None,
                 user_agent=None, accept_language=None, enable_quic=True,
                 enable_http2=True, enable_brotli=True, buffer_size=65536,
                 follow_redirects=True, max_redirects=10, cookies=None,
                 proxy=None, verify=True, tls=None, ja3=None, ja4=None, fingerprint=None,
                 profile=None, http2=None, base_url=None, random=False, retry=None):
        self.retry = retry_config(retry)
        from .profiles import resolve_profile
        profile = resolve_profile(profile, random=random)
        self.profile = profile
        if profile is not None:
            if any(value is not None for value in (tls, ja3, ja4, fingerprint)):
                raise ValueError('profile cannot be combined with tls, ja3, ja4 or fingerprint')
            from .profiles import get_profile
            fingerprint = get_profile(profile)
            if user_agent is None:
                user_agent = fingerprint.get('user_agent')
        if http2 is None and isinstance(fingerprint, Mapping) and fingerprint.get("akamai_text"):
            http2 = fingerprint
        if http2 is not None:
            from .http2 import HTTP2Config
            http2 = HTTP2Config.from_fingerprint(http2)
        if fingerprint is not None:
            if tls is not None or ja3 is not None or ja4 is not None:
                raise ValueError('fingerprint cannot be combined with tls, ja3 or ja4')
            tls = TLSConfig.from_fingerprint(fingerprint)
        if ja3 is not None or ja4 is not None:
            if tls is not None:
                raise ValueError("Pass tls=TLSConfig(...) or ja3/ja4, not both")
            tls = TLSConfig(ja3=ja3, ja4=ja4)
        if base_url is not None:
            _text(base_url, "base_url")
            parts = urlsplit(base_url)
            if (parts.scheme not in ("http", "https") or not parts.hostname or
                    parts.query or parts.fragment or parts.username is not None or
                    any(ord(c) <= 32 or ord(c) == 127 for c in base_url)):
                raise ValueError("base_url must be an absolute HTTP(S) URL without query, fragment or credentials")
            base_url = base_url.rstrip("/") + "/"
        self.base_url = base_url
        self.timeout = _timeout(timeout)
        self.headers = _headers(headers)
        if isinstance(max_redirects, bool) or not isinstance(max_redirects, int) or max_redirects < 0:
            raise ValueError("max_redirects must be a non-negative integer")
        self.follow_redirects = follow_redirects
        self.max_redirects = max_redirects
        self._cookies = Cookies(cookies)
        self.cookies = self._cookies.jar
        self._core = _Core(
            library_path, user_agent=user_agent, accept_language=accept_language,
            enable_quic=enable_quic, enable_http2=enable_http2, enable_brotli=enable_brotli,
            buffer_size=buffer_size, proxy=proxy, verify=verify, tls=tls, http2=http2)

    @property
    def is_closed(self):
        return self._core.is_closed

    def _request_url(self, url, params):
        _text(url, "url")
        if self.base_url is not None:
            url = urljoin(self.base_url, url)
        if params is not None:
            if isinstance(params, bytes):
                query = params.decode("ascii")
            elif isinstance(params, str):
                query = params
            else:
                pairs = params.items() if isinstance(params, Mapping) else params
                query = urlencode([(key, value) for key, value in pairs if value is not None], doseq=True)
            if query:
                parts = urlsplit(url)
                url = urlunsplit((parts.scheme, parts.netloc, parts.path,
                                 parts.query + "&" + query if parts.query else query, parts.fragment))
        return url

    def _prepare(self, method, url, headers, timeout, follow_redirects, max_redirects,
                 body=None, stream=False, merge_defaults=True):
        overrides = _headers(headers)
        names = {name.lower() for name, _ in overrides}
        merged = (tuple(pair for pair in self.headers if pair[0].lower() not in names)
                  if merge_defaults else ()) + overrides
        return self._core.request(
            method, url, merged, self.timeout if timeout is _DEFAULT else timeout,
            self.follow_redirects if follow_redirects is None else follow_redirects,
            self.max_redirects if max_redirects is None else max_redirects, body, stream)

    def request(self, method, url, *, headers=None, timeout=_DEFAULT,
                follow_redirects=None, max_redirects=None, data=None, json=None,
                files=None, cookies=None, stream=False, params=None, retry=_DEFAULT):
        url = self._request_url(url, params)
        transaction = _Transaction(self, method, url, headers, timeout, follow_redirects,
                                   max_redirects, data, json, files, cookies, stream, retry)
        request = None
        try:
            while True:
                request = transaction.start()
                try:
                    response = (request.ready if stream else request.future).result()
                except RequestError as error:
                    delay = transaction.retry_delay(error=error)
                    if delay is None:
                        raise
                else:
                    if not transaction.accept(response):
                        continue
                    response.retry_count = transaction.retries
                    delay = transaction.retry_delay(response=response)
                    if delay is None:
                        return response
                    response.close()
                transaction.wait_retry(delay)
        except BaseException:
            if request is not None:
                request.cancel()
                try:
                    request.future.result()
                except BaseException:
                    pass
            raise
        finally:
            transaction.close()

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def head(self, url, **kwargs):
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

    def download(self, url, destination, **kwargs):
        kwargs["stream"] = True
        with self.get(url, **kwargs) as response:
            response.raise_for_status()
            response.save(destination)
        return response

    def websocket(self, url, *, headers=None, subprotocols=(), origin=None, timeout=_DEFAULT,
                  _wait=True):
        from .websocket import WebSocket
        _text(url, "url")
        overrides = _headers(headers)
        names = {k.lower() for k, _ in overrides}
        merged = tuple(pair for pair in self.headers if pair[0].lower() not in names) + overrides
        cookie_url = "http" + url[2:] if url.startswith("ws") else url
        cookie = self._cookies.header(cookie_url)
        if cookie and not any(k.lower() == "cookie" for k, _ in merged):
            merged += (("Cookie", cookie),)
        return WebSocket(self._core, url, headers=merged, subprotocols=subprotocols,
                         origin=origin, timeout=self.timeout if timeout is _DEFAULT else timeout,
                         _wait=_wait)

    def close(self):
        self._core.close()

    def __enter__(self):
        if self.is_closed:
            raise ClientClosedError("Client is closed")
        return self

    def __exit__(self, *_exc):
        self.close()


class AsyncClient(Client):
    """Asyncio interface using native completion notifications, without polling.

    Constructing a client loads and starts the engine synchronously. Request
    waiting and aclose() do not block the event loop. Use async with.
    """

    async def request(self, method, url, *, headers=None, timeout=_DEFAULT,
                      follow_redirects=None, max_redirects=None, data=None, json=None,
                      files=None, cookies=None, stream=False, params=None, retry=_DEFAULT):
        url = self._request_url(url, params)
        # Encoding a multipart file may touch disk; keep it off the event loop.
        preparation = asyncio.create_task(asyncio.to_thread(
            _Transaction, self, method, url, headers, timeout, follow_redirects,
            max_redirects, data, json, files, cookies, stream, retry))
        try:
            transaction = await asyncio.shield(preparation)
        except asyncio.CancelledError:
            preparation.add_done_callback(_close_preparation)
            raise
        request = None
        try:
            while True:
                request = transaction.start()
                future = asyncio.wrap_future(request.ready if stream else request.future)
                try:
                    response = await asyncio.shield(future)
                except RequestError as error:
                    delay = transaction.retry_delay(error=error)
                    if delay is None:
                        raise
                else:
                    if not transaction.accept(response):
                        continue
                    response.retry_count = transaction.retries
                    delay = transaction.retry_delay(response=response)
                    if delay is None:
                        return response
                    await response.aclose()
                await transaction.await_retry(delay)
        except BaseException:
            if request is not None:
                request.cancel()
                future.add_done_callback(_consume_exception)
                # Body sources must survive cancellation until native cleanup.
                request.future.add_done_callback(lambda _, pending=transaction: pending.close())
                transaction = None
            raise
        finally:
            if transaction is not None:
                transaction.close()

    async def get(self, url, **kwargs):
        return await self.request("GET", url, **kwargs)

    async def head(self, url, **kwargs):
        return await self.request("HEAD", url, **kwargs)

    async def post(self, url, data=None, json=None, **kwargs):
        return await self.request("POST", url, data=data, json=json, **kwargs)

    async def put(self, url, data=None, **kwargs):
        return await self.request("PUT", url, data=data, **kwargs)

    async def patch(self, url, data=None, **kwargs):
        return await self.request("PATCH", url, data=data, **kwargs)

    async def delete(self, url, **kwargs):
        return await self.request("DELETE", url, **kwargs)

    async def options(self, url, **kwargs):
        return await self.request("OPTIONS", url, **kwargs)

    async def download(self, url, destination, **kwargs):
        kwargs["stream"] = True
        response = await self.get(url, **kwargs)
        try:
            response.raise_for_status()
            # The synchronous stream consumer runs entirely on a worker thread.
            await asyncio.to_thread(response.save, destination)
        finally:
            await response.aclose()
        return response

    async def websocket(self, url, **kwargs):
        from .websocket import AsyncWebSocket
        kwargs["_wait"] = False
        socket = Client.websocket(self, url, **kwargs)
        future = asyncio.wrap_future(socket._opened)
        try:
            await asyncio.wait_for(asyncio.shield(future), socket.connect_timeout)
            return AsyncWebSocket(socket)
        except BaseException as exc:
            future.add_done_callback(_consume_exception)
            await asyncio.to_thread(socket.close, timeout=0)
            if isinstance(exc, asyncio.TimeoutError):
                raise RequestTimeout("WebSocket connection timed out", url=url) from exc
            raise

    async def aclose(self):
        await asyncio.to_thread(self._core.close)

    async def close(self):
        await self.aclose()

    async def __aenter__(self):
        if self.is_closed:
            raise ClientClosedError("Client is closed")
        return self

    async def __aexit__(self, *_exc):
        await self.aclose()

    def __enter__(self):
        raise TypeError("Use 'async with AsyncClient(...)'")


def _consume_exception(future):
    if not future.cancelled():
        future.exception()


def _close_preparation(future):
    if not future.cancelled() and future.exception() is None:
        future.result().close()


def _origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


class _Transaction:
    """Shared redirect policy for sync and async, one deadline across all hops."""

    def __init__(self, client, method, url, headers, timeout, follow, maximum,
                 data, json, files, cookies, stream, retry=_DEFAULT):
        _text(method, "method")
        _text(url, "url")
        self.client, self.method, self.url = client, method.upper(), url
        self.retry = client.retry if retry is _DEFAULT else retry_config(retry)
        self.retries = 0
        self.headers = _headers(headers)
        names = {name.lower() for name, _ in self.headers}
        self.headers = tuple(pair for pair in client.headers if pair[0].lower() not in names) + self.headers
        duration = _timeout(client.timeout if timeout is _DEFAULT else timeout)
        self.phase_timeout = duration if isinstance(duration, PhaseTimeout) else None
        self.deadline = None if duration is None or self.phase_timeout else time.monotonic() + duration
        self.follow = client.follow_redirects if follow is None else follow
        self.maximum = client.max_redirects if maximum is None else maximum
        if isinstance(self.maximum, bool) or not isinstance(self.maximum, int) or self.maximum < 0:
            raise ValueError("max_redirects must be a non-negative integer")
        self.cookies, self.stream, self.history = cookies, stream, []
        self.initial_origin = _origin(url)
        self.body, content_type = encode_body(data, json, files)
        self._source = self.body
        try:
            for name, value in self.headers:
                if name.lower() == "transfer-encoding":
                    raise ValueError("Transfer-Encoding is managed by Cronet")
                if name.lower() == "content-length":
                    expected = self.body.length if self.body else 0
                    if not value.isascii() or not value.isdecimal() or int(value) != expected:
                        raise ValueError("Content-Length must match the upload length")
        except BaseException:
            self.close()
            raise
        if self.body is not None and content_type is not None and not any(k.lower() == "content-type" for k, _ in self.headers):
            self.headers += (("Content-Type", content_type),)

    def start(self):
        remaining = self.phase_timeout if self.phase_timeout else (None if self.deadline is None else self.deadline - time.monotonic())
        if remaining is not None and not self.phase_timeout and remaining <= 0:
            raise RequestTimeout("Request deadline exceeded", url=self.url)
        headers = self.headers
        cookie = self.client._cookies.header(
            self.url, self.cookies if _origin(self.url) == self.initial_origin else None)
        if cookie and not any(k.lower() == "cookie" for k, _ in headers):
            headers += (("Cookie", cookie),)
        return self.client._prepare(self.method, self.url, headers, remaining, False,
                                    self.maximum, self.body, self.stream, merge_defaults=False)

    def retry_delay(self, *, response=None, error=None):
        if self.retries >= self.retry.max_retries or self.method not in self.retry.allowed_methods:
            return None
        if error is not None:
            # Retry only recognized transient net errors. Certificate failures,
            # explicit cancellation, validation errors and local deadlines stop.
            if isinstance(error, (RequestCancelled, TooManyRedirects)) or error.internal_code not in (
                    -21, -100, -101, -102, -103, -104, -105, -106, -118):
                return None
        elif response.status_code not in self.retry.status_codes:
            return None
        self.retries += 1
        return self.retry.delay(self.retries, response.get_header("retry-after") if response else None)

    def retry_wait_time(self, delay):
        if self.client.is_closed:
            raise RequestCancelled("Client closed during retry", url=self.url)
        if self.deadline is not None:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise RequestTimeout("Request deadline exceeded during retry", url=self.url)
            return min(delay, remaining)
        return delay

    def wait_retry(self, delay):
        duration = self.retry_wait_time(delay)
        if self.client._core.closing_event.wait(duration):
            raise RequestCancelled("Client closed during retry", url=self.url)
        self.retry_wait_time(0)

    async def await_retry(self, delay):
        end = time.monotonic() + self.retry_wait_time(delay)
        while True:
            remaining = end - time.monotonic()
            self.retry_wait_time(0)
            if remaining <= 0:
                return
            await asyncio.sleep(min(remaining, 0.1))

    def accept(self, response):
        self.client._cookies.extract(response)
        response.history = list(self.history)
        if not self.follow or not response.is_redirect:
            return True
        response.close()
        if len(self.history) >= self.maximum:
            raise TooManyRedirects("Redirect limit exceeded", url=self.url)
        self.history.append(response)
        location = response.get_header("location") or response._redirect_url
        destination = urljoin(self.url, location)
        if _origin(self.url) != _origin(destination):
            self.headers = tuple((k, v) for k, v in self.headers if k.lower() not in ("authorization", "cookie", "host"))
        else:
            self.headers = tuple((k, v) for k, v in self.headers if k.lower() != "host")
        if (response.status_code == 303 and self.method != "HEAD" or
                response.status_code == 302 and self.method != "HEAD" or
                response.status_code == 301 and self.method == "POST"):
            self.method, self.body = "GET", None
            self.headers = tuple((k, v) for k, v in self.headers if k.lower() not in ("content-type", "content-length", "transfer-encoding"))
        self.url = destination
        return False

    def close(self):
        if self._source is not None:
            self._source.close()
