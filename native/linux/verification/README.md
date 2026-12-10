# Linux x64 全量回归（2026-12-10）

> 最新源码库：0.1.2 开发版（2026-12-11）已修复 IP profile 的 SNI 兼容问题并重建三平台库。当前库哈希及回归结果见 [修复验证](../../../docs/sni-http3-fix-20261211.md)；下文保留早期构建的历史记录。

结果：**199 passed、0 failures、0 errors、0 skipped，49.17 秒**。

使用当前本地工作树和真实 Linux x64 Cronet 动态库运行整个 pytest 测试目录，覆盖 C ABI、同步/异步客户端、Requests 兼容层、上传、流式读取、超时、取消、代理认证、WS/WSS、TLS/JA3/JA4、HTTP/2、HTTP/3 及原生构建工具。

`tests/test_11.py` 在导入时访问公网，没有独立测试用例，因此单独执行 `python tests/test_11.py`。它成功退出并返回含 JA3、JA4 和 HTTP/2 指纹字段的 BrowserLeaks JSON，不计入上述 199 项。

## 环境与适用范围

- Ubuntu 24.04.5 LTS x86_64，Python 3.12.3，glibc 2.39。
- macOS arm64 宿主，Docker Desktop Linux VM，通过 Rosetta 执行 `linux/amd64` 容器。测试结果不代表原生 x64 硬件性能。
- 动态库：`src/hitcronet/_lib/linux-x64/libcronet.145.0.7632.218.so`。
- 动态库 SHA-256：`df5d9e275f234c083db50fdb17ec2addfb7e34cd3a6f8d3865445cefed601969`。
- 在干净 Ubuntu 镜像中，需要安装 GLib/GObject/GIO、NSS/NSPR 运行依赖；本次使用 `libglib2.0-0t64` 和 `libnss3` 补齐其依赖链，`ldd` 无缺失项。
- 本次没有重新编译 Chromium，也没有验证 Linux arm64、原生 x64 硬件、manylinux 基线或发行 wheel 的跨系统兼容性。

## 记录

- [JUnit 全量报告](full-regression-20261210.xml)
- [pytest 输出](full-regression-20261210.log)
- [环境、动态依赖、库哈希和 Python 依赖版本](environment-20261210.txt)
- [BrowserLeaks 公网输出](browserleaks-20261210.log)
- [机器可读摘要](summary-20261210.json)

## 复现

从仓库根目录启动 Linux x64 容器，将仓库挂载为 `/workspace`，将可写报告目录挂载为 `/reports`。Apple Silicon 需指定 `--platform linux/amd64`。在 Ubuntu 24.04 容器内执行：

```sh
apt-get update
apt-get install -y python3 python3-venv build-essential git openssl \
  ca-certificates libglib2.0-0t64 libnss3
python3 -m venv /opt/hitcronet-venv
. /opt/hitcronet-venv/bin/activate
pip install pytest 'requests[socks]>=2.32.3,<3' 'hpack>=4,<5' \
  'aioquic>=1.2,<2' build twine
cd /workspace
export PYTHONPATH=/workspace/src
export HITCRONET_TEST_LIBRARY=/workspace/src/hitcronet/_lib/linux-x64/libcronet.145.0.7632.218.so
python -m pytest -q -ra -p no:cacheprovider --ignore=tests/test_11.py \
  --junitxml=/reports/full-regression.xml
timeout 90 python tests/test_11.py
```

本次使用的具体依赖版本见环境记录；依赖范围内的新版本和后续工作树修改可能改变测试数量与结果。
