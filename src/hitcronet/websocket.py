"""WebSocket messages over the patched Cronet engine."""

import asyncio
import ctypes as C
import math
import queue
import threading
from concurrent.futures import Future, TimeoutError
from urllib.parse import urlsplit

from .exceptions import ClientClosedError, RequestError, RequestTimeout


class WebSocketError(RequestError):
    pass


class WebSocketClosed(WebSocketError):
    def __init__(self, message="WebSocket closed", *, code=1000, reason="", url=None):
        super().__init__(message, url=url, code=code)
        self.reason = reason


_Open = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_char_p)
_Message = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_int, C.c_void_p, C.c_uint64)
_Close = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_int, C.c_uint16, C.c_char_p)
_Error = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_int, C.c_char_p)


class _Callbacks(C.Structure):
    _fields_ = [("on_open", _Open), ("on_message", _Message), ("on_close", _Close), ("on_error", _Error)]


def _bind(native):
    signatures = {
        "Create": (C.c_void_p, [C.c_void_p, C.POINTER(_Callbacks), C.c_void_p]),
        "Connect": (C.c_int, [C.c_void_p, C.c_char_p, C.c_char_p, C.c_char_p, C.c_char_p]),
        "Send": (C.c_int, [C.c_void_p, C.c_int, C.c_void_p, C.c_uint64]),
        "Close": (C.c_int, [C.c_void_p, C.c_uint16, C.c_char_p]),
        "Destroy": (None, [C.c_void_p]),
    }
    result = {}
    for name, (restype, args) in signatures.items():
        function = getattr(native.library, "Cronet_WebSocket_" + name, None)
        if function is None:
            raise WebSocketError("WebSocket requires the hitcronet native extension patch")
        function.restype, function.argtypes = restype, args
        result[name] = function
    return result


