#!/usr/bin/env python3
"""Build the pinned hitcronet native library in a prepared Chromium checkout.

No downloads or dependency installation. Use --dry-run to inspect the plan.
Source patching uses a temporary minimal tree for preflight validation, including
the nested BoringSSL repository, and never invokes git reset/checkout/clean.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

NATIVE = Path(__file__).resolve().parent
PROJECT = NATIVE.parent
TARGETS = {
    'windows-x64': ('Windows', 'x64', 'windows/args.gn'),
    'windows-arm64': ('Windows', 'arm64', 'windows/arm64.gn'),
    'linux-x64': ('Linux', 'x64', 'linux/args.gn'),
    'linux-arm64': ('Linux', 'arm64', 'linux/arm64.gn'),
    'macos-arm64': ('Darwin', 'arm64', 'macos/portable.gn'),
    'macos-x64': ('Darwin', 'x64', 'macos/portable.gn'),
}


class BuildError(Exception):
    pass


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def run(command, cwd, **kwargs):
    print('+', subprocess.list2cmdline([str(item) for item in command]), flush=True)
    return subprocess.run([str(item) for item in command], cwd=cwd, check=True, **kwargs)


def manifest():
    data = json.loads((NATIVE / 'patches/manifest.json').read_text(encoding='utf-8'))
    patch = NATIVE / 'patches' / data['patch']
    if sha256(patch) != data['patch_sha256']:
        raise BuildError('Patch checksum does not match manifest.json')
    return data, patch


def source_state(source, data):
    """Accept only an entirely pristine or entirely patched set of files."""
    states = []
    for entry in data['files']:
        path = source / entry['path']
        # Chromium checkouts must use LF; also refuse symlinks in touched paths.
        parents = [source.joinpath(*Path(entry['path']).parts[:i])
                   for i in range(1, len(Path(entry['path']).parts))]
        if path.is_symlink() or any(parent.is_symlink() for parent in parents):
            raise BuildError(f'Symlink in patch path: {path}')
        digest = sha256(path)
        if digest == entry['after_sha256']:
            states.append('patched')
        elif digest == entry['before_sha256'] and not path.is_dir():
            states.append('pristine')
        else:
            raise BuildError(f'Unexpected content in {path}; preserve/reconcile local edits first. '
                             'Windows checkouts must use core.autocrlf=false.')
    if len(set(states)) != 1:
        raise BuildError('Source contains a partial/older patch set. Use a clean pinned checkout '
                         'or reconcile it manually; no files were changed.')
    return states[0]


def check_source(source, data):
    version_file = source / 'chrome/VERSION'
    if not version_file.is_file():
        raise BuildError('--source must point to Chromium src (containing chrome/VERSION)')
    values = dict(line.split('=', 1) for line in version_file.read_text().splitlines() if '=' in line)
    version = '.'.join(values[key] for key in ('MAJOR', 'MINOR', 'BUILD', 'PATCH'))
    if version != data['chromium_version']:
        raise BuildError(f'Expected Chromium {data["chromium_version"]}, got {version}')
    revisions = [(source, data['chromium_revision']),
                 (source / 'third_party/boringssl/src', data['boringssl_revision'])]
    if data.get('quiche_revision'):
        revisions.append((source / 'net/third_party/quiche/src', data['quiche_revision']))
    for directory, expected in revisions:
        result = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=directory,
                                check=True, capture_output=True, text=True)
        if Path(result.stdout.strip()).resolve() != directory.resolve():
            raise BuildError(f'Expected a separate Git checkout at {directory}')
        revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=directory, text=True).strip()
        if revision != expected:
            raise BuildError(f'Wrong revision in {directory}: expected {expected}, got {revision}')
    return source_state(source, data)


def apply_patch(source, data, patch):
    """Validate the complete patch before changing any checkout files."""
    if source_state(source, data) == 'patched':
        print('Complete patch already applied; leaving source unchanged.')
        return
    with tempfile.TemporaryDirectory(prefix='hitcronet-patch-') as folder:
        staging = Path(folder)
        for entry in data['files']:
            if entry['before_sha256'] is not None:
                path = staging / entry['path']
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / entry['path'], path)
        run(['git', 'apply', '--check', '--whitespace=nowarn', patch], staging)
        run(['git', 'apply', '--whitespace=nowarn', patch], staging)
        if source_state(staging, data) != 'patched':
            raise BuildError('Patched staging files did not match the manifest')
        # Recheck after preflight so intervening edits cannot be silently replaced.
        if source_state(source, data) != 'pristine':
            raise BuildError('Source changed during patch preflight')
        for entry in data['files']:
            path = source / entry['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(staging / entry['path'], path)
    if source_state(source, data) != 'patched':
        raise BuildError('Post-apply checksum verification failed')


def gn_args(target, mac_sdk=None, ccache=None, rust_sysroot=None):
    _, cpu, config = TARGETS[target]
    text = (NATIVE / 'common.gn').read_text() + '\n' + (NATIVE / config).read_text()
    if rust_sysroot is not None:
        rust_sysroot = rust_sysroot.resolve()
        compiler = rust_sysroot / 'bin' / ('rustc.exe' if os.name == 'nt' else 'rustc')
        version = subprocess.check_output([str(compiler), '--version'], text=True).strip()
        if not any(channel in version for channel in ('nightly', 'dev')):
            raise BuildError('Custom Rust must support nightly features required by Chromium')
        text += '\nrust_sysroot_absolute = ' + json.dumps(rust_sysroot.as_posix()) + '\n'
        text += 'rustc_version = ' + json.dumps(version) + '\n'
        # An explicitly selected custom compiler does not have Chromium's pinned
        # revision. Avoid cross-version LLVM IR by disabling Rust ThinLTO.
        text += 'rust_force_head_revision = true\ntoolchain_supports_rust_thin_lto = false\n'
    if target.startswith('macos-'):
        if mac_sdk is None:
            mac_sdk = subprocess.check_output(['xcrun', '--show-sdk-path'], text=True).strip()
        sdk = Path(mac_sdk).resolve()
        if not sdk.is_dir():
            raise BuildError(f'Mac SDK directory does not exist: {sdk}')
        text += f'\ntarget_cpu = "{cpu}"\nmac_sdk_path = {json.dumps(str(sdk))}\n'
    if ccache:
        wrapper = tool(ccache, 'ccache')
        text += f'\ncc_wrapper = {json.dumps(str(wrapper))}\n'
    return text


def assignments(text):
    result = {}
    for raw in text.splitlines():
        line = raw.split('#', 1)[0].strip()
        if line:
            key, value = (item.strip() for item in line.split('=', 1))
            # GN permits later assignments to override earlier ones.
            result[key] = value
    return result


def write_args(output, text):
    path = output / 'args.gn'
    if path.exists():
        if assignments(path.read_text()) != assignments(text):
            raise BuildError(f'{path} contains different arguments. Use a new --output directory '
                             'or reconcile args.gn manually.')
        return
    output.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def tool(value, name):
    resolved = shutil.which(value or name)
    if not resolved:
        raise BuildError(f'{name} not found; use --{name} with the actual executable path')
    return Path(resolved).resolve()


def artifact_name(target, version):
    if target.startswith('windows-'):
        return f'cronet.{version}.dll'
    suffix = 'dylib' if target.startswith('macos-') else 'so'
    return f'libcronet.{version}.{suffix}'


def verify_library(library):
    # Import only our binding table; do not create a network engine here.
    sys.path.insert(0, str(PROJECT / 'src'))
    from hitcronet._native import Native, EXTENSION_SIGNATURES
    native = Native(library)
    missing = [name for name in EXTENSION_SIGNATURES if not hasattr(native, name)]
    if missing or not native.supports_upload:
        raise BuildError(f'Native extension ABI is incomplete: {missing}')
    if native.HitcronetFingerprintVersion() < 3:
        raise BuildError('Native fingerprint patch v3 is required for QUIC TLS profiles')


def tests(library, output):
    verify_library(library)
    # Real-library tests need no POSIX stub compiler; Windows can run the same suite.
    report = output / 'hitcronet-tests.xml'
    env = os.environ.copy()
    env['HITCRONET_TEST_LIBRARY'] = str(library)
    env['PYTHONPATH'] = str(PROJECT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
    run([sys.executable, '-m', 'pytest', '-q', 'tests/test_integration.py',
         'tests/test_extensions.py', 'tests/test_http2.py', 'tests/test_http3.py',
         'tests/test_retry.py',
         f'--junitxml={report}'], PROJECT, env=env)
    suites = ET.parse(report).getroot().iter('testsuite')
    counts = {key: 0 for key in ('tests', 'failures', 'errors', 'skipped')}
    for suite in suites:
        for key in counts:
            counts[key] += int(suite.get(key, 0))
    if not counts['tests'] or any(counts[key] for key in ('failures', 'errors', 'skipped')):
        raise BuildError(f'Native verification must pass without skips: {counts}')
    return counts


def execute(args):
    data, patch = manifest()
    source = args.source.resolve()
    state = check_source(source, data)
    print(f'Chromium {data["chromium_version"]}; source state: {state}')
    if args.command == 'check':
        return
    host, cpu, _ = TARGETS[args.target]
    output = (args.output or source / 'out' / ('HitCronet-' + args.target)).resolve()
    if args.dry_run:
        print(json.dumps({'command': args.command, 'target': args.target,
                          'source': str(source), 'output': str(output),
                          'patch': str(patch), 'patch_state': state,
                          'library': artifact_name(args.target, data['chromium_version']),
                          'test': args.test}, indent=2))
        return
    if args.command != 'prepare' and platform.system() != host:
        raise BuildError(f'{args.target} must build/test on {host}; current host is {platform.system()}')
    if args.command == 'prepare':
        apply_patch(source, data, patch)
        return
    # Libraries must execute on the selected architecture for ABI/test checks.
    machine = platform.machine().lower()
    host_cpu = 'arm64' if machine in ('arm64', 'aarch64') else 'x64' if machine in ('x86_64', 'amd64') else machine
    if (args.test or args.command == 'test') and cpu != host_cpu:
        raise BuildError('Run native tests with a Python interpreter of the target architecture')
    if args.command == 'build':
        gn = tool(args.gn, 'gn')
        ninja = tool(args.ninja, 'ninja')
        text = gn_args(args.target, args.mac_sdk, args.ccache, args.rust_sysroot)
        # Check existing arguments before patching source.
        if (output / 'args.gn').exists() and assignments((output / 'args.gn').read_text()) != assignments(text):
            raise BuildError(f'{output}/args.gn differs; select a new --output directory')
        apply_patch(source, data, patch)
        write_args(output, text)
        # Chromium 145's top-level perf groups access uninitialized data_deps
        # in Cronet-only Linux/Windows builds. Generate our dependency graph
        # directly; GN records this root for subsequent Ninja regenerations.
        run([gn, 'gen', output, '--root-target=//components/cronet:cronet'], source)
        build_env = os.environ.copy()
        if args.ccache:
            build_env['CCACHE_COMPILERCHECK'] = 'content'
            if args.ccache_dir:
                build_env['CCACHE_DIR'] = str(args.ccache_dir.resolve())
        run([ninja, '-C', output, 'components/cronet:cronet', '-j', args.jobs], source, env=build_env)
    elif state != 'patched':
        raise BuildError('The test command requires fully patched source')
    library = output / artifact_name(args.target, data['chromium_version'])
    if not library.is_file():
        raise BuildError(f'Build did not produce {library}')
    report = {'chromium_version': data['chromium_version'], 'target': args.target,
              'library': str(library), 'sha256': sha256(library),
              'patch_sha256': data['patch_sha256'], 'tests': None}
    if args.test or args.command == 'test':
        report['tests'] = tests(library, output)
    (output / 'hitcronet-build.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check', 'prepare', 'build', 'test'))
    parser.add_argument('--source', required=True, type=Path, help='Prepared Chromium src directory')
    parser.add_argument('--target', choices=TARGETS, default={'Windows': 'windows-x64',
                        'Linux': 'linux-x64', 'Darwin': 'macos-arm64' if platform.machine() == 'arm64'
                        else 'macos-x64'}.get(platform.system(), 'linux-x64'))
    parser.add_argument('--output', type=Path, help='Build directory (default: SRC/out/HitCronet-TARGET)')
    parser.add_argument('--ccache', nargs='?', const='ccache', help='Compiler cache executable (opt-in for a new output directory)')
    parser.add_argument('--ccache-dir', type=Path, help='Per-command compiler cache directory')
    parser.add_argument('--gn', help='Actual GN executable; avoids depot_tools wrapper recursion')
    parser.add_argument('--ninja', help='Actual Ninja executable')
    parser.add_argument('--mac-sdk', type=Path, help='Mac SDK path; defaults to xcrun result')
    parser.add_argument('--rust-sysroot', type=Path,
                        help='Explicit custom nightly Rust sysroot; recorded in args.gn')
    parser.add_argument('-j', '--jobs', type=int, default=6)
    parser.add_argument('--test', action='store_true', help='Run real native tests after building')
    parser.add_argument('--dry-run', action='store_true', help='Validate source and print plan without writes')
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    try:
        execute(args)
    except (BuildError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Build failed: {error}\n')


if __name__ == '__main__':
    main()
