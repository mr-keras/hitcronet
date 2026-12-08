# hitcronet

基于 **Cronet C API** 的 Python HTTP 客户端，提供同步、asyncio 和 requests 风格接口。每个客户端复用一个 Engine，支持请求体、Cookie、文件上传、按需流式下载。加载扩展版原生库后，还支持代理认证、证书验证开关、TLS 配置及 WebSocket。

## 安装与动态库

需要 Python 3.9+，以及匹配操作系统和 CPU 的 Cronet 动态库。本仓库不包含动态库，也不在安装时下载。

```sh
python -m pip install -e .
export HITCRONET_LIBRARY=/absolute/path/to/libcronet.dylib
```

也可以通过 `Client(library_path=...)`、`requests.Session(library_path=...)` 或单次 requests 请求的 `library_path` 指定路径。导入包不加载原生库。

标准接口参考 Chromium 141 的 C API，并已使用本机 Chromium **145.0.7632.218 / macOS arm64** 验证。代理、`verify=False`、`TLSConfig` 和 WebSocket 需要本仓库适配的扩展补丁；普通 Cronet 库仍可用于 HTTP 请求。缺少扩展时会明确报错。跨平台构建入口和完整补丁见 [原生构建说明](native/README.md)，本机动态库位置见 [macOS 构建记录](native/macos/README.md)。Windows x64、Linux x64、macOS x64 已提供构建配置，尚未在这些目标上编译验证。

## requests 风格接口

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

提供 `request/get/head/post/put/patch/delete/options`。`Session` 复用 Engine 和 CookieJar；模块级方法每次创建 Engine，非流式请求完成后关闭，流式请求在响应关闭时关闭。`head()` 默认不跟随重定向，其他方法默认跟随。

- `params` 支持字典、键值对序列、已编码字符串或 bytes；列表值展开为重复键。
- `data` 支持 bytes、UTF-8 字符串、表单字典/键值对序列，以及**可 seek 的二进制文件**。上传从文件当前位置开始，不关闭调用方的文件。
- `json` 使用标准库编码并设置 `application/json`，不能与 `data` 或 `files` 同时使用。
- `files` 支持文件对象、bytes，或 `(filename, file[, content_type])`。可与表单 `data` 同用。multipart 内容编码到临时缓冲，超过 1 MiB 转到磁盘；发送时分块读取。
- `cookies={...}` 为单次请求及同源重定向提供临时 Cookie。Session 自动保存服务端 `Set-Cookie`，遵守域名、路径、Secure 和过期规则。`session.cookies` 是标准库 `http.cookiejar.CookieJar`。构造时的 Cookie 字典绑定到首次访问的主机。
- 超时是一个总秒数；`timeout=None` 禁用，不支持连接/读取超时二元组。
- 请求头接受字典或键值对序列；忽略大小写覆盖默认值。响应头保持为有序元组，通过 `get_header()` / `get_headers()` 读取重复项。

这不是完整的 requests 替代品：没有自动重试、`auth`、`hooks`、环境变量代理配置或非 seek 上传流。代理、证书和 TLS 参数属于 Engine 设置，通过 Session 构造参数设置；模块级请求也接受 `proxy`、`verify` 和 `tls`。

## 同步与异步客户端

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

## 流式响应与下载

```python
from hitcronet import requests

with requests.get("https://example.com/archive", stream=True) as response:
    response.raise_for_status()
    for chunk in response.iter_content(65536):
        print(len(chunk))
```

`stream=True` 在收到响应头后返回；调用方取下一块时才调用 Cronet `Read()`，每个响应最多保留一个原生读取缓冲，不在后台积累整个响应。应使用上下文管理器或显式 `response.close()`；提前停止读取会取消剩余请求。总超时包含调用方暂停读取的时间。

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

## 响应、重定向与异常

`Response` 提供 `url/status_code/reason/protocol/headers/history`、`ok`、`is_redirect`、`raise_for_status()`、`content/text/json()`。文本按 Content-Type charset 解码，未知编码回退 UTF-8，非法字节替换；可设置 `response.encoding`。JSON 使用标准库对原始 bytes 解码，支持 BOM 和 UTF-16/32。

HTTP 404/500 正常返回；只有调用 `raise_for_status()` 才抛 `HTTPError`，其 `response` 指向原响应。传输错误为 `RequestError`，超时为 `RequestTimeout`，关闭取消为 `RequestCancelled`。requests 入口的 `RequestException`、`Timeout` 分别是对应别名。

默认最多跟随 10 次重定向，可设置 `max_redirects`。`Client` 使用 `follow_redirects=False`，requests 入口使用 `allow_redirects=False` 禁止跟随，返回空响应体的 3xx 响应。不跟随时也保存 Cookie。301/302/303 按方法规则转为 GET，307/308 回卷并重发请求体。每次跳转重新选择 Cookie，跨源跳转移除显式 Cookie、Authorization 和 Host；所有跳转共享同一个总超时。

## 代理、证书与 TLS（需要扩展版库）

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

每个 Engine 配置一个代理，支持 `http://`、`https://`、`socks5://` 和 `DIRECT`；凭据中的特殊字符需 URL 编码。未指定代理时使用 Cronet 的系统代理行为。HTTP 代理支持认证和 HTTPS CONNECT，SOCKS5 支持 RFC 1929 用户名密码认证。本机测试覆盖普通 HTTP 代理认证、CONNECT 和 SOCKS5 认证；未单独验证 TLS 连接到 HTTPS 代理。

默认验证服务端证书。`Client(verify=False)` 显式关闭验证，也适用于同一 Engine 的 WSS；此选项适合受控测试服务。暂不支持自定义 CA 文件和客户端证书。

