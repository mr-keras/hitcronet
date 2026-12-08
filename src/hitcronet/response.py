"""Buffered and demand-driven streaming responses."""

import asyncio
import codecs
import json
import os
from email.message import Message

from .exceptions import HTTPError


class Response:
    def __init__(self, url, status_code, headers=(), content=b"", encoding=None,
                 reason="", protocol=""):
        self.url, self.status_code = url, status_code
        self.headers = tuple(tuple(pair) for pair in headers)
        self._content = content
        self.encoding, self.reason, self.protocol = encoding, reason, protocol
        self.history = []
        self._stream = None
        self._consumed = False
        self._close_callback = None
        if self.encoding is None:
            message = Message()
            message["content-type"] = self.get_header("content-type", "")
            self.encoding = message.get_content_charset() or "utf-8"

    def get_header(self, name, default=None):
        target = name.lower()
        return next((value for key, value in self.headers if key.lower() == target), default)

    def get_headers(self, name):
        target = name.lower()
        return [value for key, value in self.headers if key.lower() == target]

    @property
    def ok(self):
        return self.status_code < 400

    @property
    def is_redirect(self):
        return self.status_code in (301, 302, 303, 307, 308) and bool(
            self.get_header("location") or getattr(self, "_redirect_url", None))

    def raise_for_status(self):
        if 400 <= self.status_code < 600:
            raise HTTPError(f"{self.status_code} {self.reason} for url: {self.url}", response=self)

    @property
    def content(self):
        if self._stream is not None:
            self._content = b"".join(self.iter_content())
            self._stream = None
            self._consumed = False
        return self._content

    @content.setter
    def content(self, value):
        self.close()
        self._stream = None
        self._consumed = False
        self._content = value

    @property
    def text(self):
        encoding = self.encoding or "utf-8"
        try:
            codecs.lookup(encoding)
        except LookupError:
            encoding = "utf-8"
        return self.content.decode(encoding, errors="replace")

    def json(self, **kwargs):
        return json.loads(self.content, **kwargs)

    @staticmethod
    def _chunk_size(value):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("chunk_size must be a positive integer")

    def iter_content(self, chunk_size=65536):
        self._chunk_size(chunk_size)
        if self._stream is None:
            for start in range(0, len(self._content), chunk_size):
                yield self._content[start:start + chunk_size]
            return
        if self._consumed:
            raise RuntimeError("Streaming response has already been consumed")
        self._consumed = True
        try:
            while True:
                data = self._stream.stream_next()
                if data is None:
                    break
                for start in range(0, len(data), chunk_size):
                    yield data[start:start + chunk_size]
        finally:
            self.close()

    async def aiter_content(self, chunk_size=65536):
        self._chunk_size(chunk_size)
        if self._stream is None:
            for part in self.iter_content(chunk_size):
                yield part
            return
        if self._consumed:
            raise RuntimeError("Streaming response has already been consumed")
        self._consumed = True
        try:
            while True:
                data = await asyncio.to_thread(self._stream.stream_next)
                if data is None:
                    break
                for start in range(0, len(data), chunk_size):
                    yield data[start:start + chunk_size]
        finally:
            await self.aclose()

    async def aread(self):
        if self._stream is not None:
            self._content = b"".join([part async for part in self.aiter_content()])
            self._stream = None
            self._consumed = False
        return self._content

    def iter_lines(self, chunk_size=65536):
        pending = b""
        for data in self.iter_content(chunk_size):
            lines = (pending + data).split(b"\n")
            pending = lines.pop()
            for line in lines:
                yield line.rstrip(b"\r")
        if pending:
            yield pending.rstrip(b"\r")

    def save(self, destination, chunk_size=65536):
        owned = isinstance(destination, (str, bytes, os.PathLike))
        output = open(destination, "wb") if owned else destination
        try:
            for chunk in self.iter_content(chunk_size):
                output.write(chunk)
        finally:
            if owned:
                output.close()
        return destination

    def close(self):
        if self._stream is not None and not self._stream.future.done():
            self._stream.cancel()
            try:
                self._stream.future.result()
            except Exception:
                pass
        callback, self._close_callback = self._close_callback, None
        if callback:
            callback()

    async def aclose(self):
        await asyncio.to_thread(self.close)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        await self.aclose()
