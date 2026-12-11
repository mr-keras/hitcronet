"""Local HTTP/3 integration checks with an independent aioquic peer."""

import asyncio
import json
import ssl
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hitcronet import AsyncClient, Client, RequestError, requests
from test_extensions import extended_library, running


@contextmanager
def http3_server(tmp_path, *, udp=True, hostname='127.0.0.1'):
    from aioquic.asyncio import QuicConnectionProtocol, serve
    from aioquic.h3.connection import H3Connection
    from aioquic.h3.events import DataReceived, HeadersReceived
    from aioquic.quic.configuration import QuicConfiguration
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from datetime import datetime, timedelta, timezone
    from ipaddress import ip_address

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
                   .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([
                       x509.DNSName('localhost'), x509.IPAddress(ip_address('127.0.0.1'))]), False)
                   .sign(key, hashes.SHA256()))
    cert_path, key_path = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    requests = []

    class Protocol(QuicConnectionProtocol):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.http = H3Connection(self._quic)

        def quic_event_received(self, event):
            for item in self.http.handle_event(event):
                if isinstance(item, HeadersReceived):
                    requests.append(item.headers)
                    self.http.send_headers(item.stream_id, [
                        (b':status', b'200'), (b'content-type', b'text/plain')])
                if isinstance(item, (HeadersReceived, DataReceived)) and item.stream_ended:
                    self.http.send_data(item.stream_id, b'local-http3-ok', end_stream=True)
                    self.transmit()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Alt-Svc', f'h3=":{self.server.server_port}"; ma=60')
            self.send_header('Content-Length', '12')
            self.end_headers()
            self.wfile.write(b'local-tcp-ok')

        def log_message(self, *_args):
            pass

    tcp = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert_path, key_path)
    tls.set_alpn_protocols(['http/1.1'])
    tcp.socket = tls.wrap_socket(tcp.socket, server_side=True)
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    servers = []
    try:
        configuration = QuicConfiguration(is_client=False, alpn_protocols=['h3'])
        configuration.load_cert_chain(cert_path, key_path)
        if udp:
            async def start():
                servers.append(await serve(
                    '127.0.0.1', tcp.server_port, configuration=configuration,
                    create_protocol=Protocol))
                if hostname == 'localhost':
                    # localhost can resolve to ::1 first. Serve QUIC on that
                    # address as well instead of accidentally testing a closed
                    # IPv6 port while HTTPS falls back to IPv4.
                    import errno
                    try:
                        servers.append(await serve(
                            '::1', tcp.server_port, configuration=configuration,
                            create_protocol=Protocol))
                    except OSError as error:
                        if error.errno not in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
                            raise
            asyncio.run_coroutine_threadsafe(start(), loop).result(timeout=5)
        with running(tcp):
            yield f'https://{hostname}:{tcp.server_port}/', requests
    finally:
        if servers:
            async def close():
                for server in servers:
                    server.close()
                await asyncio.sleep(0)
            asyncio.run_coroutine_threadsafe(close(), loop).result(timeout=5)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        loop.close()
        tcp.server_close()


def test_http3_verify_false_isolated(extended_library, tmp_path):
    # A successful body from the UDP-only handler distinguishes HTTP/3 from
    # the HTTPS discovery response. No system trust changes are required.
    with http3_server(tmp_path) as (url, received):
        results = []
        with Client(extended_library, proxy='DIRECT', verify=False, timeout=3) as client:
            for _ in range(10):
                response = client.get(url)
                results.append({'status': response.status_code, 'protocol': response.protocol,
                                'body': response.text})
                if response.protocol == 'h3':
                    break
                time.sleep(0.1)
            assert response.protocol == 'h3', results
            assert response.status_code == 200
            assert response.content == b'local-http3-ok'
            assert received
            # A separate default-verifying engine must still reject the same
            # self-signed certificate, even while the insecure engine is live.
            with Client(extended_library, proxy='DIRECT', timeout=3) as verified:
                with pytest.raises(RequestError):
                    verified.get(url)
            assert client.get(url).protocol == 'h3'
        (tmp_path / 'results.json').write_text(json.dumps(results, indent=2) + '\n')


def test_http3_async_and_disabled_fallback(extended_library, tmp_path):
    with http3_server(tmp_path) as (url, received):
        with Client(extended_library, proxy="DIRECT", verify=False, enable_quic=False) as client:
            assert client.get(url).content == b"local-tcp-ok"
            assert client.get(url).protocol == "http/1.1"
            assert not received

        async def run():
            async with AsyncClient(extended_library, proxy="DIRECT", verify=False, timeout=3) as client:
                for _ in range(15):
                    response = await client.get(url)
                    if response.protocol == "h3":
                        break
                    await asyncio.sleep(0.1)
                assert response.protocol == "h3"
                assert response.content == b"local-http3-ok"
                response = await client.get(url, stream=True)
                async with response:
                    assert await response.aread() == b"local-http3-ok"
                assert received

        asyncio.run(run(), debug=True)


