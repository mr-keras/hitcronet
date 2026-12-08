import ctypes

import pytest

from hitcronet import InitializationError
from hitcronet._native import Native, SIGNATURES


def test_no_library_configured(monkeypatch):
    monkeypatch.delenv("HITCRONET_LIBRARY", raising=False)
    with pytest.raises(InitializationError, match="library_path"):
        Native()


def test_missing_library(tmp_path):
    with pytest.raises(InitializationError, match="Cannot load"):
        Native(tmp_path / "missing.so")


def test_missing_symbols(monkeypatch):
    monkeypatch.setattr(ctypes, "CDLL", lambda path: object())
    with pytest.raises(InitializationError, match="Cronet_Engine_Create"):
        Native("incomplete.so")


def test_environment_path_and_signatures(stub_path, stub, monkeypatch):
    monkeypatch.setenv("HITCRONET_LIBRARY", str(stub_path))
    native = Native()
    for name, (result, args) in SIGNATURES.items():
        assert getattr(native, name).restype is result
        assert getattr(native, name).argtypes == args
