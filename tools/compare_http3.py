#!/usr/bin/env python3
"""Compare installed curl_cffi with hitcronet against one local HTTP/3 peer.

Requires aioquic, h2 and curl_cffi. Uses a temporary self-signed loopback server;
verify=False is scoped to these requests. No external traffic or system changes.
Private aioquic hooks are used only for server-side wire observation.
"""
import argparse
import asyncio
import ctypes
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.metadata
import json
from pathlib import Path
import platform
import ssl
import statistics
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
# Some macOS curl_cffi builds do not link CoreFoundation explicitly. Loading the
# OS framework in this process resolves its symbols without patching the package.
if sys.platform == 'darwin':
    ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation',
                mode=ctypes.RTLD_GLOBAL)
import curl_cffi
from curl_cffi import CurlHttpVersion
from curl_cffi import requests as curl_requests
from aioquic import tls
from aioquic.asyncio import QuicConnectionProtocol, serve
from aioquic.buffer import Buffer
from aioquic.h3.connection import H3Connection
from aioquic.h3.events import HeadersReceived, DataReceived
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.logger import QuicLogger
from aioquic.quic.packet import pull_quic_transport_parameters
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import RequestReceived, StreamEnded
from hitcronet import Client


def safe(value):
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {str(k): safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe(v) for v in value]
    return value


def extension_ids(raw):
    # TLS Handshake header + legacy_version + random + session_id + cipher suites
    p = 4 + 2 + 32
    p += 1 + raw[p]
    length = int.from_bytes(raw[p:p + 2], 'big'); p += 2 + length
    p += 1 + raw[p]
    total = int.from_bytes(raw[p:p + 2], 'big'); p += 2
    end = p + total
    result = []
    while p < end:
        kind = int.from_bytes(raw[p:p + 2], 'big')
        size = int.from_bytes(raw[p + 2:p + 4], 'big')
        result.append(kind); p += 4 + size
    return result


