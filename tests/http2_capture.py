"""Small independent TLS/HTTP2 capture peer for wire assertions."""

import socketserver
import struct

from hpack import Decoder


def read_exact(stream, length):
    data = stream.read(length)
    if len(data) != length:
        raise EOFError("Truncated HTTP/2 input")
    return data


def frame(kind, flags, stream, payload=b""):
    return len(payload).to_bytes(3, "big") + bytes((kind, flags)) + stream.to_bytes(4, "big") + payload


class CaptureHandler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(5)
            assert read_exact(self.rfile, 24) == b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"
            self.wfile.write(frame(4, 0, 0))
            settings, window, priorities = [], 0, []
            decoder = Decoder()
            decoder.max_allowed_table_size = 65536
            block, header_flags = b"", 0
            while True:
                header = read_exact(self.rfile, 9)
                length = int.from_bytes(header[:3], "big")
                kind, flags = header[3:5]
                stream = int.from_bytes(header[5:], "big") & 0x7fffffff
                payload = read_exact(self.rfile, length)
                if kind == 4 and not flags & 1:
                    settings = [struct.unpack("!HI", payload[i:i + 6]) for i in range(0, length, 6)]
                    self.wfile.write(frame(4, 1, 0))
                elif kind == 8 and stream == 0:
                    window += int.from_bytes(payload, "big") & 0x7fffffff
                elif kind == 2:
                    priorities.append(payload.hex())
                elif kind in (1, 9):
                    if kind == 1:
                        header_flags = flags
                        if flags & 8:
                            padding, payload = payload[0], payload[1:]
                            if padding:
                                payload = payload[:-padding]
                        if flags & 32:
                            payload = payload[5:]
                    block += payload
                    if not flags & 4:
                        continue
                    headers = decoder.decode(block)
                    pseudo = tuple({":method": "m", ":authority": "a", ":scheme": "s", ":path": "p"}[key]
                                   for key, _ in headers if key.startswith(":"))
                    result = {"settings": settings, "window_update": window,
                              "pseudo_header_order": pseudo,
                              "header_priority": bool(header_flags & 32),
                              "priorities": priorities, "headers": headers}
                    self.server.captures.append(result)
                    self.wfile.write(frame(1, 4, stream, b"\x88") + frame(0, 1, stream, b"ok"))
                    return
        except (EOFError, OSError):
            pass


class CaptureServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, context):
        super().__init__(("127.0.0.1", 0), CaptureHandler)
        self.captures = []
        self.socket = context.wrap_socket(self.socket, server_side=True)