def test_http3_requests_session(extended_library, tmp_path):
    with http3_server(tmp_path) as (url, received):
        with requests.Session(library_path=extended_library, verify=False, proxy="DIRECT") as session:
            for _ in range(15):
                response = session.get(url, timeout=3)
                if response.raw.response.protocol == "h3":
                    break
                time.sleep(0.1)
            assert response.raw.response.protocol == "h3"
            assert response.content == b"local-http3-ok"
            assert received


def test_unavailable_http3_falls_back_to_https(extended_library, tmp_path):
    with http3_server(tmp_path, udp=False) as (url, received):
        with Client(extended_library, proxy="DIRECT", verify=False, timeout=3) as client:
            for _ in range(3):
                response = client.get(url)
                assert response.content == b"local-tcp-ok"
                assert response.protocol == "http/1.1"
            assert not received


def test_http3_localhost_dual_stack(extended_library, tmp_path):
    with http3_server(tmp_path, hostname='localhost') as (url, received):
        with Client(extended_library, proxy='DIRECT', verify=False, timeout=3) as client:
            protocols = []
            for _ in range(15):
                response = client.get(url)
                protocols.append(response.protocol)
                if response.protocol == 'h3':
                    break
                time.sleep(0.1)
            assert response.protocol == 'h3', protocols
            assert response.content == b'local-http3-ok'
            assert received


def capture_quic_hellos(monkeypatch):
    """Observe decrypted QUIC CRYPTO bytes at the independent server boundary."""
    from aioquic import tls
    from hitcronet import ClientHello
    original = tls.Context._server_handle_hello
    observations = []

    def capture(context, input_buf, *args):
        start = input_buf.tell()
        try:
            hello = tls.pull_client_hello(input_buf)
            raw = input_buf.data_slice(start, input_buf.tell())
            parsed = ClientHello.from_bytes(b'\x16\x03\x01' + len(raw).to_bytes(2, 'big') + raw)
            observations.append((parsed, hello))
        finally:
            input_buf.seek(start)
        return original(context, input_buf, *args)

    monkeypatch.setattr(tls.Context, '_server_handle_hello', capture)
    return observations


def get_http3(client, url):
    protocols = []
    for _ in range(15):
        response = client.get(url)
        protocols.append(response.protocol)
        if response.protocol == 'h3':
            return response
        time.sleep(.1)
    pytest.fail(f'HTTP/3 was not negotiated: {protocols}')


def test_http3_profile_requires_native_v3(extended_library, monkeypatch):
    from hitcronet import InitializationError
    from hitcronet import client as client_module

    original = client_module.Native

    def older_native(path):
        native = original(path)
        native.HitcronetFingerprintVersion = lambda: 2
        return native

    monkeypatch.setattr(client_module, 'Native', older_native)
    with pytest.raises(InitializationError, match='QUIC TLS profiles require.*v3'):
        Client(extended_library, profile='chrome142')
    with Client(extended_library, profile='chrome142', enable_quic=False):
        pass


@pytest.mark.parametrize('ja3', [
    '771,49199,0-10-11-13-16-23-65281,29-23,0',  # TLS 1.2 only.
    '771,4865,0-10-13-43-51,29,',                 # No ALPN.
    '771,49199,0-10-13-16-43-51,29,',             # No TLS 1.3 cipher.
])
def test_http3_incompatible_profile_requires_tcp(extended_library, ja3):
    with pytest.raises(ValueError, match='QUIC TLS profiles require'):
        Client(extended_library, ja3=ja3)
    with Client(extended_library, ja3=ja3, enable_quic=False):
        pass


@pytest.mark.parametrize('name', ['chrome142', 'chrome158', 'safari180'])
@pytest.mark.parametrize('hostname', ['127.0.0.1', 'localhost'])
def test_http3_profile_clienthello(extended_library, tmp_path, monkeypatch, name, hostname):
    from hitcronet import TLSConfig
    observations = capture_quic_hellos(monkeypatch)
    expected = TLSConfig.from_profile(name).options()['hitcronet_tls_profile']
    with http3_server(tmp_path, hostname=hostname) as (url, received):
        with Client(extended_library, profile=name, proxy='DIRECT', verify=False, timeout=3) as client:
            assert get_http3(client, url).content == b'local-http3-ok'
            assert received
            parsed, hello = observations[0]
            assert parsed.ciphers == tuple(c for c in expected['ciphers'] if c in (4865, 4866, 4867))
            tcp_only = {11, 23, 35, 65281, 17513, 17613}
            extensions = tuple(e for e in expected['extensions']
                               if e not in tcp_only and (e != 0 or hostname == 'localhost')) + (57,)
            assert parsed.extensions == extensions
            assert parsed.groups == tuple(expected['groups'])
            assert parsed.signature_algorithms == tuple(expected['signature_algorithms'])
            assert parsed.alpn == (b'h3',)
            assert 0x0304 in parsed.supported_versions
            from hitcronet.fingerprint import is_grease
            shares = [entry[0] for entry in hello.key_share if not is_grease(entry[0])]
            assert shares == ([4588, 29] if expected['groups'][0] == 4588 else [expected['groups'][0]])
            # Separate engines keep certificate verification on by default.
            with Client(extended_library, profile=name, proxy='DIRECT', timeout=3) as verified:
                with pytest.raises(RequestError):
                    verified.get(url)


