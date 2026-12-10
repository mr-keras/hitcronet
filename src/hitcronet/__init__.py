"""A Python HTTP client for the Cronet C API."""

from .client import AsyncClient, Client
from .exceptions import (
    ClientClosedError,
    HitCronetError,
    InitializationError,
    RequestCancelled,
    RequestError,
    RequestTimeout,
    TooManyRedirects,
    HTTPError,
)
from .response import Response
from .tls import TLSConfig
from .retry import RetryConfig
from .fingerprint import JA3Fingerprint, JA4Fingerprint, ClientHello
from .websocket import WebSocket, AsyncWebSocket, WebSocketError, WebSocketClosed
from . import requests
from .profiles import available_profiles, get_profile, register_profile

__all__ = [
    "Client", "AsyncClient", "Response", "HitCronetError", "InitializationError",
    "ClientClosedError", "RequestError", "RequestTimeout", "RequestCancelled",
    "TooManyRedirects", "HTTPError", "TLSConfig", "RetryConfig", "requests",
    "WebSocket", "AsyncWebSocket", "WebSocketError", "WebSocketClosed",
    "JA3Fingerprint", "JA4Fingerprint", "ClientHello",
    "available_profiles", "get_profile",
]

from .http2 import HTTP2Config
from .requests import Session, session, request, get, head, post, put, patch, delete, options

__all__ += ["register_profile", "HTTP2Config", "Session", "session", "request", "get", "head", "post", "put", "patch", "delete", "options"]

from ._api_async import (
    async_request, async_get, async_head, async_post, async_put,
    async_patch, async_delete, async_options,
)

__all__ += ["async_request", "async_get", "async_head", "async_post", "async_put",
            "async_patch", "async_delete", "async_options"]
