"""Snapshot safety and restore checks using small real directory trees."""

import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

NATIVE = Path(__file__).resolve().parents[1] / 'native'
spec = importlib.util.spec_from_file_location('hitcronet_snapshots', NATIVE / 'snapshots.py')
snapshots = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(NATIVE))
try:
    spec.loader.exec_module(snapshots)
finally:
    sys.path.pop(0)


@pytest.fixture
def snapshot_tree(tmp_path):
    source = tmp_path / 'src'
    output = source / 'out/test'
    output.mkdir(parents=True)
    (output / 'args.gn').write_text('target_os="mac"\ntarget_cpu="arm64"\n')
    (output / 'object.o').write_bytes(b'object')
    data = {'chromium_revision': 'a', 'boringssl_revision': 'b', 'patch_sha256': 'c'}
    return source, output, tmp_path / 'cache', data


def test_snapshot_roundtrip(snapshot_tree):
    source, output, cache, data = snapshot_tree
    report = snapshots.save(source, output, 'macos-arm64', cache, data)
    assert report['files'] == 2
    original = output.rename(output.with_name('original'))
    snapshots.restore(source, output, 'macos-arm64', cache / report['key'], data)
    assert (output / 'object.o').read_bytes() == b'object'
    assert (original / 'object.o').read_bytes() == b'object'
    with pytest.raises(snapshots.build.BuildError, match='Refusing to replace'):
        snapshots.restore(source, output, 'macos-arm64', cache / report['key'], data)


def test_snapshot_rejects_other_patch_and_target(snapshot_tree):
    source, output, cache, data = snapshot_tree
    report = snapshots.save(source, output, 'macos-arm64', cache, data)
    output.rename(output.with_name('original'))
    for target, expected in [('macos-arm64', dict(data, patch_sha256='changed')),
                              ('macos-x64', data)]:
        with pytest.raises(snapshots.build.BuildError, match='does not match'):
            snapshots.restore(source, output, target, cache / report['key'], expected)
        assert not output.exists()


def test_snapshot_rejects_nested_cache(snapshot_tree):
    source, output, _, data = snapshot_tree
    with pytest.raises(snapshots.build.BuildError, match='outside'):
        snapshots.save(source, output, 'macos-arm64', output / 'cache', data)


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX process listing')
@pytest.mark.parametrize('busy', [False, True])
def test_snapshot_process_listing_non_utf8(tmp_path, monkeypatch, busy):
    output = tmp_path / 'build-\udcff'
    listing = b'python python unrelated-\xff\n'
    if busy:
        listing += b'ninja ninja -C ' + snapshots.os.fsencode(output) + b'\n'
    check_output = snapshots.subprocess.check_output

    def process_listing(command, **kwargs):
        assert command == ['ps', '-axo', 'comm=,args=']
        return check_output([sys.executable, '-c',
                             f'import sys; sys.stdout.buffer.write({listing!r})'], **kwargs)

    monkeypatch.setattr(snapshots.subprocess, 'check_output', process_listing)
    if busy:
        with pytest.raises(snapshots.build.BuildError, match='Build is running'):
            snapshots.assert_idle(output)
    else:
        snapshots.assert_idle(output)


@pytest.mark.parametrize('image,busy', [
    ('', False),
    ('python.exe', False),
    ('ninja.exe', True),
    ('siso.exe', True),
    ('NiNjA.ExE', True),
    ('SiSo.ExE', True),
])
def test_snapshot_windows_process_listing(tmp_path, monkeypatch, image, busy):
    listing = '"Image Name","PID","Session Name","Session#","Mem Usage"\r\n'
    if image:
        listing += f'"{image}","1234","Console","1","12,345 K"\r\n'

    def process_listing(command, **kwargs):
        assert command == ['tasklist', '/FO', 'CSV']
        assert kwargs == {'text': True}
        return listing

    # Replace this module's OS reference without changing the host OS seen by
    # pathlib or pytest, so the Windows branch runs on every test platform.
    monkeypatch.setattr(snapshots, 'os', SimpleNamespace(name='nt'))
    monkeypatch.setattr(snapshots.subprocess, 'check_output', process_listing)
    if busy:
        with pytest.raises(snapshots.build.BuildError, match='Wait for Ninja/Siso'):
            snapshots.assert_idle(tmp_path)
    else:
        snapshots.assert_idle(tmp_path)


def test_snapshot_windows_process_listing_failure(tmp_path, monkeypatch):
    error = snapshots.subprocess.CalledProcessError(1, ['tasklist', '/FO', 'CSV'])

    def process_listing(command, **kwargs):
        assert command == error.cmd
        assert kwargs == {'text': True}
        raise error

    monkeypatch.setattr(snapshots, 'os', SimpleNamespace(name='nt'))
    monkeypatch.setattr(snapshots.subprocess, 'check_output', process_listing)
    with pytest.raises(snapshots.subprocess.CalledProcessError) as caught:
        snapshots.assert_idle(tmp_path)
    assert caught.value is error