@pytest.mark.parametrize('key_shares', [[29], [23, 29]])
def test_http3_custom_profile_and_engine_isolation(extended_library, tmp_path, monkeypatch, key_shares):
    from hitcronet import get_profile
    from hitcronet.fingerprint import is_grease
    observations = capture_quic_hellos(monkeypatch)
    sample = get_profile('chrome158')
    # Supply a raw JA3 alone so changing ciphers is not contradictory with JA4.
    parts = sample['ja3_text'].split(',')
    parts[1] = '4867-4865-4866'
    if key_shares == [23, 29]:
        parts[3] = '23-29-4588-24'
    sample = dict(ja3_text=','.join(parts), signature_algorithms=[0x0403, 0x0804],
                  key_shares=key_shares, grease_signature_algorithms=True)
    with http3_server(tmp_path) as (url, _):
        with Client(extended_library, fingerprint=sample, proxy='DIRECT', verify=False, timeout=3) as client:
            assert get_http3(client, url).content == b'local-http3-ok'
            # A peer can request a different share in HelloRetryRequest. The
            # configured key_shares describe the initial ClientHello.
            parsed, hello = observations[0]
            assert parsed.ciphers == (4867, 4865, 4866)
            assert parsed.signature_algorithms == (0x0403, 0x0804)
            assert is_grease(hello.signature_algorithms[0])
            assert [entry[0] for entry in hello.key_share if not is_grease(entry[0])] == key_shares
        with Client(extended_library, profile='chrome142', proxy='DIRECT', verify=False, timeout=3) as client:
            assert get_http3(client, url).protocol == 'h3'
            assert observations[-1][0].ciphers == (4865, 4866, 4867)


def test_http3_signature_grease_per_connection(extended_library, tmp_path, monkeypatch):
    from hitcronet import get_profile
    from hitcronet.fingerprint import is_grease

    observations = capture_quic_hellos(monkeypatch)
    sample = dict(get_profile('chrome158'), grease_signature_algorithms=True)
    signatures, versions = [], []
    # One engine connects to fresh origins, so engine-level randomness cannot
    # satisfy the per-connection requirement. Repeated GREASE values are valid.
    with Client(extended_library, fingerprint=sample, proxy='DIRECT', verify=False, timeout=3) as client:
        for _ in range(8):
            start = len(observations)
            with http3_server(tmp_path) as (url, _):
                assert get_http3(client, url).content == b'local-http3-ok'
            assert len(observations) > start
            _, hello = observations[start]
            signature = hello.signature_algorithms[0]
            assert is_grease(signature)
            signatures.append(signature)
            versions.append(next(v for v in hello.supported_versions if is_grease(v)))
    # Eight identical draws have probability 16**-7. Also catch accidental
    # reuse of the supported_versions GREASE slot for signature_algorithms.
    assert len(set(signatures)) > 1, signatures
    assert any(s != v for s, v in zip(signatures, versions)), (signatures, versions)


def test_http3_profile_async_session_and_tcp_fallback(extended_library, tmp_path):
    async def run(url):
        async with AsyncClient(extended_library, profile='chrome142', proxy='DIRECT', verify=False, timeout=3) as client:
            for _ in range(15):
                response = await client.get(url)
                if response.protocol == 'h3':
                    break
                await asyncio.sleep(.1)
            assert response.protocol == 'h3'
            response = await client.get(url, stream=True)
            async with response:
                assert await response.aread() == b'local-http3-ok'

    with http3_server(tmp_path) as (url, _):
        asyncio.run(run(url))
        with requests.Session(library_path=extended_library, profile='chrome142', proxy='DIRECT', verify=False) as session:
            for _ in range(15):
                response = session.get(url, timeout=3)
                if response.raw.response.protocol == 'h3':
                    break
                time.sleep(.1)
            assert response.raw.response.protocol == 'h3'
    with http3_server(tmp_path, udp=False) as (url, received):
        with Client(extended_library, profile='chrome142', proxy='DIRECT', verify=False, timeout=3) as client:
            assert client.get(url).content == b'local-tcp-ok'
            assert not received
    with http3_server(tmp_path) as (url, received):
        with Client(extended_library, profile='chrome142', enable_quic=False, proxy='DIRECT', verify=False, timeout=3) as client:
            assert client.get(url).protocol == 'http/1.1'
            assert not received