`TLSConfig` 的名称配置入口可设置 **TLS 1.2** 密码套件及顺序、受支持曲线、ALPS 新旧扩展编号和扩展随机排列开关；此入口的 TLS 1.3 密码套件保持 BoringSSL 默认。不支持的名称会报错。安装指纹原生补丁后，原始 JA3 / JA4_r / JA4_ro 配置入口还可控制 TLS 1.3 密码套件及扩展顺序。JA3 不包含签名算法，若要同时匹配样本 JA4，需传入样本的 `signature_algorithms`；JA4 不包含曲线组，需显式传入 `groups`。JA4_r 已排序，不能恢复样本原始顺序；需要原始顺序时使用 JA3 或 JA4_ro。TLS 配置测试检查了实际 TCP ClientHello；不保证 QUIC 使用同样的自定义设置。样本冒烟结果见 `native/macos/README.md`。

### 简化指纹入口

内置 profile 可直接按名称使用，并自动设置样本的 User-Agent：

```python
from hitcronet import Client, requests, available_profiles

print(available_profiles())  # ('chrome158',)
response = requests.get("https://example.com", profile="chrome158")

with Client(profile="chrome158") as client:
    response = client.get("https://example.com")
```

`AsyncClient` 和 `requests.Session` 也支持 `profile="chrome158"`。可用 `user_agent="..."` 覆盖默认 User-Agent。`profile` 与 `fingerprint`、`tls`、`ja3`、`ja4` 互斥；没有指定 profile 时保持原有行为。

当前内置 `chrome158` 来自用户提供并已通过 TCP ClientHello 对齐检查的样本，固定该样本的扩展顺序；名称表示样本标签，不改变底层 Chromium 145 引擎版本，也不代表已完整模拟 Chrome 158。profile 应用 TLS 和 User-Agent，样本中的 HTTP/2 Akamai 指纹尚未实现。后续版本需取得对应样本并验证后加入。

`get_profile("chrome158")` 返回独立的样本字典，修改它不会改变内置数据；`TLSConfig.from_profile("chrome158")` 只读取 TLS 配置。内置数据随 Python 包发布，不依赖测试目录。

已有完整指纹样本时，直接传 `fingerprint=样本字典`，自动从 JA3 提取曲线组和发送顺序，从 JA4 提取签名算法，并检查字段是否一致：

```python
import json
from pathlib import Path
from hitcronet import Client, requests

sample = json.loads(Path("tests/fixtures/chrome158-fingerprint.json").read_text())

with Client(fingerprint=sample) as client:
    response = client.get("https://example.com")
    print(response.status_code)

# 单次请求也支持同样的参数
response = requests.get("https://example.com", fingerprint=sample)
```

`AsyncClient(fingerprint=sample)` 和 `requests.Session(fingerprint=sample)` 同样适用。动态库仍通过 `HITCRONET_LIBRARY` 或 `library_path` 指定。指纹配置自动使用 TCP，关闭 QUIC。

字典支持 `ja3_text`（或原始 `ja3`）、`ja4_ro` / `ja4_r`（或原始 `ja4`），以及显式的 `groups`、`signature_algorithms`、`alpn`。只有 JA4 时必须提供 `groups`；只有 JA3 时签名算法采用默认值，可通过 `signature_algorithms` 补充。也可用 `Client(fingerprint="771,...")` 或已有的 `Client(ja3="771,...")` 只设置 JA3。哈希值无法还原原始配置。

可通过 `TLSConfig.from_fingerprint(sample)` 得到可复用的配置。`fingerprint` 与 `tls`、`ja3`、`ja4` 参数互斥。样本中的 User-Agent 仍通过 `user_agent` 显式设置；该入口只配置 TLS。

## WebSocket（需要扩展版库）

```python
from hitcronet import Client

with Client() as client:
    with client.websocket("wss://example.com/socket", subprotocols=["chat"]) as ws:
        ws.send("hello")
        print(ws.recv(timeout=10))
        ws.send(b"\x00\x01")
```

```python
async def websocket_example(client):
    async with await client.websocket("wss://example.com/socket") as ws:
        await ws.send("hello")
        print(await ws.recv(timeout=10))
```

支持 `ws://` / `wss://`、文本和二进制消息、额外请求头、Origin、子协议和关闭握手。`recv()` 返回 str 或 bytes，关闭后抛 `WebSocketClosed`，失败抛 `WebSocketError`。WebSocket 使用客户端的 Engine、代理和证书配置；连接前从客户端 CookieJar 选择 Cookie，但当前不提取握手响应的 Set-Cookie。收到的完整消息排队，应及时消费；不提供消息流或队列容量限制。单个连接应由一个消费者接收。

## 生命周期与测试

同步客户端支持多个线程共享。HTTP/2、QUIC、Brotli 默认开启，实际协商取决于动态库和网络。默认总超时 30 秒；原生取消是异步的，清理完成后返回，因此可能略晚于截止时间。

请显式关闭客户端。关闭会拒绝新请求、释放 WebSocket、取消和清理 HTTP 请求，再关闭 Engine；`close()` 可重复调用。Engine 关闭失败会保留资源，允许重试。未实现磁盘缓存。

```sh
python -m pip install -e '.[dev]'
python -m pytest -q
HITCRONET_TEST_LIBRARY="$HITCRONET_LIBRARY" python -m pytest -q
```

常规测试编译 C ABI 测试库，检查 ctypes 签名、上传回调、缓冲所有权、并发、超时、取消及释放。需要 POSIX 和 C 编译器。真实库测试运行本地 HTTP/HTTPS、代理和 WebSocket 服务；证书测试需要 OpenSSL 命令。测试替身不代替真实网络验证。当前只验证 macOS arm64；HTTP/3 在本机网络中仍未验证成功，具体记录见原生构建文档。
