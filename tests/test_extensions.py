"""End-to-end checks for the optional, rebuilt Chromium 145 extensions."""

import asyncio
import base64
import ctypes
import hashlib
import json
import select
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hitcronet import AsyncClient, Client, ClientHello, JA4Fingerprint, RequestError, TLSConfig, WebSocketClosed, available_profiles, requests


FINGERPRINT_SAMPLE = json.loads(Path(__file__).with_name('fixtures').joinpath('chrome158-fingerprint.json').read_text())


@pytest.fixture(params=['ja3', 'ja4_r', 'ja4_ro', 'fingerprint', 'profile'])
def sample_tls(request, extended_library):
    if not hasattr(ctypes.CDLL(extended_library), 'Cronet_HitcronetFingerprintVersion'):
        pytest.skip('Requires hitcronet fingerprint native patch')
    sample = FINGERPRINT_SAMPLE
    if request.param == 'profile':
        config = TLSConfig.from_profile('chrome158')
    elif request.param == 'fingerprint':
        config = TLSConfig.from_fingerprint(sample)
    elif request.param == 'ja3':
        signatures = JA4Fingerprint.parse(sample['ja4_ro']).signature_algorithms
        config = TLSConfig.from_ja3(sample['ja3_text'], signature_algorithms=signatures)
    else:
        config = TLSConfig.from_ja4(sample[request.param], groups=(4588, 29, 23, 24))
    return request.param, config


@pytest.fixture
def extended_library(real_library):
    if not hasattr(ctypes.CDLL(real_library), 'Cronet_WebSocket_Create'):
        pytest.skip('Requires hitcronet native extension patch')
    return real_library


