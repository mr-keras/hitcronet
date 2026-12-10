# hitcronet 发布到 PyPI

hitcronet 使用 `ctypes` 加载 Cronet 动态库。Python 代码可以发布为纯 Python 包，但真正可用的 PyPI wheel 必须同时带有经过验证、与 wheel 平台匹配的 Cronet 动态库。发布命令会在构建 wheel 前检查库的架构、扩展符号和指纹补丁版本。

## 用户安装

```sh
python -m pip install --upgrade pip
python -m pip install --only-binary=:all: hitcronet
```

用户不需要设置 `HITCRONET_LIBRARY`，也不需要传 `library_path`。安装器会把当前平台 wheel 中的库放到 `hitcronet/_lib/<平台>-<架构>/`，运行时自动选择它。

## 发布前准备

每个平台都要在对应的机器或 CI runner 上完成以下步骤：

1. 准备固定版本的 Chromium 源码和本项目补丁，按照 [`native/README.md`](https://github.com/mr-keras/hitcronet/blob/main/native/README.md) 构建。
2. 使用 `native/build.py build --test` 完成真实库测试。测试必须没有 failure、error 和 skipped。
3. 将产物复制到 `src/hitcronet/_lib/<平台>-<架构>/` 并提交到 Git。目录中只能保留一个名称包含 `cronet` 的动态库；打包配置会收录库文件，每个发布 runner 都需要准备并提交对应产物。
4. 确认 Python 解释器和目标库架构一致。Apple Silicon 运行 arm64 Python，Intel macOS 运行 x64 Python；Linux 和 Windows 同理。
5. 在目标机器上构建 wheel 和安装测试。

当前仓库放入了 `macos-arm64` 和 `linux-x64` 的本地库；macOS arm64 已完成真实库回归。Linux x64 于 2026-12-10 在 Ubuntu 24.04.5 x64 容器（macOS arm64 宿主，Rosetta 模拟）完成真实库全量回归：199 passed、0 failures、0 errors、0 skipped，49.17 秒，公网 BrowserLeaks 脚本单独成功；记录见 [`native/linux/verification/README.md`](../native/linux/verification/README.md)。这不代替原生 x64 硬件和 manylinux 基线验证。Windows x64 已完成构建和回归，见 [Windows 验证记录](../native/windows/verification/README.md)。`windows-arm64`、`macos-x64` 和 `linux-arm64` 必须先完成对应平台的真实构建和测试，不能把其他架构的库重命名后发布。

## 构建并检查 wheel

在目标平台执行：

```sh
python -m pip install --upgrade build twine
python -m build --wheel --sdist --outdir dist/release-0.1.0
python -m twine check dist/release-0.1.0/*
```

下文以 `dist/release-0.1.0/` 为本次产物目录。新版本使用新的目录，避免把旧版本或其他平台未经验证的文件一起上传。Windows PowerShell 可运行相同构建命令；文件检查与上传时用 `Get-ChildItem` 选择对应目录的文件，或向工具逐个传入文件路径。

`setup.py` 会做以下检查：

- 当前系统和 CPU 架构有且只有一个匹配的动态库；
- 动态库可以被当前 Python 进程加载；
- 基础 Cronet、代理、证书开关、实验参数、WebSocket 和 `HitcronetFingerprintVersion` 符号齐全；
- 指纹补丁版本至少为 2；
- wheel 标记为平台 wheel，而不是 `py3-none-any`；
- wheel 只收录当前目标平台的 `_lib` 子目录；source distribution 保留已构建的库，方便同一源码包在已支持的平台重新生成 wheel。

检查 wheel 内容和标签：

```sh
python - <<'PY'
from pathlib import Path
from zipfile import ZipFile

for wheel in Path("dist/release-0.1.0").glob("*.whl"):
    print(wheel.name)
    with ZipFile(wheel) as archive:
        names = archive.namelist()
        print("  libraries:")
        for name in names:
            if "/_lib/" in name and name.rsplit("/", 1)[-1]:
                print("   ", name)
PY
```

一个目标 wheel 只能列出一个平台目录。例如 macOS arm64 wheel 只应包含 `hitcronet/_lib/macos-arm64/...dylib`，不应把 Linux 或其他 macOS 架构库放进去。source distribution 可能同时包含多个平台目录，但它不是跨平台 wheel。

在干净虚拟环境中测试安装：

```sh
python -m venv /tmp/hitcronet-wheel-test
. /tmp/hitcronet-wheel-test/bin/activate
python -m pip install --force-reinstall dist/release-0.1.0/*.whl
python - <<'PY'
import hitcronet
from hitcronet._native import _bundled_library

print(_bundled_library())
with hitcronet.Client(timeout=10) as client:
    print(client.get("https://example.com").status_code)
PY
```

如果 `_bundled_library()` 返回 `None`，或请求报 `No Cronet library installed`，说明 wheel 没有正确收录动态库。不要用 `HITCRONET_LIBRARY` 掩盖这个问题；发布包应当不依赖外部路径。

## 上传

先上传到 TestPyPI：

```sh
python -m twine upload --repository testpypi dist/release-0.1.0/*
python -m pip install --index-url https://test.pypi.org/simple/ \
  --extra-index-url https://pypi.org/simple/ \
  --only-binary=:all: hitcronet
```

确认安装、动态库自动发现和最小 HTTPS 请求都成功后，再上传正式 PyPI：

```sh
python -m twine upload dist/release-0.1.0/*
```

同一版本可以追加其他平台的 wheel，但已上传的同名文件不能覆盖；各平台收集到一起时只保留一份 source distribution。发现已发布的 wheel 错误时，增加版本号并重新构建，不要尝试替换旧文件。认证使用 PyPI API token 或配置 Trusted Publishing；token 由本机凭据配置或 CI secret 提供，不写入仓库。

## 版本与平台策略

- Python API 或内置 profile 变化时增加项目版本号。
- Cronet 补丁、动态库或其兼容性变化时也增加项目版本号，并在 README 和发布说明写明 Chromium 版本。
- 每个平台单独构建平台 wheel；不要发布包含多个平台二进制的通用 wheel。
- 每个动态库都要保留 `native/THIRD_PARTY_NOTICES.txt` 对应的许可证声明。
- Linux 的初始 wheel 为 `linux_x86_64` / `linux_aarch64`，用于本地验证。发布 PyPI 前需要在所选 manylinux 构建环境生成库，使用 `auditwheel show` 检查并用 `auditwheel repair --plat <经验证的manylinux标签>` 生成发行 wheel，再在目标基线系统安装复测；不能只改文件名或强行贴 manylinux 标签。上传修复后的 wheel，不上传初始 `linux_*` wheel。能在一台 Linux 机器加载不等于适合所有 Linux 用户。
- macOS 动态库的最低系统版本由构建时 SDK 和部署目标决定；当前 arm64 产物要求 macOS 12+。

PyPI 文件列表是用户实际可安装平台的最终依据。源码树中的 `native/*/args.gn` 只描述构建配置，不代表已经发布或验证了对应 wheel。

## 开发与真实库回归

在项目根目录安装测试依赖后执行。基础测试需要 POSIX C 编译器，真实 TLS 测试需要 `openssl`，HTTP/3 测试需要开发依赖中的 `aioquic`。

```sh
python -m pip install -e '.[dev]'
python -m pytest -q --ignore=tests/test_11.py
HITCRONET_TEST_LIBRARY=src/hitcronet/_lib/macos-arm64/libcronet.145.0.7632.218.dylib \
  python -m pytest -q --ignore=tests/test_11.py
```

第三行示例为 macOS arm64，其他平台改为实际目标库路径；PowerShell 先设置 `$env:HITCRONET_TEST_LIBRARY`，再单独运行 pytest。第一轮没有配置真实库时相关测试会跳过，不能据此声称原生集成通过。`tests/test_11.py` 在模块导入时访问公网 BrowserLeaks，发布验证可将它作为单独的外网冒烟测试运行：`python -m pytest -q -s tests/test_11.py`。它不包含独立的 `test_*` 用例，成功时可能显示没有收集到测试，需核对实际响应。

## GitHub Release v0.1.0

发布前运行所有平台完整 pytest（真实库通过 `HITCRONET_TEST_LIBRARY` 指定），再在对应主机构建 wheel 并安装验证。结果、工具链和测试排除项见 [统一验证记录](release-validation.md)。

创建 `v0.1.0` annotated tag 并指向发布源码提交，GitHub Release 附 Windows x64/macOS arm64 wheel、源码包、Linux 原生库及 `SHA256SUMS.txt`。Linux 文件保持原始平台标记，不宣称 manylinux 支持；GitHub 发布不自动上传到 PyPI。
