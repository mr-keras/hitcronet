import json
from pathlib import Path

import pytest

from hitcronet import Client, HTTP2Config, InitializationError, requests
from test_extensions import extended_library, tls_context


SAMPLE = json.loads(Path(__file__).with_name('fixtures').joinpath('chrome158-fingerprint.json').read_text())


def test_akamai_config():
    config = HTTP2Config.from_fingerprint(SAMPLE)
    assert config.text == SAMPLE['akamai_text']
    assert config.hash == SAMPLE['akamai_hash']
    assert config.options()['hitcronet_http2_profile']['pseudo_header_order'] == 'masp'


@pytest.mark.parametrize('kwargs', [
    {'settings': [(2, 1)]}, {'settings': [(1, 1), (1, 2)]},
    {'settings': [(4, 2**31)]}, {'settings': [(5, 10)]},
    {'settings': [(False, 0)]}, {'window_update': 2**31},
    {'pseudo_header_order': 'mmsp'}, {'header_priority': 1},
])
def test_invalid_http2(kwargs):
    with pytest.raises((TypeError, ValueError)):
        HTTP2Config(**kwargs)


def test_http2_requires_new_native(stub_path, stub):
    with pytest.raises(InitializationError, match='patch v2'):
        Client(stub_path, http2=HTTP2Config())


@pytest.mark.parametrize('custom', [False, True])
def test_http2_wire(extended_library, tls_context, custom):
    from http2_capture import CaptureServer
    from test_extensions import running
    tls_context.set_alpn_protocols(['h2'])
    config = HTTP2Config(settings=((4, 1048576), (1, 32768), (2, 0), (6, 131072)),
                         window_update=1000000, pseudo_header_order=('p', 'm', 's', 'a'),
                         header_priority=False) if custom else HTTP2Config.from_fingerprint(SAMPLE)
    with running(CaptureServer(tls_context)) as server:
        with requests.Session(extended_library, proxy='DIRECT', verify=False, http2=config) as session:
            response = session.get(f'https://localhost:{server.server_address[1]}/capture', timeout=3)
            assert response.content == b'ok'
    actual = server.captures[0]
    assert actual['settings'] == list(config.settings)
    assert actual['window_update'] == config.window_update
    assert actual['pseudo_header_order'] == config.pseudo_header_order
    assert actual['header_priority'] == config.header_priority
    assert actual['priorities'] == []
    import os
    capture_dir = os.environ.get('HITCRONET_CAPTURE_DIR')
    if capture_dir:
        destination = Path(capture_dir)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / ('http2-custom.json' if custom else 'http2-chrome158.json')).write_text(
            json.dumps({'expected': config.options(), 'actual': actual, 'matched': True}, indent=2) + '\n')


@pytest.mark.parametrize('profile', ['chrome140', 'chrome152', 'safari180', 'safari184', 'safari260', 'random'])
def test_browser_profile_http2_wire(extended_library, tls_context, profile):
    from http2_capture import CaptureServer
    from test_extensions import running
    tls_context.set_alpn_protocols(['h2'])
    with running(CaptureServer(tls_context)) as server:
        with requests.Session(extended_library, proxy='DIRECT', verify=False, profile=profile) as session:
            sample = session._cronet_adapter.client_options['profile']
            expected = HTTP2Config.from_fingerprint(sample)
            response = session.get(f'https://localhost:{server.server_address[1]}/capture', timeout=3)
            assert response.content == b'ok'
            assert session.headers['User-Agent'] == sample['user_agent']
    actual = server.captures[0]
    assert actual['settings'] == list(expected.settings)
    assert actual['window_update'] == expected.window_update
    assert actual['pseudo_header_order'] == expected.pseudo_header_order
    assert actual['header_priority'] == expected.header_priority
