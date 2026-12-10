# macOS arm64 Cronet 构建记录

> 最新源码库：0.1.2 开发版（2026-12-11）已修复 IP profile 的 SNI 兼容问题并重建三平台库。当前库哈希及回归结果见 [修复验证](../../docs/sni-http3-fix-20261211.md)；下文保留早期构建的历史记录。

新构建请使用 [跨平台统一构建入口](../README.md) 及其完整补丁，下面的分步补丁命令保留为历史记录。

2026-12-08 在本机完成 Chromium 145.0.7632.218 的 Cronet C API 动态库构建，并通过 hitcronet 实际请求验证。

## 配置与补丁

`args.gn` 保存本次配置，显式使用 `/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk`，以及 Chromium 自带 libc++。其他机器需调整 SDK 路径；最低部署版本配置为 macOS 12.0，但本次没有在 macOS 12 上测试。

`initialize-command-line.patch` 修复独立动态库缺少 `base::CommandLine` 初始化的问题。未修复时，首次请求会在 `net::TrustStoreChrome::InitializeConstraintsOverrides()` 调用 `base::CommandLine::ForCurrentProcess()` 时触发断言并中止 Python。补丁在创建线程池之前初始化命令行，并保留调用进程已有的初始化。

在依赖和工具链已准备好的 Chromium 源码根目录中执行（替换下方仓库路径）：

```sh
git apply /path/to/hitcronet/native/macos/initialize-command-line.patch
mkdir -p out/Cronet-mac-arm64
cp /path/to/hitcronet/native/macos/args.gn out/Cronet-mac-arm64/args.gn
gn gen out/Cronet-mac-arm64
ninja -C out/Cronet-mac-arm64 cronet -j 6
```

该记录不是完整的 Chromium 源码和依赖下载教程。补丁面向上述版本；后续版本需检查是否已修复。

## 本机产物与构建验证

本节记录构建目录中的库如何用于维护者验证。普通用户应从 PyPI 安装平台 wheel；wheel 已经把验证过的库放入包内，不需要执行下面的环境变量配置。

本次生成的 arm64 动态库约 30 MB，位于：

```text
/Users/apple/chromium-work/chromium-145/src/out/Cronet-mac-arm64/libcronet.145.0.7632.218.dylib
```

在运行 Python 的同一终端设置：

```sh
export HITCRONET_LIBRARY=/Users/apple/chromium-work/chromium-145/src/out/Cronet-mac-arm64/libcronet.145.0.7632.218.dylib
```

随后可使用 `Client()` 或 `AsyncClient()`。这是本地源码构建验证路径；发布到 PyPI 时会把通过验证的库复制到 `src/hitcronet/_lib/macos-arm64/`，由 wheel 自动安装。

## 验证结果

在 hitcronet 根目录执行：

```sh
HITCRONET_TEST_LIBRARY="$HITCRONET_LIBRARY" PYTHONPATH=src python3 -m pytest -q
```

结果为 **44 passed**，包含真实库的同步/异步 HTTP 集成测试：重复响应头、404、重定向、停止跟随重定向、大响应读取、超时取消和并发。

此外，通过 `Client` 对 `https://example.com`、`https://www.cloudflare.com/cdn-cgi/trace` 发起 HTTPS 请求，均返回 200，协议为 `h2`；通过 `AsyncClient` 并发发起 3 个 example.com HTTPS 请求，也均返回 200、`h2`。未验证其他操作系统或 CPU 架构。

### HTTP/3 实测

2026-12-08 使用 `enable_quic=True`，在同一 Engine 内连续请求 Cloudflare 和 Google，实际协议均为 `h2`。Google 返回 `Alt-Svc: h3=":443"`，但连续请求仍未切换为 HTTP/3。

额外采集的 Cronet NetLog 确认，4 次 Google 请求均使用系统 HTTP 代理 `127.0.0.1:7897`，QUIC 事件数为 0。本次仅验证了当前代理路径使用 HTTP/2，尚未验证此动态库的 HTTP/3 成功请求；仍需具备 UDP 通路的直连或支持 QUIC 转发的网络环境进行测试。