class WebSocket:
    """Single-consumer message socket. Explicit close also releases native state."""

    def __init__(self, core, url, *, headers=None, subprotocols=(), origin=None, timeout=30,
                 _wait=True):
        from .client import _headers, _text, _timeout, _TOKEN
        _text(url, "url")
        parts = urlsplit(url)
        if parts.scheme not in ("ws", "wss") or not parts.hostname or any(ord(c) <= 32 for c in url):
            raise ValueError("WebSocket url must be an absolute ws:// or wss:// URL")
        timeout = _timeout(timeout)
        self.connect_timeout = timeout
        if origin is not None:
            _text(origin, "origin")
            if any(ord(c) <= 32 or ord(c) == 127 for c in origin):
                raise ValueError("Invalid WebSocket origin")
        if isinstance(subprotocols, str):
            raise ValueError("subprotocols must be a sequence of HTTP tokens")
        subprotocols = tuple(subprotocols)
        if any(not isinstance(p, str) or not _TOKEN.fullmatch(p) for p in subprotocols):
            raise ValueError("subprotocols must be a sequence of HTTP tokens")
        headers = _headers(headers)
        reserved = {"connection", "upgrade", "sec-websocket-key", "sec-websocket-version", "sec-websocket-protocol", "origin"}
        if any(k.lower() in reserved for k, _ in headers):
            raise ValueError("Use origin/subprotocols options for WebSocket handshake headers")
        self.core, self.url = core, url
        self._api = _bind(core.native)
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._opened = Future()
        self._closed = threading.Event()
        self._terminal_error = None
        self._handle = None
        self.protocol = ""
        self.close_code = None
        self.close_reason = ""
        self._callbacks = _Callbacks(_Open(self._on_open), _Message(self._on_message),
                                     _Close(self._on_close), _Error(self._on_error))
        with core._lock:
            if core._closing:
                raise ClientClosedError("Client is closed")
            self._handle = self._api["Create"](core.engine, C.byref(self._callbacks), None)
            if not self._handle:
                raise WebSocketError("Cannot allocate native WebSocket", url=url)
            core._websockets.add(self)
            code = self._api["Connect"](
                self._handle, url.encode(), ",".join(subprotocols).encode(),
                origin.encode() if origin else None,
                "\r\n".join(f"{k}: {v}" for k, v in headers).encode())
        try:
            if code:
                raise WebSocketError("WebSocket connect failed", url=url, code=code)
            if _wait:
                self._opened.result(timeout)
        except TimeoutError as exc:
            self.close(timeout=0)
            raise RequestTimeout("WebSocket connection timed out", url=url) from exc
        except BaseException:
            self.close(timeout=0)
            raise

    def _on_open(self, _ws, _context, protocol):
        self.protocol = (protocol or b"").decode("utf-8", "replace")
        if not self._opened.done():
            self._opened.set_result(None)

    def _on_message(self, _ws, _context, kind, pointer, size):
        data = C.string_at(pointer, size)
        self._queue.put(data.decode("utf-8", "replace") if kind == 1 else data)

    def _terminate(self, error):
        self._terminal_error = error
        if not self._opened.done():
            self._opened.set_exception(error)
        self._queue.put(error)
        self._closed.set()

    def _on_close(self, _ws, _context, _clean, code, reason):
        self.close_code, self.close_reason = code, (reason or b"").decode("utf-8", "replace")
        self._terminate(WebSocketClosed(code=code, reason=self.close_reason, url=self.url))

    def _on_error(self, _ws, _context, code, message):
        self._terminate(WebSocketError((message or b"").decode("utf-8", "replace"), url=self.url, code=code))

    def send(self, message):
        if not isinstance(message, (str, bytes, bytearray, memoryview)):
            raise TypeError("WebSocket message must be str or bytes-like")
        kind = 1 if isinstance(message, str) else 2
        data = message.encode() if kind == 1 else bytes(message)
        if len(data) > 2**31 - 1:
            raise ValueError("WebSocket message is too large")
        with self._lock:
            if not self._handle or self._closed.is_set():
                raise self._terminal_error or WebSocketClosed(url=self.url)
            code = self._api["Send"](self._handle, kind, data, len(data))
        if code:
            raise WebSocketError("WebSocket send failed", url=self.url, code=code)

    def recv(self, timeout=None):
        from .client import _timeout
        timeout = _timeout(timeout)
        if self._closed.is_set() and self._queue.empty():
            raise self._terminal_error or WebSocketClosed(url=self.url)
        try:
            item = self._queue.get(timeout=timeout)
        except queue.Empty as exc:
            raise RequestTimeout("WebSocket receive timed out", url=self.url) from exc
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self, code=1000, reason="", *, timeout=5):
        if not isinstance(code, int) or code not in (1000, 1001, 1002, 1003, 1007, 1008, 1009, 1010, 1011, 1012, 1013, 1014) and not 3000 <= code <= 4999:
            raise ValueError("Invalid WebSocket close code")
        if not isinstance(reason, str) or "\x00" in reason or len(reason.encode()) > 123:
            raise ValueError("WebSocket close reason must be at most 123 UTF-8 bytes")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("close timeout must be non-negative")
        with self._lock:
            if not self._handle:
                return
            if not self._closed.is_set():
                self._api["Close"](self._handle, code, reason.encode())
        self._closed.wait(timeout)
        with self._lock:
            if self._handle:
                self._api["Destroy"](self._handle)
                self._handle = None
                if not self._closed.is_set():
                    self._terminate(WebSocketClosed(code=code, reason=reason, url=self.url))
        with self.core._lock:
            self.core._websockets.discard(self)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


class AsyncWebSocket:
    def __init__(self, socket):
        self._socket = socket

    @property
    def protocol(self):
        return self._socket.protocol

    async def send(self, message):
        await asyncio.to_thread(self._socket.send, message)

    async def recv(self, timeout=None):
        try:
            return await asyncio.to_thread(self._socket.recv, timeout)
        except asyncio.CancelledError:
            await self.close(timeout=0)
            raise

    async def close(self, code=1000, reason="", *, timeout=5):
        await asyncio.to_thread(self._socket.close, code, reason, timeout=timeout)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        await self.close()
