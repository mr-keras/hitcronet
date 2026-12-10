"""Request encoding and rewindable, bounded-memory upload sources."""

import io
import json as json_module
import mimetypes
import os
import shutil
import tempfile
import uuid
from collections.abc import Mapping
from urllib.parse import urlencode


class Body:
    def __init__(self, source, owned=False):
        self.source, self.owned = source, owned
        try:
            self.start = source.tell()
            source.seek(0, os.SEEK_END)
            self.length = source.tell() - self.start
            source.seek(self.start)
        except (AttributeError, OSError, ValueError, io.UnsupportedOperation) as exc:
            raise TypeError("data must be bytes, str, form fields, or a seekable binary file") from exc
        if self.length < 0:
            raise ValueError("Upload position is beyond the end of the file")

    def rewind(self):
        self.source.seek(self.start)

    def close(self):
        if self.owned:
            self.source.close()


def _pairs(data):
    return data.items() if isinstance(data, Mapping) else data


def _quote(value):
    return str(value).replace("\r", "%0D").replace("\n", "%0A").replace('"', "%22")


def encode_body(data=None, json=None, files=None):
    if json is not None and (data is not None or files is not None):
        raise ValueError("json cannot be combined with data or files")
    # Internal pre-encoded uploads preserve PreparedRequest headers verbatim.
    if isinstance(data, Body) and files is None and json is None:
        return data, None
    if files is not None:
        boundary = uuid.uuid4().hex
        source = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
        try:
            def field(name, value, filename=None, content_type=None):
                source.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{_quote(name)}\"".encode())
                if filename is not None:
                    source.write(f'; filename="{_quote(filename)}"'.encode())
                if content_type:
                    if "\r" in content_type or "\n" in content_type:
                        raise ValueError("Invalid multipart content type")
                    source.write(f"\r\nContent-Type: {content_type}".encode())
                source.write(b"\r\n\r\n")
                if hasattr(value, "read"):
                    shutil.copyfileobj(value, source, length=65536)
                else:
                    source.write(value.encode() if isinstance(value, str) else bytes(value))
                source.write(b"\r\n")

            if data is not None:
                for key, value in _pairs(data):
                    for item in value if isinstance(value, (list, tuple)) else [value]:
                        if item is not None:
                            field(key, str(item))
            for key, item in _pairs(files):
                if isinstance(item, tuple):
                    if len(item) not in (2, 3):
                        raise ValueError("files tuples must contain (filename, file[, content_type])")
                    filename, value = item[:2]
                    content_type = item[2] if len(item) == 3 else None
                else:
                    value = item
                    filename = os.path.basename(str(getattr(item, "name", key)))
                    content_type = None
                content_type = content_type or mimetypes.guess_type(str(filename))[0] or "application/octet-stream"
                field(key, value, filename, content_type)
            source.write(f"--{boundary}--\r\n".encode())
            source.seek(0)
            return Body(source, owned=True), f"multipart/form-data; boundary={boundary}"
        except BaseException:
            source.close()
            raise
    if json is not None:
        data = json_module.dumps(json, ensure_ascii=False, allow_nan=False).encode("utf-8")
        content_type = "application/json"
    elif data is None:
        return None, None
    elif isinstance(data, (Mapping, list, tuple)):
        fields = []
        for key, value in _pairs(data):
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                value = [item for item in value if item is not None]
            fields.append((key, value))
        data = urlencode(fields, doseq=True).encode()
        content_type = "application/x-www-form-urlencoded"
    else:
        content_type = "application/octet-stream"
    if isinstance(data, str):
        data = data.encode("utf-8")
    if isinstance(data, (bytes, bytearray, memoryview)):
        return Body(io.BytesIO(bytes(data)), owned=True), content_type
    return Body(data), content_type
