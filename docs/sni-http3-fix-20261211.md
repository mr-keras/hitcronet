# SNI / localhost HTTP/3 修复验证（2026-12-11）

本记录对应 **0.1.2**（2026-12-11）。

## 问题与修正

### IP profile TLS 失败

复现：0.1.1 使用 `profile="chrome142"` 请求本地 IP HTTPS，抛出 `ERR_SSL_PROTOCOL_ERROR`。新增回归测试在旧库上先验证失败，再验证修复后成功。

根因：Chromium 对 IP 字面量不设置 `ssl->hostname`，BoringSSL 正常省略域名型 SNI。但本项目的精确指纹扩展写入分支，把这个正常省略当作“请求扩展不可用”而中断整个握手。

修正：仅在配置无 hostname、且 BoringSSL 没有构造 ECH outer ClientHello 时，跳过 SNI。不会伪造域名、改写请求地址，也不会放宽其他扩展的校验。真实抓包检查保留原 JA3 除 SNI 外的全部字段与顺序；域名请求仍保留 SNI。省略 SNI 后实际 JA3/JA4 与域名样本自然不同。

证书验证仍默认开启；同一自签名服务的 `verify=False` 请求成功，默认验证请求仍被拒绝。

### localhost HTTP/3 对比误判

NetLog 显示 TCP 首先尝试 `::1`，失败后转到 IPv4；QUIC 则向 `::1` 发包，当时对比服务只有 IPv4 UDP 监听，因而连接被拒并回退 h2。

这是初版对比服务的监听配置问题。修复测试服务与对比脚本，使 localhost 场景同时监听 `127.0.0.1` 和 `::1` 的 QUIC UDP 端口。补齐后原生默认客户端正常升级为 h3，没有修改系统 DNS 或强制所有请求使用 IPv4。

当前浏览器 profile 仍描述 TCP TLS/HTTP2 配置，并保持禁用 QUIC。这里没有取消该约束，也没有宣称新增 Chrome QUIC 指纹仿真。

## 完整回归

| 平台 | 结果 | 用时 |
| --- | --- | --- |
| macOS arm64 | 230 passed，0 skipped | 51.69 秒 |
| Linux x64 | 230 passed，0 skipped | 59.38 秒 |
| Windows x64 | 228 passed，2 POSIX-only skipped | 90.72 秒 |

全部 0 failures、0 errors。Windows 的两个跳过仍为 POSIX 进程列表测试。Windows 统一构建门禁另有 **113 passed，0 skipped**。Linux 为 Docker Desktop / Rosetta x64 模拟。

新增 6 项测试覆盖两种 profile × 两种 origin（IP/域名）的 SNI 和证书校验、IP JA3 字段与顺序、localhost 双栈 HTTP/3。已有的域名精确 ClientHello、HTTP/2、自签名隔离、HTTPS 回退、重试等测试保持通过。

修复后重跑 curl_cffi 对比：IP / localhost 各六种模式，每种预热 8 次、正式 10 次；所有模式无错误。hitcronet 默认在两种 origin 上均为 h3；chrome142 在两种 origin 上均正常返回 h2。

## 产物与报告

- [macOS JUnit](../native/macos/verification/sni-http3-fix-20261211.xml)
- [Linux JUnit](../native/linux/verification/sni-http3-fix-20261211.xml)
- [Windows JUnit](../native/windows/verification/sni-http3-fix-20261211.xml)
- [三平台库哈希及补丁摘要](../native/sni-http3-fix-20261211.json)
- [对比报告及更正](http3-comparison-20261211.md)

完整补丁与 manifest 已同步更新，三个平台的源码状态和原生库均重新构建。本修复随 0.1.2 发布；已安装 0.1.1 的用户需要运行 `pip install --upgrade hitcronet` 升级。
