# 内置重试与 HTTP/3 验证（2026-12-11）

本次为 0.1.1 版本。Requests 兼容接口及强制依赖保持不变。复用 v0.1.0 的原生库；新增功能位于 Python 原生客户端，不改动 Chromium/BoringSSL 源码或 Cronet 的内部重试机制。

| 平台 | 完整回归 | 时间 |
| --- | --- | --- |
| macOS arm64 | 224 passed，0 skipped | 48.16 秒 |
| Linux x64 | 224 passed，0 skipped | 55.17 秒 |
| Windows x64 | 222 passed，2 POSIX-only skipped | 93.08 秒 |

所有平台 0 failures、0 errors。Windows 的两项跳过为已有的 POSIX 进程列表字节解码测试；新增测试全部通过。Linux 为 Docker Desktop / Rosetta x64 模拟环境。测试命令为设置 `HITCRONET_TEST_LIBRARY` 后执行 `python -m pytest -q -ra --ignore=tests/test_11.py --junitxml=<报告路径>`。

## 覆盖

- `Client` / `AsyncClient` 可选 `RetryConfig`；默认关闭，支持请求级覆盖/关闭。
- 503 后成功、429/502/503/504 策略、退避上限、Retry-After 秒数/日期解析、无效配置。
- 状态码耗尽返回最后响应、临时网络错误耗尽抛错、证书错误不重试。
- 默认不重放 POST，显式 POST opt-in、PUT 上传原始位置回卷。
- Cookie 传播、重定向历史保留、整个事务共享重试预算。
- 总截止时间包含等待；关闭客户端中断等待；异步等待可取消、事件循环仍可运行。
- 响应交给流式调用方后，读取错误不重新请求。
- HTTP/3：同步、异步、Requests Session、异步流式；关闭 QUIC 时仅使用 HTTPS；Alt-Svc 宣告但 UDP 不可用时回退 HTTPS。
- 自签名测试显式 `verify=False`，另一默认验证引擎仍拒绝同一证书。

这些测试没有验证公网 UDP 可达性，也不意味着原始 TLS/HTTP2 指纹可以和 QUIC 同时生效。0.1.1 macOS wheel 已构建并通过 `twine check`；平台包通过安装检查后发布到 PyPI 和 GitHub Release。

## 报告

- [macOS JUnit](../native/macos/verification/retry-http3-full-20261211.xml)
- [Linux JUnit](../native/linux/verification/retry-http3-full-20261211.xml)
- [Windows JUnit](../native/windows/verification/retry-http3-full-20261211.xml)
