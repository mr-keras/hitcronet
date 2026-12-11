# hitcronet 与 curl_cffi HTTP/3 实测对比（2026-12-11）

> 后续修正：localhost 的 h2 结果来自初版服务只监听 IPv4 UDP，而 Cronet 尝试 `::1`。补齐 IPv6 监听后，默认客户端已正常协商 h3，不能把初版结果归为 hitcronet 不支持 localhost HTTP/3。IP profile 的 SNI 错误已在 0.1.2 源码及重建原生库中修复。见 [修复验证](sni-http3-fix-20261211.md)。本文初版数字保留为历史实测，以下附修复后结果。

结论：两者都能完成 HTTP/3 请求，但在本次实测构建中，QUIC Transport Parameters、HTTP/3 SETTINGS 和 ClientHello 不相同，不能视为同一套协议指纹。没有真实浏览器基线，也没有测站点风控通过率。

## 环境与方法

- 同一台 macOS 27.2.1 arm64 主机，Python 3.13.9。
- hitcronet 0.1.1 源码，Chromium Cronet 145.0.7632.218；未修改原生库。
- curl_cffi 0.16.0；libcurl/8.21.0-IMPERSONATE、BoringSSL、ngtcp2/1.20.0、nghttp3/1.15.0。
- 同一个 aioquic 1.2.0 本地服务和端口，同时支持 TLS HTTP/2、HTTP/1.1 和 UDP HTTP/3。
- 每次返回相同 64 KiB 数据；每种模式先预热 8 次，再测 30 次串行请求；正序、倒序各一轮。
- `proxy=DIRECT` / `trust_env=False`。临时自签名证书，两端仅在本地测试设置 `verify=False`。
- 服务端直接解析收到的 QUIC TLS ClientHello、Transport Parameters、HTTP/3 SETTINGS，保存 qlog；没有通过客户端标签推断协议。
- 额外测试 localhost 主机名和 UDP 不可用情况。localhost 与 IP 字面量两组的结果分别记录，不混入同一延迟统计。
- macOS 下为本进程预加载系统 CoreFoundation，以解决现有 curl_cffi wheel 的 `_CFArrayAppendValue` 符号导入问题；不修改系统或安装包。

## 1. 已协商 HTTP/3 时的服务端观察

以下两列是 `https://127.0.0.1:<port>`、hitcronet 默认配置与 curl_cffi `http_version=V3` 的实测值。正反序两轮的这些固定值相同。

| 项目 | hitcronet | curl_cffi |
| --- | --- | --- |
| 协议 | h3 / QUIC v1 | h3 / QUIC v1 |
| HTTP/3 QPACK_MAX_TABLE_CAPACITY（ID 1） | 65536 | 0 |
| HTTP/3 MAX_FIELD_SECTION_SIZE（ID 6） | 262144 | 4611686018427387903 |
| HTTP/3 QPACK_BLOCKED_STREAMS（ID 7） | 100 | 0 |
| HTTP/3 H3_DATAGRAM（ID 51） | 1 | 未发送 |
| 额外 SETTINGS | 有随机扩展条目 | 本次仅见上述 3 项 |
| QUIC initial_max_data | 15728640 | 1048576000 |
| QUIC initial_max_stream_data_bidi_remote | 6291456 | 32768 |
| QUIC initial_max_streams_bidi | 100 | 262144 |
| 首个收到的 UDP 数据报 | 1250 字节 | 1200 字节 |
| QUIC TLS key_share groups | 4588、29 | 29 |
| QUIC TLS supported_groups | 4588、29、23、24 | 29、23、24 |

上述值代表不同实现和配置，不是性能或模拟质量评分。随机扩展值、CID、端口不作为固定指纹差异依据。

curl_cffi 加上 `impersonate="chrome142"` 后，实际 key_share 变成 4588、29，请求包含浏览器风格头部；但本次观察到的 HTTP/3 SETTINGS 与上述 curl_cffi 默认 V3 值相同，所列流控参数也相同。因此这个构建的浏览器 profile 不意味着这些 HTTP/3 参数已经匹配 Chrome。

hitcronet 默认 H3 请求包含 `priority: u=1, i`，但没有自动设置完整 Chrome 请求头，User-Agent 为空。Cronet 网络栈不等于完整浏览器请求上下文。

## 2. 协议选择与 profile

| 场景 | 实测结果 |
| --- | --- |
| hitcronet 默认，IP 字面量 URL | 最初使用 h2，经 Alt-Svc 后变为 h3；两轮各 30 个计时请求全部为 h3 |
| curl_cffi 默认，无 http_version | 两轮均保持 h2；本次没有建立 QUIC 连接 |
| curl_cffi `http_version=V3` | 首次请求就是 h3；两轮各 30 个计时请求全部为 h3 |
| curl_cffi `http_version=V3ONLY` | UDP 可用时为 h3 |
| hitcronet `profile="chrome142"` | 当前源码会关闭 QUIC；localhost URL 实测为 h2 |
| curl_cffi `impersonate="chrome142", http_version=V3` | IP、localhost 两种 URL 均为 h3 |

