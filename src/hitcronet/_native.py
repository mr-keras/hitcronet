"""Bindings for Chromium's generated Cronet C API (cdecl).

Reference: components/cronet/native/generated/cronet.idl_c.h in Chromium.
No library is loaded at import time.
"""

import ctypes as C
import os
import platform
from pathlib import Path

from . import _callbacks as CB
from .exceptions import InitializationError

P, S, I, U, Q, B = C.c_void_p, C.c_char_p, C.c_int32, C.c_uint32, C.c_uint64, C.c_bool

# Each entry is (return type, argument types). Only symbols we use are required.
SIGNATURES = {
    "Engine_Create": (P, []),
    "Engine_Destroy": (None, [P]),
    "Engine_StartWithParams": (I, [P, P]),
    "Engine_Shutdown": (I, [P]),
    "EngineParams_Create": (P, []),
    "EngineParams_Destroy": (None, [P]),
    "EngineParams_enable_check_result_set": (None, [P, B]),
    "EngineParams_user_agent_set": (None, [P, S]),
    "EngineParams_accept_language_set": (None, [P, S]),
    "EngineParams_enable_quic_set": (None, [P, B]),
    "EngineParams_enable_http2_set": (None, [P, B]),
    "EngineParams_enable_brotli_set": (None, [P, B]),
    "EngineParams_http_cache_mode_set": (None, [P, I]),
    "Executor_CreateWith": (P, [CB.Execute]),
    "Executor_Destroy": (None, [P]),
    "Runnable_Run": (None, [P]),
    "Runnable_Destroy": (None, [P]),
    "UrlRequest_Create": (P, []),
    "UrlRequest_Destroy": (None, [P]),
    "UrlRequest_InitWithParams": (I, [P, P, S, P, P, P]),
    "UrlRequest_Start": (I, [P]),
    "UrlRequest_FollowRedirect": (I, [P]),
    "UrlRequest_Read": (I, [P, P]),
    "UrlRequest_Cancel": (None, [P]),
    "UrlRequestParams_Create": (P, []),
    "UrlRequestParams_Destroy": (None, [P]),
    "UrlRequestParams_http_method_set": (None, [P, S]),
    "UrlRequestParams_request_headers_add": (None, [P, P]),
    "UrlRequestCallback_CreateWith": (
        P, [CB.OnRedirectReceived, CB.OnResponseStarted, CB.OnReadCompleted,
            CB.OnSucceeded, CB.OnFailed, CB.OnCanceled]),
    "UrlRequestCallback_Destroy": (None, [P]),
    "HttpHeader_Create": (P, []),
    "HttpHeader_Destroy": (None, [P]),
    "HttpHeader_name_set": (None, [P, S]),
    "HttpHeader_value_set": (None, [P, S]),
    "HttpHeader_name_get": (S, [P]),
    "HttpHeader_value_get": (S, [P]),
    "Buffer_Create": (P, []),
    "Buffer_Destroy": (None, [P]),
    "Buffer_InitWithAlloc": (None, [P, Q]),
    "Buffer_GetData": (P, [P]),
    "Buffer_GetSize": (Q, [P]),
    "UrlResponseInfo_url_get": (S, [P]),
    "UrlResponseInfo_http_status_code_get": (I, [P]),
    "UrlResponseInfo_http_status_text_get": (S, [P]),
    "UrlResponseInfo_all_headers_list_size": (U, [P]),
    "UrlResponseInfo_all_headers_list_at": (P, [P, U]),
    "UrlResponseInfo_negotiated_protocol_get": (S, [P]),
    "Error_error_code_get": (I, [P]),
    "Error_message_get": (S, [P]),
    "Error_internal_error_code_get": (I, [P]),
}

# Optional as a group: older test/custom libraries can still serve GETs.
UPLOAD_SIGNATURES = {
    "UploadDataProvider_CreateWith": (P, [CB.UploadLength, CB.UploadRead, CB.UploadRewind, CB.UploadClose]),
    "UploadDataProvider_Destroy": (None, [P]),
    "UploadDataSink_OnReadSucceeded": (None, [P, Q, B]),
    "UploadDataSink_OnReadError": (None, [P, S]),
    "UploadDataSink_OnRewindSucceeded": (None, [P]),
    "UploadDataSink_OnRewindError": (None, [P, S]),
    "UrlRequestParams_upload_data_provider_set": (None, [P, P]),
    "UrlRequestParams_upload_data_provider_executor_set": (None, [P, P]),
}

EXTENSION_SIGNATURES = {
    "HitcronetFingerprintVersion": (I, []),
    "EngineParams_proxy_rules_set": (None, [P, S]),
    "EngineParams_skip_cert_verify_set": (None, [P, B]),
    "EngineParams_experimental_options_set": (None, [P, S]),
}


def _bundled_library():
    """Select only a package-local binary matching this Python process."""
    system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system())
    machine = platform.machine().lower()
    arch = {"aarch64": "arm64", "arm64": "arm64", "amd64": "x64", "x86_64": "x64"}.get(machine)
    suffix = {"macos": "dylib", "linux": "so", "windows": "dll"}.get(system)
    if not system or not arch:
        return None
    folder = Path(__file__).resolve().parent / "_lib" / f"{system}-{arch}"
    candidates = sorted(folder.glob(f"*cronet*.{suffix}"))
    if len(candidates) > 1:
        raise InitializationError(f"Multiple bundled Cronet libraries in {folder}; pass library_path explicitly")
    return candidates[0] if candidates else None


class Native:
    def __init__(self, library_path=None):
        path = library_path if library_path is not None else os.environ.get("HITCRONET_LIBRARY")
        if path is None or path == "":
            path = _bundled_library()
        if not path:
            raise InitializationError(
                f"No Cronet library installed for {platform.system()}/{platform.machine()}. "
                "Pass library_path=..., set HITCRONET_LIBRARY, or install a platform wheel "
                "containing the native library.")
        self.path = os.fsdecode(path)
        try:
            self.library = C.CDLL(self.path)
        except (OSError, ValueError) as exc:
            raise InitializationError(f"Cannot load Cronet library {self.path!r}: {exc}") from exc

        missing = ["Cronet_" + name for name in SIGNATURES
                   if not hasattr(self.library, "Cronet_" + name)]
        if missing:
            raise InitializationError("Cronet library is missing symbols: " + ", ".join(missing))
        self.supports_upload = all(hasattr(self.library, "Cronet_" + name) for name in UPLOAD_SIGNATURES)
        signatures = dict(SIGNATURES)
        if self.supports_upload:
            signatures.update(UPLOAD_SIGNATURES)
        signatures.update({name: spec for name, spec in EXTENSION_SIGNATURES.items()
                           if hasattr(self.library, "Cronet_" + name)})
        for name, (result, args) in signatures.items():
            function = getattr(self.library, "Cronet_" + name)
            function.restype = result
            function.argtypes = args
            setattr(self, name, function)


def decode(value):
    return value.decode("utf-8", errors="replace") if value else ""