原始结果见 `verification/http3-results.json`，网络日志见 `verification/http3-netlog.json`。测试过程没有修改系统代理设置。

关闭系统代理后再次测试：系统 HTTP/HTTPS/SOCKS 代理开关均为 0，Cronet 日志确认使用 `DIRECT` 路径。对 Google、Cloudflare 和 cloudflare-quic.com 各请求 4 次，12 次响应均为 `h2`。Google QUIC 会话实际发出了 Initial 和重传数据包，但 QUIC 接收事件为 0，约 4 秒后以错误 25（无网络活动超时）关闭。说明本次已尝试 QUIC 握手，但当前通路未收到服务端 QUIC 回包，HTTP/3 仍未验证成功；仅凭客户端日志不能定位丢包发生在 TUN、节点、上游网络或服务端的哪一环。

此次结果与日志分别见 `verification/http3-direct-results.json`、`verification/http3-direct-netlog.json`，摘要见 `verification/http3-direct-summary.json`。

## 扩展适配与重编译（2026-12-08）

`extensions-145.patch` 基于 cyCronet 的 `cronet-patches/0001–0005` 适配到本机 Chromium 145.0.7632.218。补丁只包含本轮扩展变化，可与上面的命令行初始化补丁叠加使用。第三方署名和许可证见 `THIRD_PARTY_NOTICES.txt`。

在上述版本的源码根目录中，先应用初始化补丁，再执行：

```sh
git apply --check /path/to/hitcronet/native/macos/extensions-145.patch
git apply /path/to/hitcronet/native/macos/extensions-145.patch
gn gen out/Cronet-mac-arm64
ninja -C out/Cronet-mac-arm64 cronet -j 6
```

本机使用的真实构建工具路径为 `/Users/apple/chromium-work/chromium-145/build-tools/gn` 和 `/Users/apple/chromium-work/chromium-145/build-tools/ninja`。当前手动准备的源码树没有 `.gclient_entries`；不要将带 `depot_tools-145` 后缀的包装器目录用作 Ninja 的唯一 PATH 来源，其回退搜索可能递归调用自身。

最终产物仍在本页前述路径：`out/Cronet-mac-arm64/libcronet.145.0.7632.218.dylib`。适配保持默认的证书验证、请求泄漏检查及常规 HTTP 头部行为，没有采用上游补丁中默认忽略 WebSocket 证书错误、预先向目标请求注入代理认证头或忽略请求泄漏的做法。

本轮扩展包含：

- Engine 级 `proxy_rules` 和 `skip_cert_verify` 参数；显式单代理 URL 或 `DIRECT`，URL 解析支持编码凭据与 IPv6。
- HTTP 代理挑战认证、HTTPS CONNECT 认证及 SOCKS5 RFC 1929 认证。
- TLS 1.2 密码套件顺序、曲线、ALPS 及扩展随机排列开关。TLS 1.3 密码套件保留默认值，未引入自定义 BoringSSL ABI。
- WebSocket C API、额外头部、子协议、证书验证、代理认证和网络线程释放。

使用重编译后的真实动态库运行整个测试集：**64 passed**。包括 C ABI 测试、本地 HTTP/HTTPS、2 MiB 上传与 multipart、307 回卷和 Cookie 更新、跨域认证移除、按需流式下载、asyncio、HTTP 代理认证、CONNECT、SOCKS5 认证、WS/WSS、WebSocket 异步取消，以及 ClientHello 字节检查。普通测试不设置真实库时，网络集成测试跳过。

TLS ClientHello 检查确认所配置的 TLS 1.2 密码套件顺序、X25519/P-256 及旧 ALPS 扩展实际发送。默认 HTTP/WSS 拒绝本地自签名证书，`verify=False` 才允许连接。尚未单独测试 HTTPS 代理传输、自定义 CA/客户端证书（接口未实现）、其他平台和 QUIC 自定义 TLS 行为。此前 HTTP/3 尚未成功的结论不变。

