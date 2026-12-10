"""Build-tool safety checks independent of any Chromium download/toolchain."""

import hashlib
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('native_build', Path(__file__).resolve().parents[1] / 'native/build.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


@pytest.fixture
def source_patch(tmp_path):
    source = tmp_path / 'src'
    source.mkdir()
    (source / 'existing.cc').write_bytes(b'original\n')
    patch = tmp_path / 'change.patch'
    patch.write_bytes(('diff --git a/existing.cc b/existing.cc\n'
                     '--- a/existing.cc\n+++ b/existing.cc\n@@ -1 +1 @@\n-original\n+patched\n'
                     'diff --git a/third_party/nested/new.cc b/third_party/nested/new.cc\n'
                     'new file mode 100644\n--- /dev/null\n+++ b/third_party/nested/new.cc\n'
                     '@@ -0,0 +1 @@\n+new file\n').encode())
    digest = lambda data: hashlib.sha256(data).hexdigest()
    data = {'files': [
        {'path': 'existing.cc', 'before_sha256': digest(b'original\n'), 'after_sha256': digest(b'patched\n')},
        {'path': 'third_party/nested/new.cc', 'before_sha256': None, 'after_sha256': digest(b'new file\n')},
    ]}
    return source, data, patch


def test_patch_preflight_and_repeated_application(source_patch):
    source, data, patch = source_patch
    build.apply_patch(source, data, patch)
    assert (source / 'existing.cc').read_bytes() == b'patched\n'
    assert (source / 'third_party/nested/new.cc').read_bytes() == b'new file\n'
    build.apply_patch(source, data, patch)
    assert build.source_state(source, data) == 'patched'


def test_patch_preserves_local_edits(source_patch):
    source, data, patch = source_patch
    (source / 'existing.cc').write_bytes(b'user change\n')
    with pytest.raises(build.BuildError, match='Unexpected content'):
        build.apply_patch(source, data, patch)
    assert (source / 'existing.cc').read_bytes() == b'user change\n'
    assert not (source / 'third_party/nested/new.cc').exists()


def test_patch_failure_is_preflight_only(source_patch):
    source, data, patch = source_patch
    # A corrupt patch must fail in the staging tree before touching real source.
    patch.write_bytes(patch.read_text().replace('-original', '-wrong content').encode())
    with pytest.raises(build.subprocess.CalledProcessError):
        build.apply_patch(source, data, patch)
    assert (source / 'existing.cc').read_bytes() == b'original\n'
    assert not (source / 'third_party/nested/new.cc').exists()


def test_partial_patch_is_rejected(source_patch):
    source, data, patch = source_patch
    (source / 'existing.cc').write_bytes(b'patched\n')
    with pytest.raises(build.BuildError, match='partial/older'):
        build.apply_patch(source, data, patch)
    assert not (source / 'third_party/nested/new.cc').exists()


def test_existing_build_arguments_are_preserved(tmp_path):
    build.write_args(tmp_path, 'target_cpu = "x64"\n')
    build.write_args(tmp_path, '# same configuration\ntarget_cpu="arm64"\ntarget_cpu="x64"\n')
    with pytest.raises(build.BuildError, match='different arguments'):
        build.write_args(tmp_path, 'target_cpu = "arm64"\n')
    assert (tmp_path / 'args.gn').read_text() == 'target_cpu = "x64"\n'


def test_platform_configs():
    for target, expected_os in [('windows-x64', 'win'), ('linux-x64', 'linux')]:
        args = build.assignments(build.gn_args(target))
        assert args['target_os'] == f'"{expected_os}"'
        assert args['target_cpu'] == '"x64"'
        assert args['is_component_build'] == 'false'
        assert 'mac_sdk_path' not in args
