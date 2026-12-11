<div align="center">

# 🌐 hitcronet

### 基于 Chromium Cronet 网络栈的 Python HTTP 客户端

**同步请求 · asyncio 并发 · Requests 风格接口**<br>
**TLS / HTTP/2 指纹配置 · 代理认证 · 流式传输 · WebSocket**

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://github.com/mr-keras/hitcronet/blob/main/pyproject.toml)
[![Cronet](https://img.shields.io/badge/Cronet-145.0.7632.218-4285F4?logo=googlechrome&logoColor=white)](https://github.com/mr-keras/hitcronet/blob/main/native/README.md)
[![License](https://img.shields.io/badge/License-MIT-green)](https://github.com/mr-keras/hitcronet/blob/main/pyproject.toml)
[![已验证平台：Linux x64、macOS arm64、Windows x64](https://img.shields.io/badge/已验证-Linux%20x64%20%7C%20macOS%20arm64%20%7C%20Windows%20x64-2ea44f)](https://github.com/mr-keras/hitcronet/blob/main/docs/release-validation.md)
[![GitHub stars](https://img.shields.io/github/stars/mr-keras/hitcronet?style=flat&logo=github)](https://github.com/mr-keras/hitcronet/stargazers)

[安装](#-安装) · [English](https://github.com/mr-keras/hitcronet/blob/main/README_EN.md) · [快速开始](#-快速开始) · [功能支持](#-功能支持一览) · [指纹配置](#-浏览器样本与指纹配置) · [测试](#-生命周期与测试) · [常见问题](#-常见问题)

</div>

## 🌟 项目介绍

hitcronet 通过 `ctypes` 调用 Cronet C API，在 Python 中复用 Chromium 的网络栈。你可以使用熟悉的 Requests 风格接口，也可以使用独立的 `Client` / `AsyncClient`，控制请求、连接复用、TLS ClientHello 和 HTTP/2 配置。

适用于需要 Cronet 网络行为、会话复用、协议指纹研究或异步并发请求的场景。项目提供 HTTP 客户端，不执行页面 JavaScript，也不提供 DOM 或浏览器渲染。

```text
Python 代码
  ├─ hitcronet.get() / Session       → Requests 兼容层
  └─ Client / AsyncClient           → 同步 / asyncio 接口
                      ↓
                 Cronet C API
                      ↓
        Chromium 网络栈 + BoringSSL → 目标服务
```

**不传 `profile`、`fingerprint`、`tls`、`ja3`、`ja4` 时，使用所加载 Cronet 库的默认 TLS 密码套件和握手配置。** `profile="chrome158"` 等名称用于选择样本配置，不改变底层引擎版本。

## ✨ 功能支持一览

平台 wheel 内置带有本项目扩展的 Cronet 动态库，代理、TLS / HTTP/2 指纹和 WebSocket 均通过 Python 参数或方法使用，无需另装扩展或手动打补丁。各平台发布与验证范围见安装说明。

| 分类 | 支持的行为 | 用法与范围 |
| :-- | :-- | :-- |
| 请求接口 | 同步请求、会话、独立客户端 | `hitcronet.get()`、`Session`、`Client` |
| 异步请求 | asyncio、并发、任务取消 | `AsyncClient`、`async_get()`、`asyncio.gather()` |
| HTTP 协议 | HTTP/1.1、HTTP/2 | 由 Cronet 与服务端协商，`response.protocol` 查看结果 |
| HTTP/3 | 本地 HTTP/3 请求已验证通过 | 默认 `enable_quic=True`；本地自签名服务使用 `verify=False` 返回 `h3`，公网 UDP 通路尚未跑通 |
| 请求参数 | 查询参数、JSON、表单、原始请求体 | `params`、`json`、`data` |
| 上传 | 文件、multipart、生成器 | Requests 入口支持生成器；非 seek 数据先缓冲，超过 1 MiB 转磁盘 |
| 流式响应 | 按需读取、逐行消费、下载到文件 | `stream=True`、`iter_content()`、`iter_lines()`、`save()`；原生客户端另有 `download()` |
| 异步流式 | 异步分块读取与下载 | 原生响应的 `aiter_content()`、`aiter_lines()`、`aread()` |
| Cookie | 会话持久化、域名和路径匹配 | `Session.cookies` 使用 RequestsCookieJar；原生客户端使用标准 CookieJar |
| 重定向 | 历史记录、跳转限制、307/308 请求体回卷 | Requests 入口用 `allow_redirects`；原生客户端用 `follow_redirects` |
| Requests 兼容 | 请求准备、认证、hooks、重试、自定义适配器 | `PreparedRequest`、Basic / Digest、`Retry`、`mount()` 等 |
| 请求重试 | 原生同步/异步客户端内置重试策略 | 0.1.1：`retry=RetryConfig(...)`，默认关闭；Requests 使用 `HTTPAdapter(max_retries=...)` |
| 超时与清理 | 超时、取消、重复关闭、Engine 复用 | Requests 入口按阶段超时；`Client` / `AsyncClient` 按总时间超时 |
| 代理 | HTTP、HTTPS、SOCKS5、SOCKS5h、显式直连 | `Session(proxy=...)`、`session.proxies`、请求级 `proxies`；HTTP 认证、CONNECT、SOCKS5 认证已实测，HTTPS 代理传输未单独验证 |
| 证书验证 | 默认验证、显式关闭验证 | `verify=False`；自定义 CA 和客户端证书通过 Requests 标准传输处理 |
| 默认 TLS | Cronet / BoringSSL 默认握手 | 不传指纹配置即可，不需要手动列出密码套件 |
| 浏览器样本 | 内置配置、随机选择、自定义注册 | `profile`、`random=True`、`register_profile()` |
| TLS 原始指纹 | JA3、JA4_r、JA4_ro、套件及扩展顺序 | `fingerprint`、`ja3`、`ja4`、`TLSConfig`；需原始字段，不能仅传哈希 |
| 扩展 TLS | Key Share、Trust Anchor IDs、GREASE 签名算法 | `TLSConfig`；配置检查覆盖实际 TCP ClientHello |
| HTTP/2 指纹 | SETTINGS 值与顺序、窗口更新、伪头顺序、HEADERS 优先级 | `HTTP2Config` 或样本中的 `akamai_text`；独立 PRIORITY 帧暂不支持 |
| WebSocket | WS / WSS、文本、二进制、子协议、同步与异步收发 | `session.websocket()` / `client.websocket()`，复用 Engine、代理及证书配置 |
| 缓存 | 未实现磁盘缓存 | 每个客户端复用 Engine 与连接，连接复用不等于响应缓存 |

详细的传输回退、超时语义和指纹覆盖范围见下文。配置样本不代表完整浏览器行为，也不保证任何站点的检测结果。

## 📊 与其他 HTTP 库对比

下表按各项目的公开 API 和本项目当前实现整理，适合选择接入方向，不是同一机器、同一目标站点上的性能基准。`✅` 表示常规支持，`❌` 表示该项目的主流 Python 接口不提供该能力，`☑️` 表示依赖编译选项、平台或额外组件。

| 能力 | hitcronet | requests | aiohttp | httpx | pycurl | curl_cffi |
| :-- | :--: | :--: | :--: | :--: | :--: | :--: |
| HTTP/2 | ✅ | ❌ | ❌ | ✅ | ✅ | ✅ |
| HTTP/3 | ✅¹ | ❌ | ❌ | ❌ | ☑️² | ✅³ |
| 同步 API | ✅ | ✅ | ❌ | ✅ | ✅ | ✅ |
| 异步 API | ✅ | ❌ | ✅ | ✅ | ❌ | ✅ |
| WebSocket | ✅ | ❌ | ✅ | ❌ | ❌ | ✅ |
| 内置请求重试 | ✅⁴ | ☑️ | ❌ | ☑️ | ❌ | ✅⁵ |
| TLS 指纹 / 浏览器样本 | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ |
| 速度（定性） | 🐇🐇 | 🐇 | 🐇🐇 | 🐇🐇 | 🐇🐇 | 🐇🐇 |

¹ hitcronet 的 HTTP/3 依赖 Cronet QUIC、服务端和网络 UDP 通路；已验证同步、异步、Requests Session、流式读取和 UDP 不通时的 HTTPS 回退；公网环境仍取决于 UDP 可达性。TLS profile 可控制 QUIC 的 TLS 1.3 ClientHello；HTTP/2 指纹只用于 h2，不会改写 QUIC transport parameters 或 HTTP/3 SETTINGS。<br>
² pycurl 的 HTTP/3 取决于 libcurl 的编译后端和运行时 TLS / QUIC 依赖。<br>
³ curl_cffi 的 HTTP/3 也取决于其发布版本、底层 curl 构建和目标环境。<br>
⁴ 0.1.1 的 `Client` / `AsyncClient` 内置 `RetryConfig`，支持退避、Retry-After、方法限制和总截止时间；Requests 入口沿用 `HTTPAdapter(max_retries=Retry(...))`。这些是客户端请求重试，不是修改 Cronet 的内部重试。requests 需要配置 Adapter；httpx 传输层的 retries 主要针对连接失败。<br>
⁵ curl_cffi 的重试能力以其当前版本和接口为准，接入前仍应按实际版本测试。<br>

速度图标只是工程取舍的快速提示：hitcronet、httpx、pycurl、curl_cffi 都可能受 DNS、代理、连接复用、HTTP/2 协商、TLS 握手和响应体大小影响，不能用图标替代基准测试。

## 📦 安装

Windows x64 和 macOS arm64 预编译 wheel 也可从 [GitHub Releases](https://github.com/mr-keras/hitcronet/releases) 下载；下载后运行 `python -m pip install <wheel文件路径>`。GitHub tag：`v0.1.0`。

需要 **Python 3.9+**。从 PyPI 安装与当前系统及 Python 进程架构匹配的平台 wheel：

```sh
python -m pip install --upgrade pip
python -m pip install --only-binary=:all: hitcronet
```

动态库和内置指纹数据随 wheel 一起安装，导入后直接使用。无需下载额外的 Cronet 库、设置环境变量或传入库路径。`--only-binary=:all:` 确保使用预编译包；没有匹配的平台包时，pip 会直接提示，避免误走源码安装。

```python
import hitcronet

response = hitcronet.get("https://example.com", timeout=30)
print(response.status_code, response.protocol)
```

| 平台 | 源码构建配置 | 验证范围 |
| :-- | :-- | :-- |
| macOS arm64（Apple Silicon） | 已提供 | Chromium 145.0.7632.218 已实际构建并通过回归；当前库要求 macOS 12+ |
| macOS x64（Intel） | 已提供 | 尚未完成本项目的构建和运行验证 |
| Windows x64 | 已提供 | Chromium 145.0.7632.218 实际编译；完整回归与构建工具链见 [Windows 验证记录](native/windows/verification/README.md) |
| Windows arm64 | 已提供 | 尚未完成构建和运行验证 |
| Linux x64 | 已提供 | Ubuntu 24.04.5 x64 容器全量回归：199 passed、0 skipped；Apple Silicon 上使用 Rosetta 模拟，尚未验证 manylinux 基线 |
| Linux arm64 | 已提供 | 尚未完成运行验证 |

**构建配置不等于已发布的 wheel。** 首次发布和后续版本实际支持的平台，以 PyPI 该版本的文件列表为准。当前仓库尚未在所有平台完成验证；不要将平台目录或构建配置视为兼容性承诺。Python 进程的架构必须匹配，例如 Apple Silicon 上的 x64 Python 需要 x64 wheel。

维护者的原生构建和 PyPI 发布步骤见 [原生构建说明](https://github.com/mr-keras/hitcronet/blob/main/native/README.md) 与 [发布指南](https://github.com/mr-keras/hitcronet/blob/main/docs/publishing.md)。普通使用只需执行上面的 pip 安装命令。若 PyPI 尚未发布当前平台的 wheel，`--only-binary=:all:` 会明确失败；请查看该版本的文件列表，源码安装也需要与当前平台匹配的原生库。

## 🚀 快速开始

### 使用 Cronet 默认配置

```python
import hitcronet

response = hitcronet.get("https://tls.browserleaks.com/json", timeout=30)
response.raise_for_status()
print(response.protocol)
print(response.json())
```

未指定 `profile`，TLS 握手使用所加载 Cronet 库的默认配置。模块级普通请求完成后自动释放 Engine；流式响应需要读完或关闭。

### 选择浏览器样本并复用会话

```python
import hitcronet

with hitcronet.Session(profile="chrome158", timeout=30) as session:
    response = session.get("https://example.com", params={"page": 1})
    print(response.status_code, response.text)
    response = session.post("https://example.com/api", json={"message": "你好"})
    print(response.status_code)
```

`profile` 自动应用样本的 TLS、User-Agent 及可用的 HTTP/2 配置。包顶层导出 `get/post/request/head/put/patch/delete/options`、`Session/session`；`from hitcronet import requests` 也可使用相同的同步入口。

### 异步并发请求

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

单次异步请求也可使用 `await hitcronet.async_get(url)`；多个请求建议复用 `AsyncClient`。

## 📚 完整用法速查

### 顶层导入

```python
import hitcronet
from hitcronet import (
    Client, AsyncClient, Response, TLSConfig, HTTP2Config,
    JA3Fingerprint, JA4Fingerprint, ClientHello,
    WebSocket, AsyncWebSocket,
    requests,
)
```

常用对象和入口如下：

| 名称 | 作用 |
| :-- | :-- |
| `hitcronet.get()` / `post()` 等 | 单次同步请求，自动管理临时会话 |
| `hitcronet.async_get()` / `async_post()` 等 | 单次异步请求，使用 `await` 获取响应 |
| `hitcronet.Session` / `session()` | Requests 风格的长期会话，复用 Cookie、配置和 Engine |
| `hitcronet.Client` | 原生同步客户端，支持下载和 WebSocket |
| `hitcronet.AsyncClient` | asyncio 客户端，支持取消、异步流式读取和 WebSocket |
| `hitcronet.TLSConfig` | TLS、JA3 / JA4 和扩展握手配置 |
| `hitcronet.HTTP2Config` | SETTINGS、窗口更新、伪头顺序和 HEADERS 优先级 |
| `available_profiles()` / `get_profile()` / `register_profile()` | 查询、读取和注册浏览器样本 |

同步和异步入口均支持 GET、POST、PUT、PATCH、DELETE、HEAD、OPTIONS，也可用 `request()` / `async_request()` 指定方法。以上对象均可从 `hitcronet` 导入。

### 内置请求重试（0.1.1）

以下接口从 0.1.1 开始提供；旧版本用户请升级。Requests 兼容接口及依赖保持不变。[三平台回归记录](docs/retry-http3-validation.md)。

```python
from hitcronet import Client, AsyncClient, RetryConfig

retry = RetryConfig(max_retries=3, backoff_factor=0.5, max_delay=10)
with Client(retry=retry, timeout=30) as client:
    response = client.get("https://example.com/api")
    print(response.status_code, response.retry_count)
    response = client.get("https://example.com/api", retry=None)  # 此次关闭重试

async def fetch():
    async with AsyncClient(retry=retry, timeout=30) as client:
        return await client.get("https://example.com/api")
```

默认不重试；传入 `RetryConfig()` 后最多额外尝试 3 次。默认只重放 GET、HEAD、OPTIONS、PUT、DELETE，针对 429、502、503、504 和明确的临时网络错误。POST/PATCH 需显式加入 `allowed_methods`；仅在业务能安全重放时开启。证书错误、主动取消和参数错误不会重试。

退避为 0.5、1、2…秒，最多 `max_delay`；`Retry-After` 支持秒数或 HTTP 日期，也受上限和总超时约束。`Client` / `AsyncClient` 的总超时覆盖重试、等待及重定向。关闭客户端会中断等待，异步等待可取消且不阻塞事件循环。状态码重试耗尽返回最后一次响应，由 `raise_for_status()` 决定是否抛错；网络重试耗尽抛最后一次网络错误。

上传重试从原始文件位置回卷。流式响应交给调用方后不再重试读取错误，避免重复交付已消费的数据。重试次数不计为重定向历史，同一次请求的重定向共享重试预算。

HTTP/3 无需新增依赖，平台库已包含 QUIC。重复请求可经服务端 `Alt-Svc` 自动切到 `h3`；第一条请求可能仍为 HTTPS。`enable_quic=False` 强制禁用，UDP 不可用时回退 HTTPS。真实站点默认保持证书验证；本地自签名测试才显式使用 `verify=False`。TLS profile 可应用到 QUIC 的 TLS 1.3 ClientHello；`HTTP2Config` 仅控制 h2，不会改写 QUIC transport parameters 或 HTTP/3 SETTINGS。

### 单次同步请求

```python
import hitcronet

common = {
    "timeout": 30,
    "headers": {"Accept": "application/json"},
    "params": {"page": 1, "tag": ["a", "b"]},
}

r = hitcronet.request("GET", "https://example.com/api", **common)
r = hitcronet.get("https://example.com/api", **common)
r = hitcronet.head("https://example.com/api", **common)
r = hitcronet.post("https://example.com/api", json={"ok": True}, **common)
r = hitcronet.put("https://example.com/api/1", data=b"raw bytes", timeout=30)
r = hitcronet.patch("https://example.com/api/1", data={"name": "new"}, timeout=30)
r = hitcronet.delete("https://example.com/api/1", timeout=30)
r = hitcronet.options("https://example.com/api", timeout=30)

r.raise_for_status()
print(r.status_code, r.url, r.protocol, r.headers, r.content)
```

单次入口可以直接传 `profile`、`random`、`fingerprint`、`tls`、`ja3`、`ja4`、`http2`、`proxy`、`verify`、`enable_quic`、`enable_http2`、`enable_brotli`、`buffer_size` 和 `library_path`。这些是 Engine 配置；`headers`、`params`、`data`、`json`、`files`、`cookies`、`stream`、`follow_redirects` 和 `max_redirects` 是请求配置。

### Requests Session

```python
from hitcronet import requests

session = requests.Session(
    profile="chrome158",
    proxy="http://127.0.0.1:7890",
    timeout=30,
    headers={"Accept": "application/json"},
    cookies={"language": "zh-CN"},
    verify=True,
    enable_http2=True,
)
try:
    session.params = {"client": "hitcronet"}
    session.auth = ("user", "password")
    session.headers.update({"X-Client": "demo"})
    response = session.request(
        "POST", "https://example.com/api",
        json={"message": "hello"},
        allow_redirects=True,
    )
finally:
    session.close()
```

Session 请求方法都支持 `get()`、`head()`、`post()`、`put()`、`patch()`、`delete()`、`options()` 和通用 `request()`。单次请求还支持 `params`、`headers`、`cookies`、`data`、`json`、`files`、`auth`、`timeout`、`proxies`、`verify`、`cert`、`hooks`、`allow_redirects`、`stream`。`profile`、`tls`、`ja3`、`ja4`、`fingerprint` 和 `http2` 应在 Session 创建时设置。

### 原生 Client 参数

```python
from hitcronet import Client

client = Client(
    timeout=30,
    headers={"Accept": "application/json"},
    user_agent="my-client/1.0",
    accept_language="zh-CN,zh;q=0.9",
    enable_quic=True,
    enable_http2=True,
    enable_brotli=True,
    buffer_size=65536,
    proxy="DIRECT",
    verify=True,
    profile="chrome158",
    base_url="https://example.com/api/",
    follow_redirects=True,
    max_redirects=10,
)
try:
    response = client.get("/status", params={"detail": 1})
finally:
    client.close()
```

`Client.request()` 和各 HTTP 方法支持 `headers`、`timeout`、`follow_redirects`、`max_redirects`、`data`、`json`、`files`、`cookies`、`params` 和 `stream`。`base_url` 只能是没有查询串、片段和凭据的绝对 HTTP(S) 地址。原生 Client 不接收 Requests 的 `proxies`、`auth`、`hooks` 或自定义 CA 参数；代理使用 `proxy=`，客户端证书和自定义 CA 使用 Requests Session。

### AsyncClient 与取消

```python
import asyncio
from hitcronet import AsyncClient, RequestCancelled

async def main():
    async with AsyncClient(proxy="DIRECT", timeout=30) as client:
        response = await client.get("https://example.com")
        print(response.status_code)
        try:
            await client.post("https://example.com/upload", data=b"payload")
        except asyncio.CancelledError:
            # 底层 Cronet 请求会被取消，调用方仍收到 asyncio.CancelledError。
            raise

asyncio.run(main())
```

`AsyncClient` 的方法名与 `Client` 相同，调用时加 `await`。使用 `async with` 自动执行 `aclose()`；也可以显式 `await client.aclose()`。单次 `async_get()` 等入口会为非流式请求自动关闭客户端，流式响应则由响应关闭回调负责清理。

### 请求体和文件上传

```python
from hitcronet import Client

with Client(timeout=30) as client:
    client.post("https://example.com/json", json={"id": 1})
    client.post("https://example.com/form", data={"a": "1", "tag": ["x", "y"]})
    client.put("https://example.com/raw", data=b"bytes")
    with open("payload.bin", "rb") as source:
        client.put("https://example.com/file", data=source)
    with open("photo.jpg", "rb") as source:
        client.post("https://example.com/upload", data={"title": "photo"}, files={
            "file": ("photo.jpg", source, "image/jpeg", {"X-Part": "yes"}),
        })
```

`json` 不能和 `data` 或 `files` 同时传入。字典 `data` 编码为表单；bytes、str、可读取文件和生成器可作为请求体。非 seek 上传源会先缓冲，超过 1 MiB 时转为临时文件。调用方拥有并负责关闭传入的文件句柄。

### 响应读取和流式下载

```python
from hitcronet import Client

with Client(timeout=30) as client:
    with client.get("https://example.com/archive", stream=True) as response:
        response.raise_for_status()
        for chunk in response.iter_content(65536):
            process(chunk)

    client.download("https://example.com/archive", "archive.bin")
```

响应常用属性和方法包括 `url`、`status_code`、`reason`、`protocol`、`headers`、`history`、`ok`、`is_redirect`、`content`、`text`、`json()`、`raise_for_status()`、`iter_content()`、`iter_lines()`、`save()`、`close()`。原生异步响应另有 `aread()`、`aiter_content()`、`aiter_lines()`、`asave()` 和 `aclose()`。

### WebSocket

```python
from hitcronet import Client

with Client(proxy="DIRECT", timeout=30) as client:
    with client.websocket(
        "wss://example.com/socket",
        headers={"X-Token": "token"},
        subprotocols=["chat"],
        origin="https://example.com",
        timeout=10,
    ) as socket:
        socket.send("hello")
        print(socket.recv(timeout=10))
        socket.send(b"binary")
```

同步 WebSocket 提供 `send()`、`recv()`、`close()`、`protocol`、`close_code` 和 `close_reason`。异步版本通过 `await client.websocket(...)` 创建，使用 `await send()`、`await recv()` 和 `await close()`。消息只能由一个消费者读取；连接关闭或失败时抛出 `WebSocketClosed` / `WebSocketError`。

### 代理的三种写法

```python
from hitcronet import requests, Client

# Session 全局代理
with requests.Session(proxy="http://127.0.0.1:7890") as session:
    session.get("https://example.com")

# Requests 风格 Session 代理
with requests.Session() as session:
    session.trust_env = False
    session.proxies = {
        "http": "http://127.0.0.1:7890",
        "https": "http://127.0.0.1:7890",
    }
    session.get("https://example.com")

# 单次请求覆盖
with requests.Session() as session:
    session.get("https://example.com", proxies={
        "https": "socks5h://127.0.0.1:1080",
    })

# 原生客户端代理
with Client(proxy="socks5://user:password@127.0.0.1:1080") as client:
    client.get("https://example.com")
```

`proxy="DIRECT"` 表示直连。凭据中的特殊字符必须 URL 编码。Session 构造参数 `proxy=` 会关闭环境代理；如果直接设置 `session.proxies`，建议同时设置 `session.trust_env=False`。`NO_PROXY` 仍由 Requests 风格入口处理。

### TLS、指纹与 HTTP/2

```python
from hitcronet import Client, TLSConfig, HTTP2Config

tls = TLSConfig.from_ja3(
    "771,4865-4866-4867,0-23-65281-10-11-35-16-5-13-18-51-45-43-27-17513,29-23-24,0",
    signature_algorithms=(2052, 2053, 2054),
)
http2 = HTTP2Config.from_akamai(
    "1:65536;2:0;4:6291456;6:262144|15663105|0|m,a,s,p"
)
with Client(tls=tls, http2=http2, enable_quic=False) as client:
    client.get("https://example.com")
```

支持 `TLSConfig.from_ja3()`、`TLSConfig.from_ja4(value, groups=...)`、`TLSConfig.from_fingerprint()`、`TLSConfig.from_profile()`、`HTTP2Config.from_akamai()` 和 `HTTP2Config.from_fingerprint()`。`JA3Fingerprint.parse()`、`JA4Fingerprint.parse()` 可解析原始文本；只有哈希值时无法恢复原始密码套件和扩展顺序。`register_profile(name, sample)` 会先校验样本再在当前进程注册。

### 浏览器样本和随机选择

```python
from hitcronet import available_profiles, get_profile, register_profile, Client

print(available_profiles())
sample = get_profile("chrome158")
register_profile("my-browser", sample)

with Client(profile="my-browser") as client:
    client.get("https://example.com")
with Client(profile="chrome-random") as client:
    client.get("https://example.com")
```

`profile="random"`、`profile="chrome-random"`、`profile="safari-random"` 和 `random=True` 每个客户端只选择一次，保证同一客户端的 User-Agent、TLS 和 HTTP/2 配置一致。`profile` 不能和 `tls`、`ja3`、`ja4`、`fingerprint` 同时使用。

### 错误处理

```python
from hitcronet import Client, RequestError, RequestTimeout, HTTPError

try:
    with Client(timeout=5) as client:
        response = client.get("https://example.com")
        response.raise_for_status()
except HTTPError as exc:
    print("HTTP status error", exc.code, exc.url)
except RequestTimeout:
    print("request timed out")
except RequestError as exc:
    print("transport failed", exc)
```

原生接口主要异常为 `InitializationError`、`RequestError`、`RequestTimeout`、`RequestCancelled`、`TooManyRedirects`、`ClientClosedError`、`HTTPError`、`WebSocketError` 和 `WebSocketClosed`。Requests 入口保留 Requests 的异常体系，并将 Cronet 传输错误映射为 `ConnectionError`、`ReadTimeout` 或 `SSLError`。

### 自定义 Requests Adapter

```python
from hitcronet import requests
from hitcronet.requests.adapters import HTTPAdapter
from urllib3.util import Retry

with requests.Session() as session:
    adapter = HTTPAdapter(
        max_retries=Retry(total=3, status_forcelist=[429, 502, 503, 504]),
        profile="chrome158",
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.get("https://example.com")
```

`HTTPAdapter` 会按有效代理和证书验证配置缓存底层 Client。`max_retries` 是 urllib3 / Requests 层重试；它不是 Cronet 内部重试。自定义 CA、客户端证书、非数值 timeout 和标准 Requests Adapter 会按兼容规则回退到 Requests 传输。

## 🤝 Requests 风格接口

```python
from hitcronet import requests

with requests.Session() as session:
    session.headers.update({"Accept": "application/json"})
    response = session.post("https://example.com/api", json={"message": "你好"})
    response.raise_for_status()
    print(response.status_code, response.json())

    response = session.post("https://example.com/form", data={"tag": ["a", "b"]})
    print(response.text)
```

`hitcronet.requests` 现在复用 Requests 的请求准备、Session 和 Response 实现，以 Cronet 作为默认传输。安装时会同时安装 Requests 及 SOCKS 支持。

| 行为 | 支持内容 |
| :-- | :-- |
| 请求准备 | `Request`、`PreparedRequest`、`prepare_request()`、`send()` |
| 认证与环境 | Basic / Digest / `AuthBase`、netrc、环境代理、`NO_PROXY`、`trust_env` |
| 请求头与 Cookie | 大小写无关头、默认头删除、RequestsCookieJar、临时与持久 Cookie |
| 请求编码 | URL / params、表单、JSON、multipart 四元组及文件自定义头、文件与生成器 |
| 重定向 | `history`、`response.next`、跨主机认证移除、307/308 文件回卷 |
| 响应 | `request/connection/elapsed/cookies/links/apparent_encoding`、`raw.read()`、分块与逐行迭代 |
| 扩展接口 | `mount()`、自定义适配器、urllib3 `Retry`、Session 序列化及 Requests 子模块导入 |

```python
from hitcronet import requests
from hitcronet.requests.adapters import HTTPAdapter
from requests.auth import HTTPDigestAuth
from urllib3.util import Retry

with requests.Session() as session:
    session.auth = HTTPDigestAuth("user", "password")
    session.hooks["response"].append(lambda response, **kw: response.raise_for_status())
    session.mount("https://", HTTPAdapter(max_retries=Retry(
        total=3, backoff_factor=0.2, status_forcelist=[429, 502, 503, 504],
    )))
    response = session.get("https://example.com/api", params={"page": 1})
    print(response.headers.get("Content-Type"), response.cookies.get_dict())
```

### 长期复用 Session 与关闭

`session = requests.Session()` 和 `with requests.Session() as session:` 的请求、Cookie 和连接复用行为相同。`with` 在退出时自动调用 `close()`，发生异常也会执行；手动创建的 Session 则由调用方关闭，不能依赖垃圾回收来释放 Cronet Engine。

```python
from hitcronet import requests

session = requests.Session(profile="chrome158", timeout=30)
try:
    session.headers.update({"Accept": "application/json"})
    session.cookies.set("language", "zh-CN", domain="example.com", path="/")
    for page in range(1, 4):
        response = session.get("https://example.com/api", params={"page": page})
        response.raise_for_status()
finally:
    session.close()
```

服务中可在启动时创建 Session，在服务关闭时调用 `close()`，不必每次请求后关闭。响应读完后连接可复用，Session 继续保持打开。模块级 `requests.get()` / `hitcronet.get()` 会管理临时 Session；`stream=True` 时还需读完或关闭响应。长期复用的 Session 不会因为某个响应读完而关闭。

### 参数放在哪里

| 参数 | `Session(...)` | `session.get/post/request(...)` | `Client(...)` / `AsyncClient(...)` |
| :-- | :-- | :-- | :-- |
| 浏览器 / TLS / HTTP/2 | `profile`、`random`、`fingerprint`、`tls`、`ja3`、`ja4`、`http2` | 在创建 Session 时配置；单次模块级 `hitcronet.get(...)` 可直接传入 | 在创建客户端时配置 |
| 代理 | `proxy="http://..."`，或设置 `session.proxies` | `proxies={"http": "...", "https": "..."}` | `proxy="..."`，整个客户端复用 |
| 证书 | `verify=True/False`，或设置 `session.verify` / `session.cert` | `verify=True/False/CA路径`、`cert=证书路径或二元组` | `verify=True/False` |
| 超时 | `timeout=None`（默认）；可设数值或二元组 | `timeout=30` 或 `timeout=(10, 30)`；`None` 禁用 | 默认总超时 30 秒；请求时可覆盖 |
| 请求默认值 | `headers`、`cookies`；属性 `params`、`auth`、`hooks` | `headers`、`cookies`、`params`、`auth`、`hooks` 覆盖 / 合并 | `headers`、`cookies`、`user_agent`、`accept_language` |
| 请求体 / 流式读取 | 每次请求传入 | `data`、`json`、`files`、`stream` | 每次请求传入 |
| 重定向 | `max_redirects=30`（默认） | `allow_redirects=False`；`Session.head()` 默认不跟随 | `follow_redirects`、`max_redirects=10`；请求时可覆盖 |
| 协议开关 | `enable_quic`、`enable_http2`、`enable_brotli` | 在创建 Session 时配置 | 同左，默认均为 `True` |
| 接收缓冲 | `buffer_size=65536` | 在创建 Session 时配置 | 同左，范围 1–2147483647 |
| 基础 URL | 使用完整 URL | 使用完整 URL | `base_url="https://example.com/api/"`，请求可用相对 URL |

`session.get(url, profile="...")` 或 `session.get(url, proxy="...")` 不是有效写法；指纹放在 Session 构造参数，单次代理用复数 `proxies`。`Session` 的 `timeout` 是本项目提供的构造参数，`session.timeout = 30` 不会设置请求默认超时。`Client` / `AsyncClient` 不接收 Requests 风格的请求级 `proxies`、`auth`、`hooks` 或自定义 CA。

### 查询参数、请求体与上传

```python
from hitcronet import requests

with requests.Session(timeout=30) as session:
    response = session.get("https://example.com/search", params={"q": "中文", "page": 1})
    response = session.post("https://example.com/api", json={"message": "你好"})
    response = session.post("https://example.com/form", data={"tag": ["a", "b"]})
    response = session.put("https://example.com/raw", data=b"raw bytes")
    with open("photo.jpg", "rb") as source:
        response = session.post("https://example.com/upload", files={
            "file": ("photo.jpg", source, "image/jpeg"),
        }, data={"title": "照片"})
```

`params` 编码 URL 查询串，`json` 编码 JSON，请勿与 `data/files` 混用。`data` 字典编码表单，bytes/str 作为原始请求体；`files` 生成 multipart，文件句柄需由调用方关闭。

### 传输选择和兼容边界


- 普通请求使用 Cronet；同一适配器按有效代理和证书验证设置复用 Engine，重定向和 Cookie 完全由 Requests 管理。模块级非流式请求完成后释放 Engine，流式请求在读完或关闭响应时释放。
- 自定义 CA 文件/目录和客户端证书使用 Requests 标准传输。`socks5h://`、数值/二元组 timeout 和 urllib3 Timeout 均走 Cronet。PyPI 平台 wheel 包含代理、`verify=False` 和 TLS 指纹扩展；自定义 CA 与客户端证书仍走标准传输。
- 设置了 `profile/fingerprint/tls/ja3/ja4/http2` 时，要求标准传输的选项会明确报错，避免丢失 TLS 指纹。自定义适配器有独立配置；重新挂载 Cronet `HTTPAdapter` 时需要重新传入指纹等 Engine 选项。
- Requests 入口数值 timeout 对首阶段和读取分别生效，二元组分别指定两阶段超时。首阶段截止到收到响应头，包含连接、上传和等待响应头；读取阶段在每次原生 Read 时启动，暂停消费不计时。首阶段不是 urllib3 精确的 TCP/TLS 连接超时，因此不宣称完全等价。`Client/AsyncClient` 保留原有总超时。
- Cronet 会自动解压响应，`raw` 提供解码后的字节；`raw.read(decode_content=False)` 不能取回压缩报文。需要压缩原始字节时可挂载 Requests 原生 `requests.adapters.HTTPAdapter`。
- 非 seek 上传源先写入临时缓冲，超过 1 MiB 转磁盘；不支持无限或边生产边上传的 Cronet 请求。连接池大小和阻塞参数仅控制标准传输，Cronet 连接调度由 Engine 管理。Cronet 的传输失败映射为 Requests ConnectionError/ReadTimeout/SSLError，但其错误分类、标量超时和重试时机不保证与 urllib3 逐项一致。

`response.get_header()/get_headers()/save()` 和 `session.websocket()` 保留为扩展方法；原生 `Client` / `AsyncClient` 的响应和异常接口保持独立。下面关于标准 CookieJar、总超时和原生 Response 的说明适用于这两个客户端。

## ⚡ 同步与异步客户端

```python
from hitcronet import Client

with Client(timeout=30) as client:
    response = client.post("https://example.com/api", json={"count": 1}, timeout=10)
    print(response.status_code, response.protocol)
    print(response.get_headers("Set-Cookie"))

    with open("payload.bin", "rb") as source:
        response = client.put("https://example.com/upload", data=source)

    with open("photo.jpg", "rb") as source:
        response = client.post("https://example.com/upload",
                               data={"title": "照片"},
                               files={"file": ("photo.jpg", source, "image/jpeg")})
```

```python
import asyncio
from hitcronet import AsyncClient

async def main():
    async with AsyncClient() as client:
        responses = await asyncio.gather(
            client.post("https://example.com/api", json={"id": 1}),
            client.get("https://example.org"),
        )
        for response in responses:
            response.raise_for_status()
            print(response.status_code)

asyncio.run(main())
```

异步客户端构造时加载和初始化 Engine；请求等待、multipart 文件准备和 `aclose()` 不阻塞事件循环。取消 asyncio Task 会取消底层请求并保留 `asyncio.CancelledError`。

## 📥 流式响应与下载

```python
from hitcronet import requests

with requests.get("https://example.com/archive", stream=True) as response:
    response.raise_for_status()
    for chunk in response.iter_content(65536):
        print(len(chunk))
```

`stream=True` 在收到响应头后返回；调用方取下一块时才调用 Cronet `Read()`，每个响应最多保留一个原生读取缓冲，不在后台积累整个响应。应使用上下文管理器或显式 `response.close()`；提前停止读取会取消剩余请求。`Client` / `AsyncClient` 的总超时包含调用方暂停读取的时间；Requests 入口的读超时只在实际读取时计时。

- `iter_content(chunk_size)` 产生 bytes；`iter_lines()` 产生去除换行符的 bytes 行。
- `response.content/text/json()` 会完整读入内存。流式响应只能消费一次；通过 `content` 完整缓存后可重复访问。
- `response.save(path_or_binary_file)` 逐块写出；`client.download(url, path)` 同时检查 HTTP 状态。
- 异步读取使用 `async for chunk in response.aiter_content()` 或 `await response.aread()`，关闭使用 `await response.aclose()`。

```python
async def download(client):
    response = await client.get("https://example.com/archive", stream=True)
    async with response:
        async for chunk in response.aiter_content(65536):
            print(len(chunk))
    await client.download("https://example.com/archive", "archive.bin")
```

## 📋 响应、重定向与异常

以下编码与原生异常说明针对 `Client` / `AsyncClient`；Requests 入口的 Response 沿用 Requests 的编码和异常行为。

`Response` 提供 `url/status_code/reason/protocol/headers/history`、`ok`、`is_redirect`、`raise_for_status()`、`content/text/json()`。文本按 Content-Type charset 解码，未知编码回退 UTF-8，非法字节替换；可设置 `response.encoding`。JSON 使用标准库对原始 bytes 解码，支持 BOM 和 UTF-16/32。

HTTP 404/500 正常返回；只有调用 `raise_for_status()` 才抛 `HTTPError`，其 `response` 指向原响应。传输错误为 `RequestError`，超时为 `RequestTimeout`，关闭取消为 `RequestCancelled`。requests 入口使用 Requests 的异常体系；其 HTTPError 也可由 hitcronet.HTTPError 捕获。

原生 `Client` / `AsyncClient` 默认最多跟随 10 次重定向，可设置 `max_redirects`；Requests 入口沿用 Requests 默认的 30 次限制。`Client` 使用 `follow_redirects=False`，Requests 入口使用 `allow_redirects=False` 禁止跟随。不跟随时也保存 Cookie。301/302/303 按方法规则转换，307/308 回卷并重发请求体。每次跳转重新选择 Cookie，并按各自的策略移除跨域认证信息。原生客户端的所有跳转共享同一个总超时；Requests 入口按每次请求的阶段超时处理。

## 🔐 代理、证书与 TLS

### Session 统一设置代理

代理可以直接在 Session 设置，同一 Session 的后续请求自动使用：

```python
from hitcronet import requests

session = requests.Session(
    proxy="http://user:password@127.0.0.1:7890",
    profile="chrome158",
    timeout=30,
)
try:
    response = session.get("https://example.com")
    print(response.status_code)
finally:
    session.close()
```

构造参数 `proxy=` 会同时设置 HTTP / HTTPS 代理，并自动设为 `trust_env=False`，避免环境变量覆盖。支持 `http://`、`https://`、`socks5://`、`socks5h://`；`proxy="DIRECT"` 显式直连。URL 中的 `https` 字典键表示目标地址的协议；HTTPS 目标通过普通 HTTP 代理时，代理 URL 仍写 `http://...`。

### Requests 风格代理与单次覆盖

```python
from hitcronet import requests

with requests.Session(timeout=30) as session:
    session.trust_env = False
    session.proxies.update({
        "http": "http://127.0.0.1:7890",
        "https": "http://127.0.0.1:7890",
    })
    response = session.get("https://example.com")
    # 只为这次请求切换代理，不修改 Session 默认值
    response = session.get("https://example.com", proxies={
        "https": "socks5h://user:password@127.0.0.1:1080",
    })
    # 清除会话中两个协议的代理；trust_env=False 避免再读取环境代理
    session.proxies.clear()
```

模块级 `requests.get(url, proxies={...})` 也支持单次代理；`hitcronet.get(url, proxy="...")` 是统一设置两个协议的快捷入口。更改代理后按有效代理和证书配置复用或创建 Engine，无需重建 Session；此前的 Engine 保留到 `session.close()`。

`Session()` 默认 `trust_env=True`，沿用 Requests 的 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY` 和 `NO_PROXY` 环境设置。使用 `session.proxies` 明确指定代理时，建议先设置 `session.trust_env=False`。仅传 `proxies={}` 不会关闭 Session 或环境中的代理；需要保证直连时使用独立的 `Session(proxy="DIRECT")`。

### 证书验证

```python
from hitcronet import requests

with requests.Session(timeout=30) as session:
    response = session.get("https://example.com")                 # 默认验证
    response = session.get("https://localhost:8443", verify=False)  # 测试自签名服务
    response = session.get("https://example.com", verify="ca.pem") # 自定义 CA
    response = session.get("https://example.com", cert=("client.pem", "client.key"))
```

自定义 CA 和客户端证书通过 Requests 标准传输处理，不支持同时应用 Cronet 指纹。需要默认应用时，设置 `session.verify` 和 `session.cert`。

### 原生客户端与 TLSConfig


```python
from hitcronet import Client, TLSConfig

with Client(proxy="http://user:password@127.0.0.1:8080") as client:
    print(client.get("https://example.com").status_code)

with Client(proxy="socks5://user:password@127.0.0.1:1080") as client:
    print(client.get("https://example.com").status_code)

tls = TLSConfig(
    cipher_suites=("TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
                   "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384"),
    curves=("X25519", "P-256"),
    alps="old",
    permute_extensions=False,
)
with Client(proxy="DIRECT", tls=tls) as client:
    print(client.get("https://example.com").protocol)
```

每个 Engine 配置一个代理，支持 `http://`、`https://`、`socks5://`、`socks5h://` 和 `DIRECT`；凭据中的特殊字符需 URL 编码。未指定代理时使用 Cronet 的系统代理行为。HTTP 代理支持认证和 HTTPS CONNECT，SOCKS5 支持 RFC 1929 用户名密码认证。`socks5h://` 显式使用原生 SOCKS5 远端域名解析；当前 Cronet 的 `socks5://` 同样发送目标域名。本机测试覆盖普通 HTTP 代理认证、CONNECT 和 SOCKS5 认证；未单独验证 TLS 连接到 HTTPS 代理。

默认验证服务端证书。`Client(verify=False)` 显式关闭验证，也适用于同一 Engine 的 WSS；此选项适合受控测试服务。原生 `Client` / `AsyncClient` 暂不支持自定义 CA 文件和客户端证书；Requests 入口通过标准传输处理这两项配置。

`TLSConfig` 的名称配置入口可设置 **TLS 1.2** 密码套件及顺序、受支持曲线、ALPS 新旧扩展编号和扩展随机排列开关；此入口的 TLS 1.3 密码套件保持 BoringSSL 默认。不支持的名称会报错。原始 JA3 / JA4_r / JA4_ro 配置入口还可控制 TLS 1.3 密码套件及扩展顺序。JA3 不包含签名算法，若要同时匹配样本 JA4，需传入样本的 `signature_algorithms`；JA4 不包含曲线组，需显式传入 `groups`。JA4_r 已排序，不能恢复样本原始顺序；需要原始顺序时使用 JA3 或 JA4_ro。TLS profile 测试检查了实际 TCP 和 QUIC 首次 ClientHello；QUIC 使用其中适用的 TLS 1.3 字段。名称配置入口仍按 TCP 选项定义。样本冒烟结果见 `native/macos/README.md`。

## 🎯 浏览器样本与指纹配置

内置 profile 可直接按名称使用，并自动设置样本的 User-Agent：

```python
from hitcronet import Client, requests, available_profiles

print(available_profiles())  # chrome140–chrome158、Safari 兼容模板及原有采集样本
response = requests.get("https://example.com", profile="chrome158")

with Client(profile="chrome158") as client:
    response = client.get("https://example.com")
```

`AsyncClient` 和 `requests.Session` 也支持 `profile="chrome158"`。可用 `user_agent="..."` 覆盖默认 User-Agent。`profile` 与 `fingerprint`、`tls`、`ja3`、`ja4` 互斥；没有指定 profile 时保持原有行为。

当前内置 `chrome158` 来自用户提供并已通过 TCP ClientHello 对齐检查的样本，固定该样本的扩展顺序；名称表示样本标签，不改变底层 Chromium 145 引擎版本，也不代表已完整模拟 Chrome 158。profile 同时应用 TLS、User-Agent 和样本中的 HTTP/2 Akamai 配置。`chrome158-headless-macos` 来自本机 Chrome 158.0.8127.108 Headless 的采集；`cronet145` 来自原生引擎基线。

新增 Chrome 140–158 名称入口及 `safari180`、`safari184`、`safari260`（Safari 18.0、18.4、26.0）兼容模板。来源与覆盖范围如下：

| 配置 | 来源与限制 |
| --- | --- |
| chrome140–chrome143 | 用户提供的 `tls_fingerprint_db` 样本，排除携带 PSK 扩展的恢复连接；浏览器版本来自样本 UA，未独立验证 |
| chrome150、chrome151、chrome152、chrome154 | curl-impersonate 的公开签名数据，保留来源文件和提交号 |
| chrome144–149、chrome153、chrome155–157 | 最近版本的派生模板，TLS/HTTP2 沿用来源版本，仅替换 UA 版本；不代表这些版本的独立采集 |
| safari180、safari184、safari260 | curl-impersonate Safari 签名的兼容模板；省略引擎不支持的旧密码套件和 SHA-1 签名，折叠重复签名算法；证书压缩等扩展载荷仍采用 Cronet 行为，不能声称与真实 Safari 完全一致 |

`get_profile(name)["source"]` 可查看新增配置的来源、基础版本及差异。数据库中部分 Safari UA 对应 Chrome TLS 特征，因此没有直接按 UA 将这些数据当作 Safari。导入的模板及其来源说明随包发布，不需要访问本地数据库。

随机参数适用于 `Client`、`AsyncClient`、`Session`、模块级同步及异步请求：

```python
import hitcronet

response = hitcronet.get("https://example.com", random=True)
with hitcronet.Session(profile="chrome-random") as session:
    response = session.get("https://example.com")
with hitcronet.Client(profile="safari-random") as client:
    response = client.get("https://example.com")
```

`profile="random"` 等价于 `random=True`，从 Chrome/Safari 内置配置中选择，包含上表的派生与兼容模板，排除 Headless 和 Cronet 基线。每个 Client/Session 初始化时只抽取一次，保证 UA、TLS、HTTP/2 及后续连接一致；模块级独立请求分别抽取。随机选择不打乱密码套件或 TLS 扩展。`random` 只接受布尔值，`random=True` 与显式 `profile` 互斥；限定浏览器时使用对应的随机选择器。

`get_profile("chrome158")` 返回独立的样本字典，修改它不会改变内置数据；`TLSConfig.from_profile("chrome158")` 只读取 TLS 配置。内置数据随 Python 包发布，不依赖测试目录。

已有完整指纹样本时，直接传 `fingerprint=样本字典`，自动从 JA3 提取曲线组和发送顺序，从 JA4 提取签名算法，并检查字段是否一致：

```python
from hitcronet import Client, requests, get_profile

sample = get_profile("chrome158")  # 也可读取你自己保存的 JSON 样本

with Client(fingerprint=sample) as client:
    response = client.get("https://example.com")
    print(response.status_code)

# 单次请求也支持同样的参数
response = requests.get("https://example.com", fingerprint=sample)
```

`AsyncClient(fingerprint=sample)` 和 `requests.Session(fingerprint=sample)` 同样适用。内置样本随包安装，无需测试目录或额外下载。profile 可用于 QUIC TLS 1.3，需要原生指纹补丁 v3；QUIC 会将 TCP profile 投影到可用的 TLS 1.3 字段，并使用 h3 ALPN / QUIC transport parameters。TLS 1.2-only 等不兼容 profile 请设置 `enable_quic=False`。显式 `key_shares` 必须遵循 `groups` 的相对顺序。

字典支持 `ja3_text`（或原始 `ja3`）、`ja4_ro` / `ja4_r`（或原始 `ja4`），以及显式的 `groups`、`signature_algorithms`、`alpn`。只有 JA4 时必须提供 `groups`；只有 JA3 时签名算法采用默认值，可通过 `signature_algorithms` 补充。也可用 `Client(fingerprint="771,...")` 或已有的 `Client(ja3="771,...")` 只设置 JA3。哈希值无法还原原始配置。

可通过 `TLSConfig.from_fingerprint(sample)` 得到可复用的配置。`fingerprint` 与 `tls`、`ja3`、`ja4` 参数互斥。样本中的 User-Agent 仍通过 `user_agent` 显式设置；`fingerprint` 入口配置 TLS，并自动读取可用的 `akamai_text` 作为 HTTP/2 配置。

访问 IP 地址时不会发送域名型 SNI（扩展 0），这一兼容修正从 0.1.2开始提供。其余指纹字段和顺序保持配置值，但实际 JA3/JA4 会因省略 SNI 改变；域名请求仍发送正常 SNI。[修复验证](docs/sni-http3-fix-20261211.md)。

## 🛠️ HTTP/2 与扩展 TLS 配置

```python
from hitcronet import HTTP2Config, TLSConfig, Session, register_profile

http2 = HTTP2Config.from_akamai(
    "1:65536;2:0;4:6291456;6:262144|15663105|0|m,a,s,p"
)
with Session(http2=http2) as s:
    print(s.get("https://example.com").status_code)
```

`HTTP2Config` 控制 SETTINGS 值与发送顺序、连接 WINDOW_UPDATE、四个伪头的顺序及 HEADERS 是否带优先级。独立 PRIORITY 帧暂不支持；解析非零 PRIORITY 样本时明确报错。HTTP/2 配置不禁用 QUIC；仅在协商 h2 时生效，不启用 HTTP/2 时不能传该配置。`profile` 或 `fingerprint` 字典中的 `akamai_text` 自动应用，可用显式 `http2` 覆盖。抓包验证覆盖默认样本和乱序 SETTINGS/伪头自定义配置，不代表所有 HTTP/2 行为已模拟浏览器。

TLS 原始指纹配置新增 `key_shares=(29, 23)`、`trust_anchors=("010203", "abcd")` 和 `grease_signature_algorithms=True`。前者必须属于 supported groups，Trust Anchor IDs 为十六进制字符串并需要扩展 51764。平台 wheel 中的原生库提供这些设置，已有抓包测试检查扩展内容。`TLSConfig.from_fingerprint(sample)` 会读取同名字段。

`register_profile("my-browser", sample)` 可验证并注册有原始 JA3/JA4 的真实样本；也可传 JSON 文件的 `pathlib.Path`。随后 `Session(profile="my-browser")` 使用该样本。`profile` 还可以直接传字典或 JSON Path。注册不改写内置配置，不自动生成未经采集的浏览器版本。

## 🔌 WebSocket

```python
from hitcronet import requests

with requests.Session(timeout=30) as session:
    with session.websocket("wss://example.com/socket", subprotocols=["chat"]) as ws:
        ws.send("hello")
        print(ws.recv(timeout=10))
        ws.send(b"\x00\x01")
```

`Client.websocket()` 提供相同的同步用法；异步连接使用 `AsyncClient`：

```python
async def websocket_example(client):
    async with await client.websocket("wss://example.com/socket") as ws:
        await ws.send("hello")
        print(await ws.recv(timeout=10))
```

支持 `ws://` / `wss://`、文本和二进制消息、额外请求头、Origin、子协议和关闭握手。`recv()` 返回 str 或 bytes，关闭后抛 `WebSocketClosed`，失败抛 `WebSocketError`。WebSocket 使用客户端的 Engine、代理和证书配置；连接前从客户端 CookieJar 选择 Cookie，但当前不提取握手响应的 Set-Cookie。收到的完整消息排队，应及时消费；不提供消息流或队列容量限制。单个连接应由一个消费者接收。

## 🧪 生命周期与测试

原生 `Client` 支持多个线程共享；Requests 风格 `Session` 包含可变的 headers、Cookie 和代理配置，并发线程建议分别创建 Session。HTTP/2、QUIC、Brotli 默认开启，实际协商取决于动态库和网络。`Client` / `AsyncClient` 默认总超时 30 秒；Requests 入口默认不设置超时，建议显式传入 `timeout`。原生取消是异步的，清理完成后返回，因此可能略晚于截止时间。

资源关闭规则：

| 对象 / 入口 | 关闭方式 |
| :-- | :-- |
| `hitcronet.get()` / `requests.get()`，非流式 | 自动关闭内部临时 Session，响应内容仍可读取 |
| 模块级请求，`stream=True` | 读完或 `response.close()` 后关闭内部临时 Session；推荐 `with` 响应 |
| 手动创建的 `Session` | 生命周期结束时 `session.close()`，或使用 `with`；读完响应不关闭 Session |
| `Client` | `client.close()` 或 `with Client() as client:` |
| `AsyncClient` | `await client.aclose()` 或 `async with AsyncClient() as client:` |
| `async_get()` 等单次异步请求 | 非流式自动关闭；流式读完或 `await response.aclose()`，推荐 `async with` 响应 |

原版 Requests 手动创建的 `Session()` 也需要调用方管理关闭；模块级 `requests.get()` 自动管理临时会话。垃圾回收和进程退出不等于有序执行 `Session.close()`。不要在每次请求后关闭需要长期复用的 Session。

原生客户端关闭会拒绝新请求、释放 WebSocket、取消和清理 HTTP 请求，再关闭 Engine；`close()` 可重复调用。Engine 关闭失败会保留资源，允许重试。未实现磁盘缓存。

安装开发依赖后运行测试：

```sh
python -m pip install -e '.[dev]'
python -m pytest -q --ignore=tests/test_11.py
```

开发与真实库测试的详细步骤见 [发布指南](https://github.com/mr-keras/hitcronet/blob/main/docs/publishing.md)。

| 验证内容 | 说明 |
| :-- | :-- |
| C ABI 测试替身 | ctypes 签名、上传回调、缓冲区所有权、并发、超时、取消与资源释放；需要 POSIX C 编译器 |
| 真实库集成 | 本地 HTTP / HTTPS、代理认证、WS / WSS、同步与异步请求、真实读超时 |
| 协议抓包 | TCP ClientHello、JA3 / JA4、扩展 TLS 字段与 HTTP/2 帧配置；本地证书生成需要 OpenSSL |
| 真实外网请求 | `tests/test_11.py` 请求 BrowserLeaks；保留为真实网络验证，结果依赖网络可达性 |
| macOS 全量回归 | 2026-12-09，macOS arm64，**198 passed、0 failures、0 errors、0 skipped**，40.44 秒 |
| Linux 全量回归 | 2026-12-10，Ubuntu 24.04.5 x64 / Python 3.12.3，**199 passed、0 failures、0 errors、0 skipped**，49.17 秒；Docker Desktop / Rosetta 模拟，真实 Linux x64 动态库；[报告](native/linux/verification/full-regression-20261210.xml) 与 [环境及复现说明](native/linux/verification/README.md)；公网 BrowserLeaks 脚本单独成功 |

回归报告见 [完整 JUnit 记录](https://github.com/mr-keras/hitcronet/blob/main/native/macos/verification/full-regression-20261209.xml)。`test_11.py` 在模块加载时执行外网请求，没有独立的 `test_*` 用例，因此不计入 198 项测试数量。未设置 `HITCRONET_TEST_LIBRARY` 时，使用该 fixture 的真实库测试会跳过；外网脚本仍然执行，需要可加载的真实库。测试替身不能代替真实网络验证。

## ❓ 常见问题

<details>
<summary><b>不传 profile，会不会使用空的 TLS 密码套件？</b></summary>

不会。不传指纹配置时使用 Cronet / BoringSSL 默认配置。IDE 的“空套件”提示表示没有发现测试用例，与 TLS 密码套件无关。

</details>

<details>
<summary><b>profile="chrome158" 会把内核变成 Chrome 158 吗？</b></summary>

不会。当前验证的原生库基于 Chromium 145；名称表示样本标签。profile 应用 TLS、User-Agent 和样本中可用的 HTTP/2 配置，覆盖范围与样本来源见上文。

</details>

<details>
<summary><b>为什么启用了 QUIC，响应仍然是 h2？</b></summary>

协议协商取决于服务端、代理和 UDP 通路。2026-12-09 公网复测发出 10 个 QUIC 包、收到 0 个，成功响应仍使用 HTTP/2。修复 QUIC 的证书开关后，本地临时 HTTP/3 服务已在 `verify=False` 下返回 `h3`；默认验证仍拒绝自签名证书。本地成功与公网 UDP 不通是两项独立结果。详细记录见 [HTTP/3 复测](https://github.com/mr-keras/hitcronet/blob/main/native/macos/README.md#http3-复测2026-12-09)。profile 现在可以应用到 QUIC 的 TLS 1.3 ClientHello；`HTTP2Config` 和 HTTP/3 SETTINGS、QUIC transport parameters 仍是分开的配置。

</details>

<details>
<summary><b>pip 提示没有匹配的分发包怎么办？</b></summary>

先更新 pip，并确认 Python 版本不低于 3.9。查看 PyPI 该版本是否发布了当前系统和 Python 进程架构的 wheel；未发布的平台暂不能通过预编译包安装。平台 wheel 已内置扩展库，正常安装无需配置动态库路径。

</details>

<details>
<summary><b>Requests 接口的所有请求都会经过 Cronet 吗？</b></summary>

普通请求默认使用 Cronet。自定义 CA、客户端证书会使用 Requests 标准传输；PyPI 平台 wheel 内置代理、证书验证开关、指纹及 WebSocket 所需扩展。启用指纹配置时，不兼容的标准传输选项会报错，具体规则见“Requests 风格接口”。自定义适配器自行决定传输方式。

</details>

## 🙏 致谢与第三方声明

| 项目 | 参考内容 |
| :-- | :-- |
| [Chromium / Cronet](https://chromium.googlesource.com/chromium/src/+/main/components/cronet/) | 原生网络栈与 C API |
| [cyCronet](https://github.com/2833844911/cyCronet) | 架构、扩展补丁适配及文档组织参考 |
| [python-cronet](https://github.com/lagenar/python-cronet) | Python Cronet 封装参考 |
| [tls_fingerprint_db](https://github.com/123xiao/tls_fingerprint_db) | 部分 TLS 样本来源 |
| [curl-impersonate](https://github.com/lexiforest/curl-impersonate) | 部分 Chrome / Safari 配置模板来源 |

项目元数据声明为 MIT。原生补丁、库和样本数据的第三方归属及许可证分别见 [原生第三方声明](https://github.com/mr-keras/hitcronet/blob/main/native/THIRD_PARTY_NOTICES.txt) 与 [指纹数据第三方声明](https://github.com/mr-keras/hitcronet/blob/main/src/hitcronet/profiles/THIRD_PARTY_NOTICES.txt)。
