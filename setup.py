"""Build a platform wheel containing this host's prebuilt Cronet library."""

import ctypes
from pathlib import Path
import platform
import shutil

from setuptools import setup
from setuptools.command.build_py import build_py
from wheel.bdist_wheel import bdist_wheel


ROOT = Path(__file__).resolve().parent


def native_target():
    system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system())
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(
        platform.machine().lower())
    if not system or not arch:
        raise RuntimeError("No bundled Cronet target for this platform/architecture")
    return f"{system}-{arch}"


def check_library():
    target = native_target()
    suffix = {"macos": "dylib", "linux": "so", "windows": "dll"}[target.split("-")[0]]
    folder = ROOT / "src" / "hitcronet" / "_lib" / target
    libraries = list(folder.glob(f"*cronet*.{suffix}"))
    if len(libraries) != 1:
        raise RuntimeError(f"Wheel requires exactly one rebuilt Cronet library in {folder}")
    # Loading on the build host catches wrong architectures and missing dependencies.
    library = ctypes.CDLL(str(libraries[0]))
    for symbol in ("Engine_Create", "EngineParams_proxy_rules_set", "EngineParams_skip_cert_verify_set",
                   "EngineParams_experimental_options_set", "WebSocket_Create",
                   "HitcronetFingerprintVersion"):
        if not hasattr(library, "Cronet_" + symbol):
            raise RuntimeError(f"Bundled library is missing Cronet_{symbol}")
    version = library.Cronet_HitcronetFingerprintVersion
    version.restype = ctypes.c_int32
    version.argtypes = []
    if version() < 3:
        raise RuntimeError("Bundled library requires hitcronet fingerprint patch v3")


class PlatformBuildPy(build_py):
    def find_data_files(self, package, src_dir):
        result = []
        target = native_target()
        for filename in super().find_data_files(package, src_dir):
            parts = Path(filename).relative_to(src_dir).parts
            if package == "hitcronet" and parts[0] == "_lib":
                if len(parts) < 3 or parts[1] != target:
                    continue
            result.append(filename)
        return result

    def run(self):
        # Always rebuild package-local binaries from the current source staging.
        folder = Path(self.build_lib) / "hitcronet" / "_lib"
        if folder.exists():
            shutil.rmtree(folder)
        super().run()
        shutil.copyfile(ROOT / "native" / "THIRD_PARTY_NOTICES.txt",
                        Path(self.build_lib) / "hitcronet" / "THIRD_PARTY_NOTICES.txt")
        # setuptools copies all declared package data; retain only this wheel's
        # native target even when the source tree contains several platforms.
        folder = Path(self.build_lib) / "hitcronet" / "_lib"
        if folder.exists():
            for child in folder.iterdir():
                if child.name != native_target():
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()


class PlatformWheel(bdist_wheel):
    def finalize_options(self):
        super().finalize_options()
        self.root_is_pure = False

    def get_tag(self):
        _, _, tag = super().get_tag()
        target = native_target()
        arch = {"macos-arm64": "arm64", "macos-x64": "x86_64", "linux-arm64": "aarch64",
                "linux-x64": "x86_64", "windows-arm64": "arm64", "windows-x64": "amd64"}[target]
        prefixes = {"macos": ("macosx_",), "linux": ("linux_", "manylinux"),
                    "windows": ("win_",)}[target.split("-")[0]]
        if not tag.startswith(prefixes) or not tag.endswith("_" + arch):
            raise RuntimeError(f"Wheel platform {tag!r} does not match bundled target {target}")
        # ctypes bindings do not depend on a CPython extension-module ABI.
        return "py3", "none", tag

    def run(self):
        check_library()
        super().run()


setup(cmdclass={"build_py": PlatformBuildPy, "bdist_wheel": PlatformWheel})
