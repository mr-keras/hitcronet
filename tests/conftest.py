import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(scope="session")
def stub_path(tmp_path_factory):
    compiler = shutil.which("cc")
    if compiler is None:
        pytest.skip("C ABI tests require a C compiler (MinGW-w64 GCC on Windows)")
    suffix = {"darwin": "dylib", "win32": "dll"}.get(sys.platform, "so")
    output = tmp_path_factory.mktemp("native") / f"stub.{suffix}"
    platform_flags = (["-Wl,--export-all-symbols"] if sys.platform == "win32" else ["-fPIC"])
    subprocess.run([compiler, "-dynamiclib" if sys.platform == "darwin" else "-shared",
                    *platform_flags, "-std=c11", "-D_POSIX_C_SOURCE=200809L", "-Wall", "-Wextra", "-Werror",
                    str(Path(__file__).with_name("native_stub.c")), "-o", str(output)], check=True)
    return output


@pytest.fixture
def stub(stub_path):
    library = ctypes.CDLL(str(stub_path))
    library.Stub_objects.restype = ctypes.c_int
    library.Stub_engines_started.restype = ctypes.c_int
    for name in ("Stub_fail_shutdown", "Stub_fail_start", "Stub_fail_allocation"):
        getattr(library, name).restype = None
    assert library.Stub_objects() == 0
    yield library
    assert library.Stub_objects() == 0, "native objects leaked"


@pytest.fixture
def real_library():
    path = os.environ.get("HITCRONET_TEST_LIBRARY")
    if not path:
        pytest.skip("Set HITCRONET_TEST_LIBRARY for real Cronet integration tests")
    return path


@pytest.fixture(autouse=True)
def local_test_proxy_bypass(monkeypatch):
    # Local/stub tests must not depend on the developer's system proxy.
    for key in ('NO_PROXY', 'no_proxy'):
        value = os.environ.get(key, '')
        monkeypatch.setenv(key, ','.join(filter(None, [value, 'stub', 'localhost', '127.0.0.1'])))
