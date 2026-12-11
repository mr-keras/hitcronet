"""TLS settings supported by the optional Chromium 145 native patch."""

from dataclasses import dataclass
from collections.abc import Mapping
import re


@dataclass(frozen=True)
class TLSConfig:
    # Cipher ordering applies to TLS 1.2; TLS 1.3 uses BoringSSL defaults.
    cipher_suites: tuple = ()
    curves: tuple = ()
    alps: str = None
    permute_extensions: bool = True

    # Raw strings, never JA3 MD5 or JA4 SHA-256 hashes.
    ja3: str = None
    ja4: str = None
    groups: tuple = ()
    signature_algorithms: tuple = ()
    alpn: tuple = ("h2", "http/1.1")
    key_shares: tuple = ()
    trust_anchors: tuple = ()
    grease_signature_algorithms: bool = False

    @classmethod
    def from_ja3(cls, value, **kwargs):
        return cls(ja3=value, **kwargs)

    @classmethod
    def from_ja4(cls, value, *, groups, **kwargs):
        # JA4 does not contain supported-group IDs. Require them explicitly.
        return cls(ja4=value, groups=groups, **kwargs)

    @classmethod
    def from_profile(cls, name):
        """Load only the TLS settings of a built-in profile."""
        from .profiles import get_profile
        return cls.from_fingerprint(get_profile(name))

    @classmethod
    def from_fingerprint(cls, value):
        """Build a TLS profile from a raw JA3 string or a fingerprint mapping.

        Mappings accept ja3_text/ja3, ja4_ro/ja4_r/ja4, groups,
        signature_algorithms and alpn. Hashes alone cannot define a profile.
        When both raw formats are supplied, JA3 supplies wire order and groups;
        JA4 supplies signature algorithms and is checked for consistency.
        """
        from .fingerprint import JA3Fingerprint, JA4Fingerprint, alpn_code

        if isinstance(value, str):
            config = cls.from_ja3(value) if not value.startswith('t') else cls(ja4=value)
            config.options()
            return config
        if not isinstance(value, Mapping):
            raise TypeError('fingerprint must be a raw string or a mapping')
        ja3_value = value.get('ja3_text') or value.get('ja3')
        # Detection services often include the JA4 hash alongside raw forms.
        raw_ja4 = []
        for key in ('ja4_ro', 'ja4_r', 'ja4'):
            item = value.get(key)
            if not item:
                continue
            if key == 'ja4' and isinstance(item, str) and re.fullmatch(
                    r't(?:12|13)[di][0-9]{4}[A-Za-z0-9]{2}_[0-9a-f]{12}_[0-9a-f]{12}', item):
                continue
            raw_ja4.append(JA4Fingerprint.parse(item))
        ja4 = raw_ja4[0] if raw_ja4 else None
        if not ja3_value and ja4 is None:
            raise ValueError('fingerprint requires raw ja3_text, ja4_ro or ja4_r; hashes cannot be decoded')
        ja3 = JA3Fingerprint.parse(ja3_value) if ja3_value else None
        groups = _sequence(value.get('groups', ()), 'groups')
        signatures = _sequence(value.get('signature_algorithms', ()), 'signature_algorithms')
        if ja4 is not None:
            if signatures and signatures != ja4.signature_algorithms:
                raise ValueError('signature_algorithms conflicts with JA4')
            signatures = ja4.signature_algorithms
        alpn = tuple(value.get('alpn', ('h2', 'http/1.1')))
        if isinstance(value.get('alpn'), str):
            raise ValueError('alpn must be a sequence of protocol names')
        extra = {key: value[key] for key in ("key_shares", "trust_anchors", "grease_signature_algorithms") if key in value}
        if ja3 is not None:
            config = cls.from_ja3(ja3.text, groups=groups, signature_algorithms=signatures, alpn=alpn, **extra)
        else:
            config = cls.from_ja4(ja4.raw_original, groups=groups, alpn=alpn, **extra)
        profile = config._profile()
        version = '13' if profile['max_version'] == 0x0304 else '12'
        extensions = profile['extensions']
        prefix = (f't{version}{"d" if 0 in extensions else "i"}'
                  f'{min(len(profile["ciphers"]), 99):02d}{min(len(extensions), 99):02d}'
                  f'{alpn_code(profile["alpn"])}')
        actual = JA4Fingerprint(prefix, tuple(profile['ciphers']), tuple(extensions),
                                tuple(profile['signature_algorithms']))
        for expected in raw_ja4:
            if actual.raw != expected.raw:
                raise ValueError('JA3/JA4 fingerprint fields conflict')
        if value.get('ja4_ro') and actual.raw_original != JA4Fingerprint.parse(value['ja4_ro']).raw_original:
            raise ValueError('ja4_ro conflicts with the original fingerprint order')
        if value.get('ja4') and value['ja4'] not in (actual.hash, actual.raw, actual.raw_original):
            raise ValueError('ja4 conflicts with the raw fingerprint')
        if ja3 is not None:
            for key, expected in (('ja3_hash', ja3.hash), ('ja3n_hash', ja3.normalized_hash)):
                if value.get(key) and value[key] != expected:
                    raise ValueError(f'{key} conflicts with the raw fingerprint')
        return config

    @property
    def has_fingerprint(self):
        return self.ja3 is not None or self.ja4 is not None

    def _profile(self):
        from .fingerprint import JA3Fingerprint, JA4Fingerprint, alpn_code
        if self.ja3 is not None and self.ja4 is not None:
            raise ValueError("Use one raw JA3 or JA4 profile, not both")
        if self.cipher_suites or self.curves or self.alps is not None:
            raise ValueError("Raw fingerprints cannot be combined with cipher_suites, curves or alps")
        alpn = tuple(self.alpn)
        if isinstance(self.alpn, str) or any(not isinstance(p, str) or not p or not p.isascii() or
                                             len(p) > 255 or "\x00" in p for p in alpn):
            raise ValueError("alpn must contain non-empty ASCII protocol names")
        if len(set(alpn)) != len(alpn):
            raise ValueError("Duplicate ALPN protocol")
        groups = _sequence(self.groups, "groups")
        signatures = _sequence(self.signature_algorithms, "signature_algorithms")
        if self.ja3 is not None:
            parsed = JA3Fingerprint.parse(self.ja3)
            if parsed.version != 771:
                raise ValueError("This build supports JA3 legacy ClientHello version 771 only")
            if groups and groups != parsed.groups:
                raise ValueError("groups conflicts with the JA3 group list")
            groups = parsed.groups
            ciphers, extensions = parsed.ciphers, parsed.extensions
            if parsed.point_formats != ((0,) if 11 in extensions else ()):
                raise ValueError("Only the uncompressed EC point format (0) is supported")
            maximum = 0x0304 if 43 in extensions else 0x0303
            signatures = signatures or (_DEFAULT_SIGNATURES if 13 in extensions else ())
        else:
            parsed = JA4Fingerprint.parse(self.ja4)
            ciphers, extensions = parsed.ciphers, parsed.extensions
            maximum = 0x0304 if parsed.prefix[1:3] == "13" else 0x0303
            if signatures and signatures != parsed.signature_algorithms:
                raise ValueError("signature_algorithms conflicts with JA4")
            signatures = parsed.signature_algorithms
            if 10 in extensions and not groups:
                raise ValueError("JA4 omits groups; supply groups=(...) from the ClientHello or JA3")
            if 16 in extensions and alpn_code(alpn) != parsed.prefix[8:]:
                raise ValueError("ALPN does not match the JA4 prefix; pass alpn=(...)")
        _check_supported(ciphers, _PROFILE_CIPHERS, "cipher")
        _check_supported(extensions, _PROFILE_EXTENSIONS, "extension")
        _check_supported(groups, _PROFILE_GROUPS, "group")
        _check_supported(signatures, _PROFILE_SIGNATURES, "signature algorithm")
        if not ciphers or not extensions:
            raise ValueError("A fingerprint must contain ciphers and extensions")
        if (10 in extensions) != bool(groups):
            raise ValueError("groups conflicts with extension 10")
        if (13 in extensions) != bool(signatures):
            raise ValueError("signature_algorithms conflicts with extension 13")
        if 17513 in extensions and 17613 in extensions:
            raise ValueError("Choose one ALPS extension codepoint")
        if (17513 in extensions or 17613 in extensions) and (16 not in extensions or 'h2' not in alpn):
            raise ValueError("ALPS requires extension 16 and h2 ALPN")
        if maximum == 0x0304 and (not {13, 43, 51}.issubset(extensions) or not groups):
            raise ValueError("TLS 1.3 profiles require signature_algorithms, supported_versions, key_share and groups")
        if maximum == 0x0303 and any(value in (43, 45, 51) for value in extensions):
            raise ValueError("TLS 1.2-only profiles cannot include TLS 1.3 extensions")
        if any(value in (4865, 4866, 4867) for value in ciphers) and maximum != 0x0304:
            raise ValueError("TLS 1.3 ciphers require supported_versions")
        shares = _sequence(self.key_shares, "key_shares")
        if any(group not in groups for group in shares):
            raise ValueError("key_shares must be present in groups")
        if shares != tuple(group for group in groups if group in shares):
            raise ValueError("key_shares must follow the supported groups order")
        if shares and 51 not in extensions:
            raise ValueError("key_shares requires extension 51")
        if type(self.grease_signature_algorithms) is not bool:
            raise TypeError("grease_signature_algorithms must be bool")
        anchors = []
        if isinstance(self.trust_anchors, (str, bytes)):
            raise TypeError("trust_anchors must be a sequence of hex strings")
        for anchor in self.trust_anchors:
            try:
                encoded = bytes.fromhex(anchor)
            except (ValueError, TypeError) as exc:
                raise ValueError("trust_anchors must contain hex strings") from exc
            if not 1 <= len(encoded) <= 255:
                raise ValueError("Each trust anchor ID must contain 1 to 255 bytes")
            anchors.extend([len(encoded), *encoded])
        if len(anchors) > 65535 or (anchors and 51764 not in extensions):
            raise ValueError("trust_anchors requires extension 51764 and at most 65535 bytes")
        return {"key_shares": list(shares), "trust_anchors": anchors,
                "grease_signature_algorithms": self.grease_signature_algorithms,
                "ciphers": list(ciphers), "extensions": list(extensions), "groups": list(groups),
                "signature_algorithms": list(signatures), "max_version": maximum,
                "alpn": list(alpn) if 16 in extensions else []}

    def options(self):
        if self.has_fingerprint:
            return {"hitcronet_tls_profile": self._profile()}
        if self.key_shares or self.trust_anchors or self.grease_signature_algorithms:
            raise ValueError("key_shares, trust_anchors and grease_signature_algorithms require a raw fingerprint")
        if self.groups or self.signature_algorithms or self.alpn != ("h2", "http/1.1"):
            raise ValueError("groups, signature_algorithms and alpn require a raw fingerprint")
        suites = tuple(self.cipher_suites)
        if isinstance(self.cipher_suites, str) or isinstance(self.curves, str):
            raise TypeError("cipher_suites and curves must be sequences of names")
        supported = {
            "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256", "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384",
            "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256", "TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA",
            "TLS_ECDHE_ECDSA_WITH_AES_256_CBC_SHA", "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
            "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384", "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256",
            "TLS_ECDHE_RSA_WITH_AES_128_CBC_SHA", "TLS_ECDHE_RSA_WITH_AES_256_CBC_SHA",
            "TLS_RSA_WITH_AES_128_GCM_SHA256", "TLS_RSA_WITH_AES_256_GCM_SHA384",
            "TLS_RSA_WITH_AES_128_CBC_SHA", "TLS_RSA_WITH_AES_256_CBC_SHA",
        }
        if any(name not in supported for name in suites):
            raise ValueError("Unsupported TLS 1.2 cipher suite; TLS 1.3 cipher ordering is unavailable")
        curves = tuple(self.curves)
        if any(name not in ("X25519MLKEM768", "X25519", "P-256", "P-384", "SECP256R1", "SECP384R1") for name in curves):
            raise ValueError("Unsupported TLS curve")
        if self.alps not in (None, "new", "old"):
            raise ValueError("alps must be None, 'new' or 'old'")
        if not isinstance(self.permute_extensions, bool):
            raise TypeError("permute_extensions must be bool")
        extensions = ["permute_extensions" if self.permute_extensions else "no_permute_extensions"]
        if self.alps:
            extensions.append("application_settings" if self.alps == "new" else "application_settings_old")
        return {"tls_cipher_suites": list(suites), "tls_curves": list(curves), "tls_extensions": extensions}


