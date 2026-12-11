import json
from pathlib import Path

import pytest

from hitcronet import Client, ClientHello, InitializationError, JA3Fingerprint, JA4Fingerprint, TLSConfig
from hitcronet import available_profiles, get_profile

SAMPLE = json.loads(Path(__file__).with_name('fixtures').joinpath('chrome158-fingerprint.json').read_text())


def test_builtin_profiles():
    assert 'chrome158' in available_profiles()
    assert get_profile('chrome158') == SAMPLE
    sample = get_profile('chrome158')
    sample['ja3_text'] = 'modified'
    assert get_profile('chrome158') == SAMPLE
    assert TLSConfig.from_profile('chrome158').options() == TLSConfig.from_fingerprint(SAMPLE).options()
    with pytest.raises(ValueError, match='Unknown profile'):
        get_profile('../chrome158')


def test_browser_catalog():
    from hitcronet import HTTP2Config
    assert all(f'chrome{version}' in available_profiles() for version in range(140, 159))
    assert {'safari180', 'safari184', 'safari260'} <= set(available_profiles())
    for name in available_profiles():
        sample = get_profile(name)
        TLSConfig.from_fingerprint(sample).options()
        HTTP2Config.from_fingerprint(sample).options()
    assert get_profile('chrome140')['source']['kind'] == 'database-sample'
    assert get_profile('chrome144')['source']['kind'] == 'derived-template'
    assert get_profile('safari260')['source']['kind'] == 'compatibility-template'


@pytest.mark.parametrize('selector,prefix', [('random', ''), ('chrome-random', 'chrome'),
                                            ('safari-random', 'safari')])
def test_random_profile_selection(monkeypatch, selector, prefix):
    from hitcronet.profiles import resolve_profile
    calls = []
    def choose(names):
        calls.append(names)
        assert names and all(name.startswith(prefix) for name in names)
        return names[-1]
    monkeypatch.setattr('hitcronet.profiles._random.choice', choose)
    first = get_profile(selector)
    assert len(calls) == 1
    assert resolve_profile(first) == first
    first['user_agent'] = 'changed'
    assert get_profile(calls[0][-1])['user_agent'] != 'changed'
    assert len(calls) == 1


def test_random_session_resolves_once(monkeypatch):
    from hitcronet import Session
    calls = []
    def choose(names):
        calls.append(names)
        return 'chrome140'
    monkeypatch.setattr('hitcronet.profiles._random.choice', choose)
    with Session(random=True) as session:
        sample = session._cronet_adapter.client_options['profile']
        assert sample == get_profile('chrome140')
        assert session.headers['User-Agent'] == sample['user_agent']
        assert len(calls) == 1


def test_random_option_validation(stub_path):
    from hitcronet import Session
    for factory in (Client, Session):
        with pytest.raises(TypeError, match='random must be bool'):
            factory(stub_path, random='yes')
        with pytest.raises(ValueError, match='cannot be combined'):
            factory(stub_path, random=True, profile='chrome158')
    with pytest.raises(ValueError, match='cannot be combined'):
        Client(stub_path, random=True, tls=TLSConfig())


@pytest.mark.parametrize('options', [dict(tls=TLSConfig()), dict(ja3=SAMPLE['ja3_text']),
                                    dict(ja4=SAMPLE['ja4_ro']), dict(fingerprint=SAMPLE)])
def test_builtin_profile_conflicts(stub_path, options):
    with pytest.raises(ValueError, match='profile cannot be combined'):
        Client(stub_path, profile='chrome158', **options)


def test_supplied_ja3_and_ja3n():
    value = JA3Fingerprint.parse(SAMPLE['ja3_text'])
    assert value.hash == SAMPLE['ja3_hash']
    assert value.normalized_text == SAMPLE['ja3n_text']
    assert value.normalized_hash == SAMPLE['ja3n_hash']
    assert value.hash != value.normalized_hash
    assert value.ciphers == (4865, 4866, 4867, 49195, 49199, 49196, 49200, 52393, 52392, 49171, 49172, 156, 157, 47, 53)


def test_supplied_ja4_sorted_and_original():
    raw = JA4Fingerprint.parse(SAMPLE['ja4_r'])
    original = JA4Fingerprint.parse(SAMPLE['ja4_ro'])
    assert raw.hash == original.hash == SAMPLE['ja4']
    assert original.raw == SAMPLE['ja4_r']
    assert original.raw_original == SAMPLE['ja4_ro']
    assert raw.signature_algorithms == original.signature_algorithms


def test_profile_options():
    original = JA4Fingerprint.parse(SAMPLE['ja4_ro'])
    config = TLSConfig.from_ja3(SAMPLE['ja3_text'], signature_algorithms=original.signature_algorithms)
    profile = config.options()['hitcronet_tls_profile']
    assert profile['groups'] == [4588, 29, 23, 24]
    assert profile['extensions'][0] == 17613
    assert profile['signature_algorithms'][:3] == [0x0904, 0x0905, 0x0906]
    assert TLSConfig.from_ja4(SAMPLE['ja4_ro'], groups=(4588, 29, 23, 24)).options()['hitcronet_tls_profile'] == profile


