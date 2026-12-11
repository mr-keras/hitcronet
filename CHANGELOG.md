# Changelog / 更新日志

## v0.1.3 — 2026-12-11

- HTTP/3 支持应用 TLS profile 的 TLS 1.3 密码套件、曲线、key share 与签名算法；保留 h3 ALPN 和 QUIC transport parameters。
- 加入 QUIC ClientHello 抓包回归，覆盖 Chrome/Safari profile、IP/域名、同步/异步、Session 与 TCP 回退。
- 从 profile 的 groups 派生默认 QUIC key share 时，为混合曲线提供 X25519 兼容 share；明确指定 key_shares 时保留用户顺序。
- 提前拒绝 key shares 与 groups 顺序冲突的配置；签名算法 GREASE 使用独立随机槽，按连接生成。
- HTTP/2 SETTINGS 与 QUIC transport parameters / HTTP/3 SETTINGS 仍为不同配置面，未宣称完全浏览器仿真。
- 补齐 Windows 快照 tasklist 分支测试，覆盖空闲、Ninja/Siso、大小写及命令失败。


## v0.1.2 — 2026-12-11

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