@contextmanager
def peer(folder, payload, *, hostname='127.0.0.1', udp_enabled=True):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    from ipaddress import ip_address
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
            .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName('localhost'), x509.IPAddress(ip_address('127.0.0.1'))]), False)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = folder / 'cert.pem', folder / 'key.pem'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    records, hellos, tcp_requests = [], {}, []
    original_hello = tls.Context._server_handle_hello

    def capture_hello(context, input_buf, *args):
        start = input_buf.tell()
        try:
            hello = tls.pull_client_hello(input_buf)
            raw = input_buf.data_slice(start, input_buf.tell())
            hellos[id(context)] = {
                'cipher_suites': hello.cipher_suites,
                'extension_ids': extension_ids(raw),
                'alpn': hello.alpn_protocols,
                'supported_groups': hello.supported_groups,
                'signature_algorithms': hello.signature_algorithms,
                'key_share_groups': [entry[0] for entry in (hello.key_share or [])],
            }
        finally:
            input_buf.seek(start)
        return original_hello(context, input_buf, *args)

    tls.Context._server_handle_hello = capture_hello
    qlog = QuicLogger()

    class Protocol(QuicConnectionProtocol):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.http = H3Connection(self._quic)
            self.record = {'connection': len(records), 'requests': [], 'first_udp_bytes': None}
            records.append(self.record)
            original_params = self._quic._parse_transport_parameters

            def capture_params(data, from_session_ticket=False):
                if not from_session_ticket:
                    self.record['transport_parameters'] = safe(asdict(
                        pull_quic_transport_parameters(Buffer(data=data))))
                    buf = Buffer(data=data)
                    order = []
                    while not buf.eof():
                        kind, length = buf.pull_uint_var(), buf.pull_uint_var()
                        value = buf.pull_bytes(length)
                        order.append({'id': kind, 'length': length, 'hex': value.hex()})
                    self.record['transport_parameter_order'] = order
                return original_params(data, from_session_ticket=from_session_ticket)
            self._quic._parse_transport_parameters = capture_params

        def datagram_received(self, data, addr):
            if self.record['first_udp_bytes'] is None:
                self.record['first_udp_bytes'] = len(data)
            super().datagram_received(data, addr)

        def quic_event_received(self, event):
            self.record['quic_version'] = self._quic._version
            context = getattr(self._quic, 'tls', None)
            if context is not None and id(context) in hellos:
                self.record['client_hello'] = hellos[id(context)]
            for item in self.http.handle_event(event):
                self.record['settings'] = safe(self.http.received_settings)
                if isinstance(item, HeadersReceived):
                    headers = [(k.decode('utf8'), v.decode('utf8')) for k, v in item.headers]
                    self.record['requests'].append(headers)
                    self.http.send_headers(item.stream_id, [
                        (b':status', b'200'), (b'content-length', str(len(payload)).encode()),
                        (b'content-type', b'application/octet-stream')])
                if isinstance(item, (HeadersReceived, DataReceived)) and item.stream_ended:
                    self.http.send_data(item.stream_id, payload, end_stream=True)
                    self.transmit()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def handle(self):
            if self.connection.selected_alpn_protocol() != 'h2':
                return super().handle()
            connection = H2Connection(config=H2Configuration(client_side=False))
            connection.initiate_connection()
            self.connection.sendall(connection.data_to_send())
            pending = {}
            try:
                while True:
                    data = self.connection.recv(65536)
                    if not data:
                        return
                    for event in connection.receive_data(data):
                        if isinstance(event, RequestReceived):
                            tcp_requests.append({'protocol': 'h2', 'headers': safe(event.headers)})
                        if isinstance(event, StreamEnded):
                            connection.send_headers(event.stream_id, [
                                (':status', '200'), ('content-length', str(len(payload))),
                                ('alt-svc', f'h3=":{self.server.server_port}"; ma=60')])
                            pending[event.stream_id] = 0
                    for stream_id, offset in list(pending.items()):
                        while offset < len(payload):
                            size = min(len(payload) - offset, connection.max_outbound_frame_size,
                                       connection.local_flow_control_window(stream_id))
                            if size <= 0:
                                break
                            connection.send_data(stream_id, payload[offset:offset + size],
                                                 end_stream=offset + size == len(payload))
                            offset += size
                        if offset == len(payload):
                            del pending[stream_id]
                        else:
                            pending[stream_id] = offset
                    outbound = connection.data_to_send()
                    if outbound:
                        self.connection.sendall(outbound)
            except (OSError, ssl.SSLError):
                return

        def do_GET(self):
            tcp_requests.append({'protocol': 'http/1.1', 'path': self.path})
            self.send_response(200)
            self.send_header('Alt-Svc', f'h3=":{self.server.server_port}"; ma=60')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass
        def log_message(self, *_args):
            pass

    tcp = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    context.set_alpn_protocols(['h2', 'http/1.1'])
    tcp.socket = context.wrap_socket(tcp.socket, server_side=True)
    tcp_thread = threading.Thread(target=tcp.serve_forever, daemon=True)
    tcp_thread.start()
    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    udp_servers = []
    try:
        configuration = QuicConfiguration(is_client=False, alpn_protocols=['h3'], quic_logger=qlog)
        configuration.load_cert_chain(cert_path, key_path)
        if udp_enabled:
            async def start_udp():
                udp_servers.append(await serve(
                    '127.0.0.1', tcp.server_port, configuration=configuration,
                    create_protocol=Protocol))
                if hostname == 'localhost':
                    udp_servers.append(await serve(
                        '::1', tcp.server_port, configuration=configuration,
                        create_protocol=Protocol))
            asyncio.run_coroutine_threadsafe(start_udp(), loop).result(timeout=5)
        yield f'https://{hostname}:{tcp.server_port}', records, qlog, tcp_requests
    finally:
        if udp_servers:
            async def stop():
                for server in udp_servers:
                    server.close()
                await asyncio.sleep(0.1)
            asyncio.run_coroutine_threadsafe(stop(), loop).result(timeout=5)
        tcp.shutdown(); tcp.server_close(); tcp_thread.join(5)
        loop.call_soon_threadsafe(loop.stop); loop_thread.join(5); loop.close()
        tls.Context._server_handle_hello = original_hello


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[max(0, int(len(ordered) * fraction + 0.999999) - 1)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--samples', type=int, default=30)
    parser.add_argument('--reverse', action='store_true', help='Reverse scenario order to check order effects')
    parser.add_argument('--hostname', choices=['127.0.0.1', 'localhost'], default='127.0.0.1')
    parser.add_argument('--no-udp', action='store_true', help='Advertise h3 but leave UDP unavailable')
    args = parser.parse_args()
    if args.samples < 1:
        parser.error('--samples must be positive')
    args.output.mkdir(parents=True, exist_ok=True)
    payload = b'x' * 65536
    results = {'environment': {
        'os': platform.platform(), 'machine': platform.machine(), 'python': sys.version,
        'curl_cffi': curl_cffi.__version__, 'libcurl': curl_cffi.Curl().version().decode(),
        'aioquic': importlib.metadata.version('aioquic'),
        'hitcronet_engine': 'Chromium 145.0.7632.218', 'body_bytes': len(payload),
        'samples_per_scenario': args.samples, 'proxy': 'DIRECT', 'verify': False,
        'hostname': args.hostname, 'udp_available': not args.no_udp,
        'scope': 'loopback; same peer/port; HTTP/2 or HTTP/1.1 TLS discovery plus HTTP/3 UDP',
    }, 'scenarios': []}
    scenarios = [
        ('hitcronet-default', 'hit', {}),
        ('curl-default', 'curl', {}),
        ('curl-http3', 'curl', {'http_version': CurlHttpVersion.V3}),
        ('curl-http3-only', 'curl', {'http_version': CurlHttpVersion.V3ONLY}),
        ('hitcronet-chrome142', 'hit', {'profile': 'chrome142'}),
        ('curl-chrome142-http3', 'curl', {'impersonate': 'chrome142', 'http_version': CurlHttpVersion.V3}),
    ]
    if args.reverse:
        scenarios.reverse()
    with tempfile.TemporaryDirectory() as temporary:
        with peer(Path(temporary), payload, hostname=args.hostname,
                  udp_enabled=not args.no_udp) as (url, records, qlog, tcp_requests):
            for label, backend, options in scenarios:
                row = {'label': label, 'warmup': [], 'samples': [], 'errors': []}
                results['scenarios'].append(row)
                client = (Client(proxy='DIRECT', verify=False, timeout=3, **options)
                          if backend == 'hit' else
                          curl_requests.Session(trust_env=False, verify=False, timeout=3, **options))
                try:
                    for number in range(8 + args.samples):
                        phase = 'warmup' if number < 8 else 'samples'
                        started = time.perf_counter()
                        try:
                            response = client.get(f'{url}/{label}/{number}')
                            body = response.content
                            elapsed = (time.perf_counter() - started) * 1000
                            protocol = (response.protocol if backend == 'hit' else
                                        {2: 'http/1.1', 3: 'h2', 30: 'h3'}.get(
                                            int(response.http_version), str(response.http_version)))
                            assert response.status_code == 200 and body == payload
                            row[phase].append({'ms': elapsed, 'protocol': protocol, 'status': response.status_code})
                        except Exception as error:
                            row['errors'].append({'phase': phase, 'type': type(error).__name__, 'message': str(error)})
                            break
                        if phase == 'warmup':
                            time.sleep(0.1)
                    times = [v['ms'] for v in row['samples']]
                    if times:
                        row['latency_ms'] = {'p50': statistics.median(times),
                                             'p95': percentile(times, .95), 'min': min(times)}
                    row['quic_connection_ids'] = [r['connection'] for r in records
                        if any(dict(headers).get(':path', '').startswith('/' + label + '/')
                               for headers in r['requests'])]
                finally:
                    client.close()
                print(label, 'protocols=', sorted({v['protocol'] for v in row['samples']}),
                      'latency=', row.get('latency_ms'), 'errors=', row['errors'], flush=True)
            results['connections'] = records
            results['tcp_requests'] = tcp_requests
            results['qlog'] = qlog.to_dict()
    results['qlog'] = qlog.to_dict()  # include close events
    path = args.output / 'results.json'
    path.write_text(json.dumps(safe(results), indent=2) + '\n')
    print('Wrote', path)


if __name__ == '__main__':
    main()