@contextmanager
def running(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def tls_context(tmp_path):
    openssl = shutil.which('openssl')
    if not openssl:
        pytest.skip('OpenSSL command required to generate a local test certificate')
    cert, key = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    subprocess.run([openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-keyout', str(key), '-out', str(cert), '-days', '1',
                    '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1,DNS:localhost'],
                   check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise EOFError
    return data


class EchoHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.headers.get('Upgrade', '').lower() != 'websocket':
            body = json.dumps(dict(self.headers)).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        key = self.headers['Sec-WebSocket-Key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
        accept = base64.b64encode(hashlib.sha1(key.encode()).digest()).decode()
        self.send_response(101)
        self.send_header('Upgrade', 'websocket')
        self.send_header('Connection', 'Upgrade')
        self.send_header('Sec-WebSocket-Accept', accept)
        if self.headers.get('Sec-WebSocket-Protocol'):
            self.send_header('Sec-WebSocket-Protocol', self.headers['Sec-WebSocket-Protocol'].split(',')[0].strip())
        self.end_headers()
        try:
            while True:
                first, second = read_exact(self.rfile, 2)
                opcode, size = first & 15, second & 127
                if size == 126:
                    size = struct.unpack('!H', read_exact(self.rfile, 2))[0]
                elif size == 127:
                    size = struct.unpack('!Q', read_exact(self.rfile, 8))[0]
                mask = read_exact(self.rfile, 4) if second & 128 else b'\0' * 4
                data = read_exact(self.rfile, size)
                data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
                out_opcode = 10 if opcode == 9 else opcode
                frame = bytes([128 | out_opcode])
                frame += bytes([len(data)]) if len(data) < 126 else b'\x7e' + struct.pack('!H', len(data)) if len(data) < 65536 else b'\x7f' + struct.pack('!Q', len(data))
                self.wfile.write(frame + data)
                self.wfile.flush()
                if opcode == 8:
                    break
        except (EOFError, OSError):
            pass
        self.close_connection = True


@pytest.fixture
def echo_server():
    with running(ThreadingHTTPServer(('127.0.0.1', 0), EchoHandler)) as server:
        yield server.server_port


@pytest.fixture
def secure_server(tls_context):
    server = ThreadingHTTPServer(('127.0.0.1', 0), EchoHandler)
    server.socket = tls_context.wrap_socket(server.socket, server_side=True)
    with running(server):
        yield server.server_port


def test_websocket_messages_and_cleanup(extended_library, echo_server):
    with Client(extended_library, proxy='DIRECT') as client:
        with client.websocket(f'ws://127.0.0.1:{echo_server}/', subprotocols=['echo'], headers={'X-Test': 'yes'}) as ws:
            assert ws.protocol == 'echo'
            for message in ['你好', b'\x00\xff', '', b'', b'x' * 100000]:
                ws.send(message)
                assert ws.recv(timeout=3) == message
        assert not client._core._websockets
        with pytest.raises(WebSocketClosed):
            ws.recv()
        ws = client.websocket(f'ws://127.0.0.1:{echo_server}/')
    assert ws._handle is None


def test_certificate_verification_http_and_websocket(extended_library, secure_server):
    https = f'https://127.0.0.1:{secure_server}/'
    wss = f'wss://127.0.0.1:{secure_server}/'
    with Client(extended_library, proxy='DIRECT', timeout=3) as client:
        with pytest.raises(RequestError):
            client.get(https)
        with pytest.raises(RequestError):
            client.websocket(wss)
    with Client(extended_library, proxy='DIRECT', verify=False, timeout=3) as client:
        assert client.get(https).status_code == 200
        with client.websocket(wss) as ws:
            ws.send('secure echo')
            assert ws.recv(timeout=3) == 'secure echo'


def test_async_websocket(extended_library, echo_server):
    async def run():
        async with AsyncClient(extended_library, proxy='DIRECT') as client:
            async with await client.websocket(f'ws://127.0.0.1:{echo_server}/') as ws:
                await ws.send('async echo')
                assert await ws.recv(timeout=3) == 'async echo'
            ws = await client.websocket(f'ws://127.0.0.1:{echo_server}/')
            task = asyncio.create_task(ws.recv())
            await asyncio.sleep(0.02)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not client._core._websockets
    asyncio.run(run(), debug=True)


def test_async_cancel_websocket_connection(extended_library):
    class PendingHandler(socketserver.StreamRequestHandler):
        def handle(self):
            self.server.release.wait(3)

    with running(SocksServer(('127.0.0.1', 0), PendingHandler)) as server:
        server.release = threading.Event()

        async def run():
            async with AsyncClient(extended_library, proxy='DIRECT') as client:
                task = asyncio.create_task(client.websocket(f'ws://127.0.0.1:{server.server_address[1]}/'))
                await asyncio.sleep(0.03)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert not client._core._websockets
        try:
            asyncio.run(run(), debug=True)
        finally:
            server.release.set()


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):
        pass

    def authenticate(self):
        expected = 'Basic ' + base64.b64encode(b'user:p@ss:word').decode()
        if self.headers.get('Proxy-Authorization') == expected:
            return True
        self.send_response(407)
        self.send_header('Proxy-Authenticate', 'Basic realm="hitcronet"')
        self.send_header('Content-Length', '0')
        self.end_headers()
        return False

    def do_GET(self):
        if not self.authenticate():
            return
        body = json.dumps({'via': 'http-proxy', 'url': self.path}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self):
        if not self.authenticate():
            return
        host, port = self.path.rsplit(':', 1)
        with socket.create_connection((host, int(port)), timeout=3) as target:
            self.send_response(200, 'Connection established')
            self.end_headers()
            self.wfile.flush()
            sockets = (self.connection, target)
            while True:
                ready, _, _ = select.select(sockets, [], [], 3)
                if not ready:
                    return
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    (target if source is self.connection else self.connection).sendall(data)


def test_http_proxy_auth_and_connect(extended_library, secure_server):
    with running(ThreadingHTTPServer(('127.0.0.1', 0), ProxyHandler)) as proxy:
        url = f'http://user:p%40ss%3Aword@127.0.0.1:{proxy.server_port}'
        with Client(extended_library, proxy=url, verify=False, timeout=3) as client:
            assert client.get('http://example.invalid/resource').json()['via'] == 'http-proxy'
            response = client.get(f'https://127.0.0.1:{secure_server}/')
            assert response.status_code == 200
            assert 'Proxy-Authorization' not in response.json()


class SocksHandler(socketserver.StreamRequestHandler):
    def handle(self):
        version, size = read_exact(self.rfile, 2)
        assert version == 5
        methods = read_exact(self.rfile, size)
        assert 2 in methods
        self.wfile.write(b'\x05\x02')
        version, size = read_exact(self.rfile, 2)
        username = read_exact(self.rfile, size)
        size = read_exact(self.rfile, 1)[0]
        password = read_exact(self.rfile, size)
        assert version == 1 and username == b'user' and password == b'p@ss:word'
        self.wfile.write(b'\x01\x00')
        version, command, _, kind = read_exact(self.rfile, 4)
        assert version == 5 and command == 1
        target = read_exact(self.rfile, 4 if kind == 1 else 16 if kind == 4 else read_exact(self.rfile, 1)[0])
        if hasattr(self.server, 'targets'):
            self.server.targets.append((kind, target))
        read_exact(self.rfile, 2)
        self.wfile.write(b'\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x50')
        while self.rfile.readline() != b'\r\n':
            pass
        body = b'{"via":"socks5-auth"}'
        self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Length: ' + str(len(body)).encode() + b'\r\nConnection: close\r\n\r\n' + body)


class SocksServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def test_socks5_auth(extended_library):
    with running(SocksServer(('127.0.0.1', 0), SocksHandler)) as proxy:
        url = f'socks5://user:p%40ss%3Aword@127.0.0.1:{proxy.server_address[1]}'
        with Client(extended_library, proxy=url, timeout=3) as client:
            assert client.get('http://example.invalid/').json() == {'via': 'socks5-auth'}


def test_tls_client_hello_configuration(extended_library):
    hellos = []

    class HelloHandler(socketserver.StreamRequestHandler):
        def handle(self):
            _, _, _, size = struct.unpack('!BBBH', read_exact(self.rfile, 5))
            hellos.append(read_exact(self.rfile, size))

    def parse(data):
        position = 4 + 2 + 32
        position += 1 + data[position]
        size = int.from_bytes(data[position:position + 2], 'big')
        ciphers = list(struct.unpack('!' + 'H' * (size // 2), data[position + 2:position + 2 + size]))
        position += 2 + size
        position += 1 + data[position]
        total = int.from_bytes(data[position:position + 2], 'big')
        position += 2
        end = position + total
        extensions = {}
        while position < end:
            kind, size = struct.unpack('!HH', data[position:position + 4])
            extensions[kind] = data[position + 4:position + 4 + size]
            position += 4 + size
        return ciphers, extensions

    with running(SocksServer(('127.0.0.1', 0), HelloHandler)) as server:
        tls = TLSConfig(cipher_suites=('TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256',
                                       'TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384'),
                        curves=('X25519', 'P-256'), alps='old', permute_extensions=False)
        with Client(extended_library, proxy='DIRECT', tls=tls, enable_quic=False, timeout=3) as client:
            with pytest.raises(RequestError):
                client.get(f'https://127.0.0.1:{server.server_address[1]}/')
    assert hellos
    ciphers, extensions = parse(hellos[0])
    assert [value for value in ciphers if value > 0x1303 and (value & 0x0f0f) != 0x0a0a] == [0xc02f, 0xc030]
    groups = extensions[10][2:]
    groups = list(struct.unpack('!' + 'H' * (len(groups) // 2), groups))
    assert [value for value in groups if (value & 0x0f0f) != 0x0a0a] == [29, 23]
    assert 17513 in extensions and 17613 not in extensions


def test_sample_fingerprint_on_wire(extended_library, sample_tls):
    mode, config = sample_tls
    hellos = []

    class HelloHandler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(3)
            records, handshake = b'', b''
            while len(handshake) < 4 or len(handshake) < 4 + int.from_bytes(handshake[1:4], 'big'):
                header = read_exact(self.rfile, 5)
                payload = read_exact(self.rfile, int.from_bytes(header[3:5], 'big'))
                records += header + payload
                handshake += payload
            hellos.append(ClientHello.from_bytes(records))

    with running(SocksServer(('127.0.0.1', 0), HelloHandler)) as server:
        # Fresh engines avoid session reuse. localhost supplies the sample's SNI extension.
        for _ in range(3):
            previous = len(hellos)
            options = dict(profile='chrome158') if mode == 'profile' else dict(tls=config)
            with Client(extended_library, proxy='DIRECT', enable_quic=False, timeout=3, **options) as client:
                # This listener deliberately closes after ClientHello; HTTPS is checked separately.
                with pytest.raises(RequestError):
                    client.get(f'https://localhost:{server.server_address[1]}/')
            # Cronet may retry a connection closed by the capture listener.
            assert len(hellos) > previous
    for hello in hellos:
        assert hello.ja4.hash == FINGERPRINT_SAMPLE['ja4']
        assert hello.ja4.raw == FINGERPRINT_SAMPLE['ja4_r']
        assert hello.groups == (4588, 29, 23, 24)
        if mode != 'ja4_r':
            assert hello.ja3.normalized_hash == FINGERPRINT_SAMPLE['ja3n_hash']
            assert hello.ja3.text == FINGERPRINT_SAMPLE['ja3_text']
            assert hello.ja3.hash == FINGERPRINT_SAMPLE['ja3_hash']
            assert hello.ja4.raw_original == FINGERPRINT_SAMPLE['ja4_ro']


def test_sample_fingerprint_https(extended_library, sample_tls, secure_server, tls_context):
    _, config = sample_tls
    tls_context.minimum_version = ssl.TLSVersion.TLSv1_3
    with Client(extended_library, proxy='DIRECT', tls=config, enable_quic=False,
                verify=False, timeout=3) as client:
        response = client.get(f'https://localhost:{secure_server}/')
        assert response.status_code == 200


@pytest.mark.parametrize('profile', ['chrome142', 'chrome158'])
@pytest.mark.parametrize('hostname', ['127.0.0.1', 'localhost'])
def test_profile_sni_matches_origin(extended_library, secure_server, tls_context, profile, hostname):
    observed = []
    tls_context.set_servername_callback(lambda _socket, name, _context: observed.append(name))
    url = f'https://{hostname}:{secure_server}/'
    with Client(extended_library, profile=profile, proxy='DIRECT', verify=False, timeout=3) as client:
        assert client.get(url).status_code == 200
    assert observed
    assert observed[-1] == (None if hostname == '127.0.0.1' else 'localhost')
    # Omitting SNI for an IP must not also bypass certificate verification.
    with Client(extended_library, profile=profile, proxy='DIRECT', timeout=3) as verified:
        with pytest.raises(RequestError):
            verified.get(url)


def test_ip_profile_omits_only_sni_on_wire(extended_library):
    from hitcronet import get_profile
    hellos = []

    class HelloHandler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(3)
            records, handshake = b'', b''
            while len(handshake) < 4 or len(handshake) < 4 + int.from_bytes(handshake[1:4], 'big'):
                header = read_exact(self.rfile, 5)
                payload = read_exact(self.rfile, int.from_bytes(header[3:5], 'big'))
                records += header + payload
                handshake += payload
            hellos.append(ClientHello.from_bytes(records))

    with running(SocksServer(('127.0.0.1', 0), HelloHandler)) as server:
        with Client(extended_library, profile='chrome142', proxy='DIRECT', timeout=3) as client:
            with pytest.raises(RequestError):
                client.get(f'https://127.0.0.1:{server.server_address[1]}/')
    assert hellos
    raw = get_profile('chrome142')['ja3_text'].split(',')
    raw[2] = '-'.join(value for value in raw[2].split('-') if value != '0')
    for hello in hellos:
        assert hello.ja3.text == ','.join(raw)


@pytest.mark.parametrize('api', ['client', 'async', 'session', 'requests'])
@pytest.mark.parametrize('use_profile', [False, True])
def test_simple_fingerprint_api(extended_library, secure_server, api, use_profile):
    url = f'https://localhost:{secure_server}/'
    options = dict(library_path=extended_library, fingerprint=FINGERPRINT_SAMPLE,
                   proxy='DIRECT', verify=False)
    if use_profile:
        del options['fingerprint']
        options['profile'] = 'chrome158'
    def check(response):
        assert response.status_code == 200
        if use_profile:
            assert response.json()['User-Agent'] == FINGERPRINT_SAMPLE['user_agent']
    if api == 'requests':
        check(requests.get(url, **options))
    elif api == 'session':
        with requests.Session(**options) as session:
            check(session.get(url))
    elif api == 'async':
        async def run():
            async with AsyncClient(**options) as client:
                check(await client.get(url))
        asyncio.run(run())
    else:
        with Client(**options) as client:
            check(client.get(url))


def test_profile_user_agent_override(extended_library, secure_server):
    response = requests.get(f'https://localhost:{secure_server}/', library_path=extended_library,
                            profile='chrome158', user_agent='custom-client', proxy='DIRECT', verify=False)
    assert response.json()['User-Agent'] == 'custom-client'


@pytest.mark.parametrize('api', ['client', 'requests'])
def test_native_socks5h_remote_dns(extended_library, api):
    with running(SocksServer(('127.0.0.1', 0), SocksHandler)) as proxy:
        proxy.targets = []
        url = f'socks5h://user:p%40ss%3Aword@127.0.0.1:{proxy.server_address[1]}'
        if api == 'client':
            with Client(extended_library, proxy=url, timeout=3) as client:
                result = client.get('http://unresolvable.hitcronet.invalid/').json()
        else:
            with requests.Session(extended_library, proxy=url, fingerprint=FINGERPRINT_SAMPLE) as session:
                result = session.get('http://unresolvable.hitcronet.invalid/', timeout=3).json()
                assert session._cronet_adapter._clients
        assert result == {'via': 'socks5-auth'}
        assert proxy.targets == [(3, b'unresolvable.hitcronet.invalid')]


@pytest.mark.parametrize('key_shares', [[29, 23], [23, 29]])
def test_extended_tls_options_on_wire(extended_library, key_shares):
    hellos = []
    class HelloHandler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(3)
            records, handshake = b'', b''
            while len(handshake) < 4 or len(handshake) < 4 + int.from_bytes(handshake[1:4], 'big'):
                header = read_exact(self.rfile, 5)
                payload = read_exact(self.rfile, int.from_bytes(header[3:5], 'big'))
                records += header + payload
                handshake += payload
            hellos.append(ClientHello.from_bytes(records))
    parts = FINGERPRINT_SAMPLE['ja3_text'].split(',')
    if key_shares == [23, 29]:
        parts[3] = '23-29-4588-24'
    signatures = TLSConfig.from_fingerprint(FINGERPRINT_SAMPLE).signature_algorithms
    sample = dict(ja3_text=','.join(parts), signature_algorithms=signatures,
                  key_shares=key_shares, trust_anchors=['010203', 'abcd'],
                  grease_signature_algorithms=True)
    tls = TLSConfig.from_fingerprint(sample)
    with running(SocksServer(('127.0.0.1', 0), HelloHandler)) as server:
        with Client(extended_library, tls=tls, proxy='DIRECT', timeout=3) as client:
            with pytest.raises(RequestError):
                client.get(f'https://localhost:{server.server_address[1]}/')
    assert hellos
    for hello in hellos:
        extensions = dict(hello.extension_data)
        assert extensions[51764] == b'\x00\x07\x03\x01\x02\x03\x02\xab\xcd'
        shares = extensions[51][2:]
        ids = []
        while shares:
            group, length = struct.unpack('!HH', shares[:4])
            if group & 0x0f0f != 0x0a0a:
                ids.append(group)
            shares = shares[4 + length:]
        assert ids == key_shares
        first_sig = int.from_bytes(extensions[13][2:4], 'big')
        assert first_sig & 0x0f0f == 0x0a0a


@pytest.mark.parametrize('profile', available_profiles())
def test_additional_profiles_on_wire(extended_library, profile):
    from hitcronet import get_profile
    sample = get_profile(profile)
    captured = []
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(3)
            records, handshake = b'', b''
            while len(handshake) < 4 or len(handshake) < 4 + int.from_bytes(handshake[1:4], 'big'):
                header = read_exact(self.rfile, 5)
                payload = read_exact(self.rfile, int.from_bytes(header[3:5], 'big'))
                records += header + payload
                handshake += payload
            captured.append(ClientHello.from_bytes(records))
    with running(SocksServer(('127.0.0.1', 0), Handler)) as server:
        with Client(extended_library, proxy='DIRECT', profile=profile, timeout=3) as client:
            with pytest.raises(RequestError):
                client.get(f'https://localhost:{server.server_address[1]}/')
    assert captured
    for hello in captured:
        assert hello.ja3.text == sample['ja3_text']
        assert hello.ja4.raw_original == sample['ja4_ro']