## 指纹配置冒烟确认（2026-12-08）

指纹补丁重编译已完成，`/tmp/hitcronet-fingerprint-build.log` 最后一项为 `[230/230] SOLINK`，产物修改时间为当日 15:48:26（本机时间）。使用该动态库完整回归：**88 passed，0 skipped，11.39 秒**，包括新增的 6 项样本抓包及 HTTPS 测试。

使用 `tests/fixtures/chrome158-fingerprint.json`，分别通过 JA3、JA4_r、JA4_ro 配置创建新 Engine，每种配置测试 3 次，并检查所有实际发出的 ClientHello（包括连接自动重试）：

- JA3（补充样本签名算法）和 JA4_ro（补充样本曲线组）：JA3 原始文本、JA3N、JA4_r、JA4_ro 均与样本一致。
- 实测 JA3：`2450986a1992a14d292f2faac8f4c173`；JA3N：`bd4930bd9b000ee684830e44bab76fdf`。
- 三种入口的实测 JA4 均为 `t13d1517h2_8daaf6152771_cb7bf5808d99`。JA4_r 已排序，不包含原始套件和扩展顺序，因此该入口仅断言 JA4 和排序后的原始文本，以及曲线组。
- 三种配置均完成本地 TLS 1.3 HTTPS 请求并返回 200；测试服务端最低版本限制为 TLS 1.3。本地证书为临时自签名证书，该项显式使用 `verify=False`。

上述结果确认此样本在 TCP ClientHello 指纹字段上的匹配。未验证样本中的 Akamai HTTP/2 指纹、QUIC 或完整 Chrome 158 行为。旧名称配置入口仍保持默认 TLS 1.3 套件；原始指纹入口另行支持 TLS 1.3 套件及扩展顺序控制。

结果摘要及动态库 SHA-256 见 `verification/fingerprint-summary.json`，完整测试输出见 `verification/fingerprint-regression.txt`，JUnit 记录见 `verification/fingerprint-regression.xml`。复现命令：

```sh
HITCRONET_TEST_LIBRARY=/Users/apple/chromium-work/chromium-145/src/out/Cronet-mac-arm64/libcronet.145.0.7632.218.dylib PYTHONPATH=src python3 -m pytest -q
```


## HTTP/3 复测（2026-12-09）

使用项目内 macOS arm64 动态库，`Client(proxy="DIRECT", enable_quic=True, timeout=8)`，同一 Engine 对 Google、cloudflare-quic.com 和 curl.se 分别请求 3 次，没有配置 TLS/HTTP2 指纹。7 次响应使用 `h2`，2 次请求失败（超时和连接关闭）。Google 与 curl.se 返回 `Alt-Svc: h3`。NetLog 记录 10 个 QUIC 发包、0 个 QUIC 收包，两次会话因约 4 秒无网络活动超时关闭。`DIRECT` 只绕过 Cronet 的显式代理，不排除系统 TUN 或上游网络影响。

随后用 aioquic 临时启动本机 IPv4 HTTP/3 服务（UDP 18443），并用同端口 HTTPS 的 Alt-Svc 提供发现入口。QUIC 已到达证书验证阶段，但自签名证书被 `ERR_QUIC_CERT_ROOT_NOT_KNOWN` 拒绝；`verify=False` 没有放行这一 QUIC 校验。后续 200 响应来自 TCP 回退，不能算 HTTP/3 成功。测试未修改系统证书信任或代理设置，临时服务已关闭。

目前 HTTP/3 仍未验证成功。公网需要排查 UDP 回包路径；本地成功验证还需要可信证书或另行实现并验证 QUIC 的证书配置。本机 curl 未编译 HTTP/3 支持，不能作为独立 HTTP/3 对照客户端。

记录见 [公网结果](verification/http3-20261209-results.json)、[公网摘要](verification/http3-20261209-summary.json)、[公网 NetLog](verification/http3-20261209-netlog.json) 与 [本地摘要](verification/http3-local-20261209-summary.json)。