还发现两个本地边界：

1. hitcronet 的 chrome142 profile 在本次 IP 字面量 URL + Python/OpenSSL TLS 服务上报 `ERR_SSL_PROTOCOL_ERROR`；使用 localhost 后请求成功。后续已定位到指纹模式不允许正常省略 SNI，0.1.2 修复为 IP 请求省略 SNI，并验证其他扩展顺序保持不变。
2. 使用 localhost 时，hitcronet 默认配置在本次 38 次请求内一直使用 h2，未观察到 QUIC 请求；即使同一服务的 UDP 可用，curl_cffi 显式 V3 可用 h3。这个观察不能用 IP URL 下的 H3 成功来掩盖，后续 NetLog 证实 QUIC 发往 `::1`，但初版服务仅监听 IPv4 UDP。修复测试服务的双栈监听后，两种 URL 均能协商 h3。

## 3. UDP 不可用

服务端仍通过 Alt-Svc 宣告 h3，但不监听 UDP；使用 localhost URL，每个可用场景预热 8 次、计时 3 次。

- hitcronet 默认：成功返回 h2。
- curl_cffi V3：成功回退 h2。
- curl_cffi V3ONLY：连接失败，符合其仅允许 HTTP/3 的模式。
- 两者的 chrome142 配置分别为 h2 / V3 回退 h2。

## 4. 本地延迟

只比较两者已经使用 H3 的 64 KiB 响应，不将 curl 默认 h2 的数字混进来。

| 两轮结果，单位 ms | hitcronet 默认 H3 | curl_cffi V3 |
| --- | --- | --- |
| p50：正序 / 倒序 | 1.65 / 1.82 | 1.38 / 1.37 |
| p95：正序 / 倒序 | 4.17 / 5.51 | 4.29 / 5.07 |
| 计时请求成功数 | 60 / 60 | 60 / 60 |

curl_cffi 在这个本地串行样本中的中位延迟较低；尾延迟范围重叠。这是带 Python 服务端观测开销的 loopback 测试，没有公网 RTT、丢包、并发和吞吐测试，不能外推公网速度或反爬通过率。

## 复现与原始记录

脚本：[tools/compare_http3.py](../tools/compare_http3.py)。运行需 aioquic、cryptography、h2、curl_cffi。

```sh
python tools/compare_http3.py --output /tmp/h3-ip --samples 30
python tools/compare_http3.py --output /tmp/h3-ip-reverse --samples 30 --reverse
python tools/compare_http3.py --output /tmp/h3-hostname --samples 30 --hostname localhost
python tools/compare_http3.py --output /tmp/h3-no-udp --samples 3 --hostname localhost --no-udp
```

本机 `dist/http3-comparison-20261211/` 保存五组完整 JSON/qlog（gzip）、精简 summary.json 和 SHA256SUMS.txt。它们包含服务器端真实观测，不是预设模板值。本次只做对比，没有修改或发布 hitcronet 的运行库。

## 修复后重跑

使用 0.1.2 源码及重建的 macOS 原生库，服务端补齐 IPv4/IPv6 UDP，同样的六种场景分别对 IP / localhost URL 测试，每种预热 8 次、正式请求 10 次。

- hitcronet 默认配置：两种 URL 全部正常，正式请求均为 h3。
- hitcronet chrome142：两种 URL 全部正常；按现有 TCP profile 定义使用 h2，没有 TLS 错误。
- curl_cffi：所有场景均正常；未显式指定 V3 时为 h2，指定 V3/V3ONLY 时为 h3。

本次更正针对兼容性与测试环境，不改变此前观察到的 QUIC / HTTP3 指纹差异，也不宣称完成 Chrome HTTP/3 指纹仿真。


## 2026-12-11 profile-over-QUIC follow-up

The original table above records the 0.1.2 behavior. The subsequent 0.1.3 release projects supported TLS 1.3 fields from a TCP profile into QUIC: cipher order, groups/key shares, signature algorithms and the profile extension order (with QUIC transport parameters and h3 ALPN). A local aioquic peer now captures and verifies the QUIC ClientHello for Chrome and Safari samples over both IP and hostname origins.

This does not make the HTTP/3 fingerprint identical to curl_cffi or Chrome: HTTP/3 SETTINGS, QUIC transport parameters, packet behavior and network paths remain independent. The comparison above still uses distinct QUIC implementations and measured values and should not be read as full browser equivalence.
