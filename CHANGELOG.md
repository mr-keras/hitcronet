# Changelog / 更新日志

## v0.1.2 — 开发中 / Unreleased

- 修复 TLS profile 访问 IP 地址因 SNI 不可用而握手失败；仅省略域名型 SNI，保留其他扩展和默认的证书验证。
- HTTP/3 本地测试及对比服务增加 IPv6 loopback UDP 监听，修正 localhost 只监听 IPv4 时的误判。
- 重建 Windows/Linux/macOS 原生库，更新补丁校验和与回归记录。

## v0.1.1 — 2026-12-11

- `Client` / `AsyncClient` 增加可配置请求重试、退避和 Retry-After；保留总超时、取消与上传回卷语义。
- 增加 HTTP/3 异步、Requests Session、流式及 UDP 不可用时回退验证。
- API/测试更新复用已验证原生库，不改动 Cronet 内部重试。

## v0.1.0 — 2026-12-10

- 首次 GitHub 版本：Windows x64 与 macOS arm64 平台 wheel、Linux x64 原生库和源码包。
- 同步/异步和 Requests 兼容接口，上传、流式响应、超时/取消、HTTP/SOCKS 代理、WebSocket。
- TLS/JA3/JA4、内置 profile、HTTP/2 配置及 HTTP/3 真实库验证。
- Windows 构建兼容修正纳入可校验补丁；支持显式 nightly Rust sysroot，Windows GCC C ABI 测试。
- 完整测试和限制见 [发布验证](docs/release-validation.md)。

Initial GitHub release with Windows x64/macOS arm64 wheels, the Linux x64 native
library, and a source archive. Includes sync/async and Requests-compatible APIs,
proxies, streaming, uploads, WebSocket, TLS/HTTP2 profiles, and local HTTP/3 tests.
Windows compatibility fixes and explicit nightly Rust configuration are tracked
in the source. See the verification report for platform coverage and exclusions.