def test_combined_fingerprint():
    expected = TLSConfig.from_ja4(SAMPLE['ja4_ro'], groups=(4588, 29, 23, 24)).options()
    assert TLSConfig.from_fingerprint(SAMPLE).options() == expected
    assert TLSConfig.from_fingerprint({'ja4_ro': SAMPLE['ja4_ro'], 'groups': (4588, 29, 23, 24)}).options() == expected
    assert TLSConfig.from_fingerprint(SAMPLE['ja3_text']).options() == TLSConfig.from_ja3(SAMPLE['ja3_text']).options()


@pytest.mark.parametrize('patch', [
    {'ja4': 't13d1517h2_000000000000_000000000000'},
    {'ja3_hash': '0' * 32},
    {'groups': (29, 23)},
    {'signature_algorithms': (0x0403,)},
    {'ja4_ro': SAMPLE['ja4_ro'].replace('1301,1302', '1302,1301')},
    {'ja4_r': SAMPLE['ja4_r'].replace('0904,0905', '0905,0904')},
])
def test_combined_fingerprint_rejects_conflicts(patch):
    with pytest.raises(ValueError, match='conflict'):
        TLSConfig.from_fingerprint(dict(SAMPLE, **patch))


def test_fingerprint_requires_raw_fields():
    with pytest.raises(ValueError, match='raw'):
        TLSConfig.from_fingerprint({'ja4': SAMPLE['ja4']})
    with pytest.raises(ValueError, match='groups'):
        TLSConfig.from_fingerprint({'ja4_ro': SAMPLE['ja4_ro']})


def test_client_fingerprint_conflict(stub_path):
    with pytest.raises(ValueError, match='cannot be combined'):
        Client(stub_path, fingerprint=SAMPLE, ja3=SAMPLE['ja3_text'])


@pytest.mark.parametrize('value', ['2450986a1992a14d292f2faac8f4c173', '771,1,2,3', '771,1-1,2,3,0',
                                  '771,65536,2,3,0', '771,1,2,3,256', 'foo,1,2,3,0'])
def test_bad_ja3(value):
    with pytest.raises(ValueError):
        JA3Fingerprint.parse(value)


@pytest.mark.parametrize('value', [SAMPLE['ja4'], SAMPLE['ja4_r'].replace('1517', '1617'),
                                  SAMPLE['ja4_ro'].replace('1517', '1518'),
                                  SAMPLE['ja4_r'].replace('0904,0905', '0904,0904')])
def test_bad_ja4(value):
    with pytest.raises(ValueError):
        JA4Fingerprint.parse(value)


def test_unsupported_and_conflicting_profiles(stub_path):
    with pytest.raises(ValueError, match='groups'):
        TLSConfig(ja4=SAMPLE['ja4_r']).options()
    with pytest.raises(ValueError, match='Unsupported extension'):
        TLSConfig(ja3=SAMPLE['ja3_text'].replace('17613-', '12345-')).options()
    with pytest.raises(ValueError, match='point format'):
        TLSConfig(ja3=SAMPLE['ja3_text'][:-1] + '1').options()
    with pytest.raises(ValueError, match='not both'):
        TLSConfig(ja3=SAMPLE['ja3_text'], ja4=SAMPLE['ja4_r']).options()
    with pytest.raises(ValueError, match='ALPN'):
        TLSConfig.from_ja4(SAMPLE['ja4_r'], groups=(29, 23), alpn=('http/1.1',)).options()
    with pytest.raises(InitializationError, match='fingerprint native patch'):
        Client(stub_path, ja3=SAMPLE['ja3_text'])


def test_grease_removed_and_order_preserved():
    ja3 = JA3Fingerprint.parse('771,2570-4867-4865,6682-13-43-51-10,10794-29-23,')
    assert ja3.text == '771,4867-4865,13-43-51-10,29-23,'


@pytest.mark.parametrize('data', [b'', b'\x16\x03\x01\x00\x01\x01', b'\x17\x03\x01\x00\x00'])
def test_clienthello_parser_rejects_invalid(data):
    with pytest.raises(ValueError):
        ClientHello.from_bytes(data)


def test_profile_registration_and_extra_tls_fields(tmp_path):
    from hitcronet import register_profile
    from hitcronet.profiles import _registered
    profile = dict(SAMPLE, key_shares=[29, 23], trust_anchors=['abcd'],
                   grease_signature_algorithms=True)
    config = TLSConfig.from_fingerprint(profile)
    assert config.options()['hitcronet_tls_profile']['key_shares'] == [29, 23]
    assert config.options()['hitcronet_tls_profile']['trust_anchors'] == [2, 171, 205]
    path = tmp_path / 'sample.json'
    path.write_text(json.dumps(profile))
    try:
        register_profile('test-sample', path)
        assert get_profile('test-sample') == profile
        with pytest.raises(ValueError, match='already exists'):
            register_profile('test-sample', profile)
    finally:
        _registered.pop('test-sample', None)
    for bad in ({'key_shares': [25]}, {'key_shares': [23, 29]},
                {'trust_anchors': ['zz']}, {'trust_anchors': ['']},
                {'grease_signature_algorithms': 1}):
        with pytest.raises((TypeError, ValueError)):
            TLSConfig.from_fingerprint(dict(SAMPLE, **bad)).options()
