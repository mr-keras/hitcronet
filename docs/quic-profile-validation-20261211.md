# QUIC TLS profile 发布验证（2026-12-11）

本报告对应 0.1.3 发布版本。原生指纹补丁版本为 v3。

## 覆盖范围

TLS profile 通过 Cronet 的 QUIC session 配置进入 QUICHE TLS handshaker，控制 TLS 1.3 cipher、supported groups、initial key shares、signature algorithms 及适用于 QUIC 的扩展顺序。ALPN 使用 h3，保留 QUIC transport parameters，过滤 TCP/TLS 1.2 与 HTTP/2 ALPS 扩展。profile 模式不恢复 QUIC TLS 会话，避免恢复握手改变首次 ClientHello。

签名算法 GREASE 使用 BoringSSL 独立随机槽。回归在同一引擎中连接八个本地服务，捕获解密后的 QUIC CRYPTO 数据，检查合法 GREASE 值、跨连接变化及与 supported_versions 随机槽的独立性。测试允许偶然重复；八次全相同的概率为 16^-7，不能将随机统计测试当作密码学证明。

显式 key_shares 必须遵循 groups 的相对顺序；冲突配置在 Python 层报 ValueError。首次握手按 profile 验证；服务端 HelloRetryRequest 之后的 ClientHello 可使用服务端要求的其他组。Linux 和 Windows 的 aioquic 实测触发了该分支，因此不能用最后一份 ClientHello 判断初始 key share。

覆盖 Chrome 142、Chrome 158、Safari 18 的 IP/localhost URL、证书验证默认开启及 verify=False 隔离、同步/异步、Requests Session、流式响应、UDP 不可用时 HTTPS 回退、显式禁用 QUIC。旧原生 v2 和不适合 QUIC 的 TLS profile 有提前报错测试，并验证 enable_quic=False 可继续用于 TCP。

HTTP/2 SETTINGS 不改变 HTTP/3 SETTINGS 或 QUIC transport parameters。本次没有调整这两种 HTTP/3 指纹面，也没有声称完整浏览器仿真。

## 最终验证结果

| 平台 | 原生集成测试 | 全量回归 | 环境 |
| --- | --- | --- | --- |
| macOS arm64 | 128 passed，0 skipped | 252 passed，0 skipped | 本机 Python 3.13 |
| Windows x64 | 128 passed，0 skipped | 250 passed，2 POSIX-only skipped | Windows 构建机 |
| Linux x64 | 128 passed，0 skipped | 252 passed，0 skipped | Docker / Rosetta，非原生 x64 硬件 |

全量回归统一排除 `tests/test_11.py`：该文件是导入时就访问公网的手工探针，没有测试函数。此前 macOS 238 passed、Linux 239 passed 属于中间轮次。

发布前重新执行全量回归，包含新增的 7 项 Windows tasklist 分支测试；这些测试在三平台均运行，不增加平台跳过项。原先的 quic-profile-full JUnit 保留为开发验证记录，最终发布回归见下方 release-0.1.3-full JUnit。

macOS/Windows wheel 在各自平台构建，安装后验证自动发现原生 v3 库及本地 profile HTTP/3 请求。

完整补丁从固定 Chromium/BoringSSL/QUICHE Git 对象还原的 58 文件基线应用成功，全部结果哈希匹配，重复应用通过。原生补丁 SHA-256：`40e4c469c8204d9ba57affebb866ebdd39eb5ac09b3db7d32b1da75c7e4d2464`。

验证报告：

- [macOS 全量 JUnit](../native/macos/verification/quic-profile-full-20261211.xml)、[构建摘要](../native/macos/verification/quic-profile-build-20261211.json)
- [Windows 全量 JUnit](../native/windows/verification/quic-profile-full-20261211.xml)、[构建摘要](../native/windows/verification/quic-profile-build-20261211.json)
- [Linux 全量 JUnit](../native/linux/verification/quic-profile-full-20261211.xml)、[构建摘要](../native/linux/verification/quic-profile-build-20261211.json)
- [完整补丁验证](../native/macos/verification/quic-profile-patch-20261211.log)

最终发布回归：

- [macOS：252 passed](../native/macos/verification/release-0.1.3-full.xml)
- [Linux：252 passed](../native/linux/verification/release-0.1.3-full.xml)
- [Windows：250 passed、2 POSIX-only skipped](../native/windows/verification/release-0.1.3-full.xml)

## 复现

在各平台准备固定 Chromium checkout 和本项目开发依赖后：

```sh
python native/build.py build --source /path/to/chromium/src --target <platform-arch> --test
HITCRONET_TEST_LIBRARY=/absolute/path/to/built/library python -m pytest -q -ra --ignore=tests/test_11.py --junitxml=quic-profile-full.xml
```

Windows 使用 PowerShell 设置环境变量；原生构建需要相应工具链参数，见 [构建指南](../native/README.md)。Windows 的两项 POSIX 进程字节解码测试按平台跳过，不计作已验证的 Windows 功能。

## 发布结果

2026-12-11 已发布 [GitHub Release v0.1.3](https://github.com/mr-keras/hitcronet/releases/tag/v0.1.3) 和 [PyPI 0.1.3](https://pypi.org/project/hitcronet/0.1.3/)。发布标签指向源码提交 `77ca50b`。

GitHub 的 6 项资产和 PyPI 的 3 项文件均按远端 SHA-256 与本地产物逐一核对通过。TestPyPI 安装测试通过；正式 PyPI 重新下载 macOS wheel 后，原生库自动发现、v3 标记和本地 Chrome profile HTTP/3 冒烟通过。Windows wheel 在 Windows 构建机安装并完成相同 HTTP/3 冒烟。Linux 仅提供原生库归档，未发布 Linux PyPI wheel。

完整产物 SHA-256 见 Release 的 `SHA256SUMS.txt`，并记录于 [验证摘要](../native/quic-profile-validation-20261211.json)。
