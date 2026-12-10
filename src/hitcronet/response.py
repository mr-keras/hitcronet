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
        self.retry_count = 0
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

    def _line_decoder(self, decode_unicode, delimiter):
        if delimiter is not None and (not isinstance(delimiter, (str, bytes)) or not delimiter):
            raise ValueError("delimiter must be a non-empty str or bytes")
        if decode_unicode:
            try:
                decoder = codecs.getincrementaldecoder(self.encoding or "utf-8")(errors="replace")
            except LookupError:
                decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            separator = delimiter.decode(self.encoding or "utf-8") if isinstance(delimiter, bytes) else delimiter
        else:
            decoder = None
            separator = delimiter.encode(self.encoding or "utf-8") if isinstance(delimiter, str) else delimiter
        return _Lines(decoder, separator)

    def iter_lines(self, chunk_size=65536, decode_unicode=False, delimiter=None):
        lines = self._line_decoder(decode_unicode, delimiter)
        chunks = self.iter_content(chunk_size)
        try:
            for data in chunks:
                yield from lines.feed(data)
            yield from lines.feed(b"", final=True)
        finally:
            chunks.close()

    async def aiter_lines(self, chunk_size=65536, decode_unicode=False, delimiter=None):
        lines = self._line_decoder(decode_unicode, delimiter)
        chunks = self.aiter_content(chunk_size)
        try:
            async for data in chunks:
                for line in lines.feed(data):
                    yield line
            for line in lines.feed(b"", final=True):
                yield line
        finally:
            await chunks.aclose()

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


class _Lines:
    """Incrementally decode text and preserve delimiters split across reads."""

    def __init__(self, decoder, separator):
        self.decoder = decoder
        self.separator = separator
        self.pending = "" if decoder else b""

    def feed(self, data, final=False):
        self.pending += self.decoder.decode(data, final=final) if self.decoder else data
        separator = self.separator
        if separator is None:
            separator = "\n" if self.decoder else b"\n"
        parts = self.pending.split(separator)
        self.pending = parts.pop()
        for line in parts:
            if self.separator is None:
                cr = "\r" if self.decoder else b"\r"
                line = line[:-1] if line.endswith(cr) else line
            yield line
        if final and self.pending:
            yield self.pending
            self.pending = "" if self.decoder else b""
