<div align="center">

# hitcronet

[简体中文](README.md) · English

### Python HTTP client backed by the Chromium Cronet network stack

Synchronous requests, asyncio clients, a Requests-compatible API, proxy support,
TLS and HTTP/2 fingerprint configuration, streaming, uploads, and WebSocket.

</div>

`hitcronet` calls the Cronet C API through `ctypes`. It exposes both a native
`Client` / `AsyncClient` API and a Requests-compatible layer. The platform wheel
contains the rebuilt Cronet library, so normal users do not need to download a
library, set `HITCRONET_LIBRARY`, or pass `library_path`.

## Installation

Python 3.9 or newer is required:

```sh
python -m pip install --upgrade pip
python -m pip install --only-binary=:all: hitcronet
```

`--only-binary=:all:` makes pip fail clearly when the current platform does not
have a published wheel. Check the files published for the package version before
trying a source install: source installation also requires a bundled library
matching the current platform and architecture.

The actual supported platforms are the wheels published on PyPI. This release provides Windows x64 and macOS arm64 wheels on
[GitHub Releases](https://github.com/mr-keras/hitcronet/releases/tag/v0.1.0).
Install a downloaded wheel with `python -m pip install <wheel-path>`. The Linux
x64 library has passed regression tests, but manylinux compatibility remains
unverified. Other architectures remain unverified.

## Quick start

```python
import hitcronet

response = hitcronet.get("https://example.com", timeout=30)
response.raise_for_status()
print(response.status_code, response.protocol, response.text)
```

Reuse a Session when making multiple Requests-style calls:

```python
from hitcronet import requests

with requests.Session(profile="chrome158", timeout=30) as session:
    session.headers.update({"Accept": "application/json"})
    response = session.get("https://example.com/api", params={"page": 1})
    response.raise_for_status()
    print(response.json())
```

The built-in `profile` applies its User-Agent, TLS settings, and available HTTP/2
settings. It identifies a captured or derived sample; it does not change the
underlying Chromium engine version.

## Proxies

Set one proxy for all HTTP and HTTPS requests in a Session:

```python
from hitcronet import requests

session = requests.Session(
    proxy="http://user:password@127.0.0.1:7890",
    timeout=30,
)
try:
    print(session.get("https://example.com").status_code)
finally:
    session.close()
```

The `proxy=` constructor accepts `http://`, `https://`, `socks5://`,
`socks5h://`, and `DIRECT`. It disables environment proxy lookup for that
Session. Requests-style configuration is also supported:

```python
with requests.Session(timeout=30) as session:
    session.trust_env = False
    session.proxies.update({
        "http": "http://127.0.0.1:7890",
        "https": "http://127.0.0.1:7890",
    })
    session.get("https://example.com")
    session.get("https://example.com", proxies={
        "https": "socks5h://127.0.0.1:1080",
    })
```

For the native API, configure the proxy when constructing the client:

```python
from hitcronet import Client

with Client(proxy="http://127.0.0.1:7890", timeout=30) as client:
    response = client.get("https://example.com")
```

## Session lifecycle

`session = requests.Session()` and `with requests.Session() as session` have the
same request, cookie, and connection reuse behavior. The context manager calls
`close()` on exit, including exceptional exits. A manually created Session must
be closed by the caller:

```python
session = requests.Session(timeout=30)
try:
    for page in range(1, 4):
        response = session.get("https://example.com/api", params={"page": page})
        response.raise_for_status()
finally:
    session.close()
```

Reading a response does not close a long-lived Session; it returns the
connection for reuse. For streaming responses, read the response to completion
or call `response.close()`. The module-level `requests.get()` and
`hitcronet.get()` manage their temporary Session automatically for non-streaming
requests.

## Requests-style parameters

Session-level options include `profile`, `random`, `fingerprint`, `tls`, `ja3`,
`ja4`, `http2`, `proxy`, `verify`, `timeout`, `headers`, and `cookies`.
Request-level options include `params`, `headers`, `cookies`, `data`, `json`,
`files`, `proxies`, `verify`, `cert`, `timeout`, `allow_redirects`, and
`stream`.

Fingerprint and engine options belong on the Session constructor. A single
request can override its proxy with `proxies={...}`; `session.get(...,
proxy=...)` is not a valid Requests-style call. Custom CA bundles and client
certificates use Requests' standard transport and cannot be combined with
Cronet fingerprint settings.

## Native and async clients

```python
import asyncio
from hitcronet import AsyncClient

async def main():
    async with AsyncClient(timeout=30) as client:
        responses = await asyncio.gather(
            client.get("https://example.com"),
            client.get("https://example.org"),
        )
        for response in responses:
            print(response.status_code, response.protocol)

asyncio.run(main())
```

`Client` uses a total request timeout and supports `download()` and synchronous
WebSockets. `AsyncClient` supports `async with`, cancellation, asynchronous
streaming, and WebSockets. Close native clients with `client.close()` or
`await client.aclose()`.

## TLS and browser profiles

```python
from hitcronet import Client, TLSConfig

tls = TLSConfig(
    curves=("X25519", "P-256"),
    alps="old",
    permute_extensions=False,
)
with Client(tls=tls, proxy="DIRECT") as client:
    print(client.get("https://example.com").protocol)
```

Built-in profiles can be listed with `available_profiles()`. Raw JA3/JA4 values,
`HTTP2Config`, key shares, trust anchors, and GREASE signature algorithms are
available through the corresponding configuration objects. Hash-only JA3 or
JA4 values cannot reconstruct the original wire configuration.

These settings describe the configured Cronet handshake; they are not a full
browser implementation and do not guarantee a particular site's detection
result.

## Testing and publishing

Install development dependencies and run the local test suite:

```sh
python -m pip install -e '.[dev]'
python -m pytest -q --ignore=tests/test_11.py
```

On December 10, 2026, the Linux x64 library passed the complete local suite:
199 passed, zero failures/errors/skips, in 49.17 seconds. The environment was
Ubuntu 24.04.5 x64 with Python 3.12.3, running under Docker Desktop and Rosetta
on an Apple Silicon host. The separate BrowserLeaks smoke script also succeeded.
See [verification records](native/linux/verification/README.md). Linux arm64,
native x64 hardware, and manylinux compatibility remain unverified.

Native library construction, platform verification, wheel inspection, TestPyPI,
and PyPI upload instructions are in [`docs/publishing.md`](https://github.com/mr-keras/hitcronet/blob/main/docs/publishing.md)
and [`native/README.md`](https://github.com/mr-keras/hitcronet/blob/main/native/README.md).

The native library and profile data retain their respective third-party license
notices. See `native/THIRD_PARTY_NOTICES.txt` and
`src/hitcronet/profiles/THIRD_PARTY_NOTICES.txt`.

## Built-in retries (0.1.1)

`RetryConfig` is available from version 0.1.1. Upgrade older installations to
use it. Requests compatibility and its required dependency are retained. Retries
are disabled by default. Configure the native sync and async clients explicitly:

```python
from hitcronet import Client, RetryConfig

with Client(retry=RetryConfig(max_retries=3, backoff_factor=0.5), timeout=30) as client:
    response = client.get("https://example.com/api")
    print(response.status_code, response.retry_count)
```

`AsyncClient` accepts the same policy. `retry=None` on a request disables it.
The budget counts additional attempts across redirect hops. The default methods
are GET, HEAD, OPTIONS, PUT and DELETE; default statuses are 429, 502, 503 and 504.
Only recognized transient transport errors are retried; certificate errors and
explicit cancellation stop immediately. POST/PATCH require explicit opt-in via
`allowed_methods` and an application-safe replay contract.

Backoff and Retry-After (seconds or HTTP date) are bounded by `max_delay` and the
native client's total deadline. Async backoff is cancellable; closing the client
interrupts waiting. Uploads rewind to their original position. After handing a
streaming response to the caller, body errors are never replayed. Exhausted
status retries return the final response; exhausted transport retries raise the
last error. Requests-style APIs retain their existing urllib3 Retry adapter.
These policies do not change Cronet's internal retry behavior.

HTTP/3 is included in the bundled libraries and tested with Client, AsyncClient,
Requests Session, streaming, and HTTPS fallback when UDP is unavailable. QUIC
negotiation uses server Alt-Svc information, so the first response may use HTTPS.
`enable_quic=False` disables it. TLS profiles require native fingerprint patch v3 to configure QUIC TLS 1.3 ClientHello fields. Use `enable_quic=False` for TCP-only profiles. Explicit `key_shares` must follow the relative order of `groups`. HTTP/2 settings do not
change QUIC transport parameters or HTTP/3 SETTINGS. Self-signed local tests explicitly disable certificate verification;
normal requests retain verification by default.

Regression results: macOS/Linux 224 passed; Windows 222 passed with two
POSIX-only exclusions. See [validation](docs/retry-http3-validation.md).

## IP-origin TLS compatibility (0.1.2)

IP-literal URLs omit the HostName SNI extension instead of failing a configured
profile handshake. Other configured fields keep their order; observed JA3/JA4
naturally changes when SNI is omitted. Hostname requests retain SNI and default
certificate verification remains enforced. The localhost HTTP/3 comparison
issue was traced to an IPv4-only UDP test peer: listening on both loopback
families restores HTTP/3 negotiation. See [fix validation](docs/sni-http3-fix-20261211.md).