# IDs implemented by this BoringSSL build. Unknown values must not be silently
# skipped because doing so changes the fingerprint.
_PROFILE_CIPHERS = frozenset((10, 47, 53, 156, 157, 4865, 4866, 4867,
                             49161, 49162, 49171, 49172, 49187, 49191,
                             49195, 49196, 49199, 49200, 52392, 52393))
_PROFILE_EXTENSIONS = frozenset((0, 5, 10, 11, 13, 16, 18, 21, 23, 27, 35,
                                43, 45, 51, 17513, 17613, 51764, 65037, 65281))
_PROFILE_GROUPS = frozenset((23, 24, 25, 29, 4588, 25497, 512))
_DEFAULT_SIGNATURES = (0x0403, 0x0804, 0x0401, 0x0503, 0x0805, 0x0501, 0x0806, 0x0601)
_PROFILE_SIGNATURES = frozenset(_DEFAULT_SIGNATURES + (0x0402, 0x0502, 0x0602, 0x0807,
                                                      0x0809, 0x080a, 0x080b, 0x0904, 0x0905, 0x0906))


def _sequence(value, name):
    if isinstance(value, str):
        raise TypeError(f'{name} must be a sequence')
    result = tuple(value)
    if any(isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 65535 for item in result):
        raise ValueError(f'{name} must contain integer IDs from 0 to 65535')
    if len(set(result)) != len(result):
        raise ValueError(f'{name} cannot contain duplicate IDs')
    return result


def _check_supported(values, supported, name):
    unknown = set(values) - supported
    if unknown:
        raise ValueError(f'Unsupported {name} IDs: ' + ', '.join(str(value) for value in sorted(unknown)))
