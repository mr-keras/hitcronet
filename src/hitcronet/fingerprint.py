"""JA3 and JA4 representations and strict TLS ClientHello inspection.

JA3 preserves wire order. JA3N sorts extension IDs. JA4 sorts ciphers and
extensions for its b/c hashes, but preserves signature algorithm order.
"""

import hashlib
import re
from dataclasses import dataclass


def is_grease(value):
    return value & 0x0f0f == 0x0a0a and value >> 8 == value & 0xff


def _clean(values):
    return tuple(value for value in values if not is_grease(value))


def _ids(text, separator, base, name, limit=65535):
    if not text:
        return ()
    pattern = r'[0-9]+' if base == 10 else r'[0-9a-fA-F]{4}'
    values = text.split(separator)
    if any(not re.fullmatch(pattern, item) for item in values):
        raise ValueError(f'Invalid {name} list')
    result = tuple(int(item, base) for item in values)
    if any(item > limit for item in result) or len(set(result)) != len(result):
        raise ValueError(f'{name} must contain unique IDs between 0 and {limit}')
    return _clean(result) if limit == 65535 else result


def _hex(values):
    return ','.join(f'{value:04x}' for value in values)


def _sha12(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()[:12]


def alpn_code(protocols):
    if not protocols or not protocols[0]:
        return '00'
    data = protocols[0].encode('ascii') if isinstance(protocols[0], str) else protocols[0]
    allowed = b'0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
    if data[0] in allowed and data[-1] in allowed:
        return chr(data[0]) + chr(data[-1])
    value = data.hex()
    return value[0] + value[-1]


@dataclass(frozen=True)
class JA3Fingerprint:
    version: int
    ciphers: tuple
    extensions: tuple
    groups: tuple
    point_formats: tuple

    @classmethod
    def parse(cls, value):
        if not isinstance(value, str):
            raise TypeError('JA3 must be a raw string')
        fields = value.strip().split(',')
        if len(fields) != 5:
            raise ValueError('JA3 requires five comma-separated fields; an MD5 hash cannot be decoded')
        if not re.fullmatch(r'[0-9]+', fields[0]) or int(fields[0]) > 65535:
            raise ValueError('Invalid JA3 TLS version')
        return cls(int(fields[0]), _ids(fields[1], '-', 10, 'cipher'),
                   _ids(fields[2], '-', 10, 'extension'), _ids(fields[3], '-', 10, 'group'),
                   _ids(fields[4], '-', 10, 'point format', 255))

    @property
    def text(self):
        return ','.join([str(self.version)] + ['-'.join(map(str, values)) for values in
                                              (self.ciphers, self.extensions, self.groups, self.point_formats)])

    @property
    def normalized_text(self):
        return JA3Fingerprint(self.version, self.ciphers, tuple(sorted(self.extensions)),
                              self.groups, self.point_formats).text

    @property
    def hash(self):
        return hashlib.md5(self.text.encode('ascii'), usedforsecurity=False).hexdigest()

    @property
    def normalized_hash(self):
        return hashlib.md5(self.normalized_text.encode('ascii'), usedforsecurity=False).hexdigest()


@dataclass(frozen=True)
class JA4Fingerprint:
    prefix: str
    ciphers: tuple
    extensions: tuple
    signature_algorithms: tuple = ()

    @classmethod
    def parse(cls, value):
        if not isinstance(value, str):
            raise TypeError('JA4 must be a JA4_r or JA4_ro raw string')
        fields = value.strip().split('_')
        if len(fields) not in (3, 4) or not re.fullmatch(r't(12|13)[di][0-9]{4}[A-Za-z0-9]{2}', fields[0]):
            raise ValueError('Expected TCP JA4_r or JA4_ro for TLS 1.2/1.3')
        if len(fields) == 3 and all(re.fullmatch(r'[0-9a-fA-F]{12}', item) for item in fields[1:]):
            raise ValueError('A JA4 hash cannot be decoded; pass JA4_r or JA4_ro')
        prefix = fields[0]
        ciphers = _ids(fields[1], ',', 16, 'cipher')
        extensions = _ids(fields[2], ',', 16, 'extension')
        signatures = _ids(fields[3], ',', 16, 'signature algorithm') if len(fields) == 4 else ()
        if min(len(ciphers), 99) != int(prefix[4:6]):
            raise ValueError('JA4 cipher count does not match its raw list')
        if min(len(extensions), 99) != int(prefix[6:8]):
            # Sorted JA4_r omits SNI/ALPN. JA4_ro keeps both in wire order.
            if 0 in extensions or 16 in extensions:
                raise ValueError('JA4 extension count does not match its raw list')
            extensions = tuple(sorted(extensions + ((0,) if prefix[3] == 'd' else ()) +
                                      ((16,) if prefix[8:] != '00' else ())))
        if min(len(extensions), 99) != int(prefix[6:8]):
            raise ValueError('JA4 extension count does not match its raw list')
        if (0 in extensions) != (prefix[3] == 'd'):
            raise ValueError('JA4 SNI flag conflicts with the extension list')
        if (13 in extensions) != bool(signatures):
            raise ValueError('JA4 signature algorithms conflict with extension 13')
        return cls(prefix, ciphers, extensions, signatures)

    @property
    def raw(self):
        extensions = tuple(sorted(value for value in self.extensions if value not in (0, 16)))
        result = self.prefix + '_' + _hex(sorted(self.ciphers)) + '_' + _hex(extensions)
        return result + ('_' + _hex(self.signature_algorithms) if self.signature_algorithms else '')

    @property
    def raw_original(self):
        result = self.prefix + '_' + _hex(self.ciphers) + '_' + _hex(self.extensions)
        return result + ('_' + _hex(self.signature_algorithms) if self.signature_algorithms else '')

    @property
    def hash(self):
        extensions = _hex(sorted(value for value in self.extensions if value not in (0, 16)))
        text = extensions + ('_' + _hex(self.signature_algorithms) if self.signature_algorithms else '')
        return self.prefix + '_' + (_sha12(_hex(sorted(self.ciphers))) if self.ciphers else '0' * 12) + '_' + (
            _sha12(text) if extensions else '0' * 12)


class _Reader:
    def __init__(self, data):
        self.data, self.position = bytes(data), 0

    def take(self, length):
        end = self.position + length
        if end > len(self.data):
            raise ValueError('Truncated TLS ClientHello')
        result = self.data[self.position:end]
        self.position = end
        return result

    def number(self, size):
        return int.from_bytes(self.take(size), 'big')

    def vector(self, width):
        return self.take(self.number(width))

    @property
    def remaining(self):
        return len(self.data) - self.position


def _u16(data):
    if len(data) % 2:
        raise ValueError('Invalid TLS uint16 vector')
    return tuple(int.from_bytes(data[i:i + 2], 'big') for i in range(0, len(data), 2))


@dataclass(frozen=True)
class ClientHello:
    version: int
    ciphers: tuple
    extensions: tuple
    groups: tuple
    point_formats: tuple
    signature_algorithms: tuple
    alpn: tuple
    supported_versions: tuple
    extension_data: tuple = ()

    @classmethod
    def from_bytes(cls, records):
        """Parse TLS records, including a ClientHello split across records."""
        reader = _Reader(records)
        handshake = b''
        while reader.remaining:
            if reader.number(1) != 22:
                raise ValueError('Expected TLS handshake record')
            reader.take(2)
            handshake += reader.vector(2)
            if len(handshake) >= 4 and len(handshake) >= 4 + int.from_bytes(handshake[1:4], 'big'):
                break
        reader = _Reader(handshake)
        if reader.number(1) != 1:
            raise ValueError('Expected ClientHello handshake')
        hello = _Reader(reader.vector(3))
        version = hello.number(2)
        hello.take(32)
        hello.vector(1)
        ciphers = _clean(_u16(hello.vector(2)))
        hello.vector(1)
        extensions = {}
        data = _Reader(hello.vector(2) if hello.remaining else b'')
        while data.remaining:
            key = data.number(2)
            if key in extensions:
                raise ValueError('Duplicate TLS extension')
            extensions[key] = data.vector(2)
        if hello.remaining:
            raise ValueError('Trailing bytes in ClientHello')

        def vector(key, width):
            source = _Reader(extensions[key])
            result = source.vector(width)
            if source.remaining:
                raise ValueError('Invalid TLS extension vector')
            return result

        groups = _clean(_u16(vector(10, 2))) if 10 in extensions else ()
        points = tuple(vector(11, 1)) if 11 in extensions else ()
        signatures = _clean(_u16(vector(13, 2))) if 13 in extensions else ()
        versions = _clean(_u16(vector(43, 1))) if 43 in extensions else ()
        alpn = []
        if 16 in extensions:
            protocols = _Reader(vector(16, 2))
            while protocols.remaining:
                alpn.append(protocols.vector(1))
        return cls(version, ciphers, _clean(extensions), groups, points, signatures, tuple(alpn), versions, tuple(extensions.items()))

    @property
    def ja3(self):
        return JA3Fingerprint(self.version, self.ciphers, self.extensions, self.groups, self.point_formats)

    @property
    def ja4(self):
        version = max(self.supported_versions, default=self.version)
        token = {0x0303: '12', 0x0304: '13'}.get(version, '00')
        prefix = f't{token}{"d" if 0 in self.extensions else "i"}{min(len(self.ciphers), 99):02d}{min(len(self.extensions), 99):02d}{alpn_code(self.alpn)}'
        return JA4Fingerprint(prefix, self.ciphers, self.extensions, self.signature_algorithms)
