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
