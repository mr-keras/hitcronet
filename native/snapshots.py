#!/usr/bin/env python3
"""Save/restore local build outputs with APFS clones and strict cache identity.

Snapshots are local acceleration hints, not release artifacts. Ninja still
validates dependencies after restore. No existing output directory is replaced.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import time

import build


def identity(source, output, target, data):
    source, output = source.resolve(), output.resolve()
    args_file = output / 'args.gn'
    if not args_file.is_file():
        raise build.BuildError(f'Missing {args_file}; generate the build first')
    tools = {}
    for name in ('third_party/llvm-build/Release+Asserts/bin/clang',
                 'third_party/llvm-build/Release+Asserts/bin/clang-cl',
                 'third_party/rust-toolchain/bin/rustc',
                 'buildtools/mac/gn', 'buildtools/mac-arm64/gn'):
        path = source / name
        if path.is_file():
            tools[name] = build.sha256(path)
    sdk = build.assignments(args_file.read_text()).get('mac_sdk_path')
    sdk_info = {}
    if sdk:
        sdk_path = Path(json.loads(sdk))
        for name in ('SDKSettings.json', 'SDKSettings.plist'):
            path = sdk_path / name
            if path.is_file():
                sdk_info[name] = build.sha256(path)
    return {'format': 1, 'source': str(source), 'output': str(output),
            'target': target, 'host': [platform.system(), platform.machine()],
            'chromium_revision': data['chromium_revision'],
            'boringssl_revision': data['boringssl_revision'],
            'patch_sha256': data['patch_sha256'],
            'args': build.assignments(args_file.read_text()),
            'tools': tools, 'sdk': sdk_info}


def key_for(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def assert_idle(output):
    if os.name == 'posix':
        # POSIX process arguments can contain arbitrary filesystem bytes.
        # Preserve them with filesystem decoding rather than strict UTF-8.
        processes = os.fsdecode(subprocess.check_output(['ps', '-axo', 'comm=,args=']))
        for line in processes.splitlines():
            fields = line.split(None, 1)
            if len(fields) == 2 and Path(fields[0]).name in ('ninja', 'siso'):
                if str(output) in fields[1]:
                    raise build.BuildError(f'Build is running in {output}; snapshot after it finishes')
    elif os.name == 'nt':
        # Windows snapshots are ordinary copies. Refuse while any Ninja/Siso
        # process exists rather than guessing which checkout it owns.
        processes = subprocess.check_output(['tasklist', '/FO', 'CSV'], text=True)
        if any(name in processes.lower() for name in ('ninja.exe', 'siso.exe')):
            raise build.BuildError('Wait for Ninja/Siso to finish before taking a snapshot')


def fingerprint_files(output):
    result = {}
    for path in output.rglob('*'):
        if path.is_symlink():
            # Copy symlinks verbatim; don't hash or dereference their targets.
            result[str(path.relative_to(output))] = {'link': os.readlink(path)}
        elif path.is_file():
            stat = path.stat()
            result[str(path.relative_to(output))] = [stat.st_size, stat.st_mtime_ns]
    return result


def copy_tree(source, destination):
    if platform.system() == 'Darwin':
        # clonefile provides copy-on-write storage on APFS; fail rather than
        # silently turning a multi-GB snapshot into an unexpectedly large copy.
        subprocess.run(['/bin/cp', '-cRp', str(source), str(destination)], check=True)
        return 'apfs-clone'
    shutil.copytree(source, destination, symlinks=True, copy_function=shutil.copy2)
    return 'copy'


def save(source, output, target, cache, data):
    output = output.resolve()
    if not output.is_dir():
        raise build.BuildError(f'No build output in {output}')
    assert_idle(output)
    value = identity(source, output, target, data)
    key = key_for(value)
    cache = cache.resolve()
    if cache == output or output in cache.parents:
        raise build.BuildError('Snapshot cache must be outside the build output')
    cache.mkdir(parents=True, exist_ok=True)
    destination = cache / key
    if destination.exists():
        raise build.BuildError(f'Snapshot already exists: {destination}')
    before = fingerprint_files(output)
    with tempfile.TemporaryDirectory(prefix='.snapshot-', dir=cache) as folder:
        staging = Path(folder)
        start = time.monotonic()
        mode = copy_tree(output, staging / 'output')
        assert_idle(output)
        if before != fingerprint_files(output):
            raise build.BuildError('Build output changed during snapshot; snapshot discarded')
        report = {'key': key, 'identity': value, 'mode': mode,
                  'seconds': time.monotonic() - start, 'files': len(before),
                  'logical_bytes': sum(item[0] for item in before.values() if isinstance(item, list))}
        (staging / 'snapshot.json').write_text(json.dumps(report, indent=2) + '\n')
        # Move the completed snapshot atomically; never expose a partial cache.
        staging.rename(destination)
    return report


def restore(source, output, target, snapshot, data):
    output = output.resolve()
    if output.exists():
        raise build.BuildError(f'Refusing to replace existing output: {output}')
    report = json.loads((snapshot / 'snapshot.json').read_text())
    if key_for(report['identity']) != report['key']:
        raise build.BuildError('Snapshot metadata key mismatch')
    # Identity includes the original absolute output path, since Ninja outputs
    # and generated tools may contain absolute paths.
    expected = identity(source, snapshot / 'output', target, data)
    expected['output'] = str(output)
    if expected != report['identity']:
        raise build.BuildError('Snapshot does not match source, target, tools, SDK or output path')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.restore-', dir=output.parent) as folder:
        staged = Path(folder) / 'output'
        copy_tree(snapshot / 'output', staged)
        staged.rename(output)
    return {'restored': str(output), 'key': report['key'],
            'next': 'Run native/build.py build; GN/Ninja must validate dependencies before use.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('save', 'restore'))
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--target', required=True, choices=build.TARGETS)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cache', type=Path, default=Path.home() / '.cache/hitcronet/snapshots')
    parser.add_argument('--snapshot', type=Path)
    args = parser.parse_args()
    try:
        data, _ = build.manifest()
        if build.check_source(args.source, data) != 'patched':
            raise build.BuildError('Snapshot requires the complete current native patch')
        if args.command == 'save':
            report = save(args.source, args.output, args.target, args.cache, data)
        else:
            if not args.snapshot:
                raise build.BuildError('restore requires --snapshot pointing to a saved snapshot')
            report = restore(args.source, args.output, args.target, args.snapshot, data)
        print(json.dumps(report, indent=2))
    except (build.BuildError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'Snapshot failed: {exc}\n')


if __name__ == '__main__':
    main()
