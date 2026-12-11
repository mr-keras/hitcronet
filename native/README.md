# 跨平台原生构建

统一入口为 `python native/build.py`。固定 Chromium **145.0.7632.218** 和其 DEPS 指定的 BoringSSL、QUICHE revision，完整补丁包含初始化、代理、WebSocket、TLS 及 JA3/JA4 指纹控制。版本、补丁 SHA-256、58 个文件修改前后的 SHA-256 都记录在 `patches/manifest.json`。开发版 QUIC TLS profile 需要原生指纹补丁 v3，验证状态见 [QUIC profile 回归记录](../docs/quic-profile-validation-20261211.md)。

| 目标 | 构建主机 | 状态 |
| --- | --- | --- |
| `macos-arm64` | macOS arm64 | 本机已有产物；统一入口验证结果见 verification |
| `macos-x64` | macOS；运行测试需 x64 Python | 配置已提供，尚未编译验证 |
| `windows-x64` | Windows x64 | 已编译；[全量验证和 Rust 工具链](windows/verification/README.md) |
| `windows-arm64` | Windows（运行测试需 ARM64 Python） | 配置已提供，尚未编译验证 |
| `linux-x64` | Linux x64 | 已有动态库；2026-12-10 Ubuntu x64 容器真实库全量回归 199 passed、0 skipped（Rosetta 模拟）；[验证记录](linux/verification/README.md) |
| `linux-arm64` | Linux（运行测试需 ARM64 Python） | 配置已提供，尚未编译验证 |

本脚本不下载 Chromium、不安装系统依赖、不修改代理设置，也不进行跨操作系统编译。Windows/Linux 是否可发布，须以对应机器的实际构建和测试为准。

## 1. 准备工具链和源码

使用该 Chromium 版本自带的构建文档，避免拿新版本的工具要求代替固定版本要求：

- Windows：`src/docs/windows_build_instructions.md`。此版本要求 Visual Studio 2022 C++ 桌面开发组件、MFC/ATL，以及文档指定的 Windows SDK/Debugging Tools。先在 cmd 中设置 `set DEPOT_TOOLS_WIN_TOOLCHAIN=0` 使用本地工具链。路径建议简短、无空格；Git checkout 使用 `core.autocrlf=false`，保持 LF。
- Linux：`src/docs/linux/build_instructions.md`。安装文档要求的系统依赖，执行其 `build/install-build-deps.sh` 步骤并同步 sysroot/toolchain。
- macOS：`src/docs/mac_build_instructions.md`。准备 Apple 工具链和可用 SDK；脚本默认通过 `xcrun --show-sdk-path` 发现 SDK，也可传 `--mac-sdk`。

首次获取源码，在安装并设置好 depot_tools 的**新工作目录**中执行：

```sh
fetch --nohooks chromium
cd src
git fetch origin tag 145.0.7632.218 --depth=1
git switch --detach 145.0.7632.218
gclient sync --nohooks --no-history
# 安装该平台文档要求的依赖后：
gclient runhooks
```

Windows 在 fetch 前对当前用户设置 `git config --global core.autocrlf false`，或通过等效 Git 配置确保整个新 checkout 使用 LF。不要对已有业务 checkout 执行上述初始化步骤。源码和依赖准备好后，以下命令都在 **hitcronet 项目根目录**执行；`--source` 指向 Chromium 的 `src`。

Python 需要 3.9+，测试依赖为在本项目根目录运行 `python -m pip install -e '.[dev]'`（包含本地 HTTP/3 服务所需的 aioquic）。TLS 测试还需要 PATH 中有 `openssl`，Windows 也一样；脚本会把任何跳过视为验证未完成。

## 2. 检查和应用完整补丁

```sh
python native/build.py check --source /path/to/chromium/src
python native/build.py prepare --source /path/to/chromium/src --dry-run
python native/build.py prepare --source /path/to/chromium/src
```

`check` 校验 Chromium/BoringSSL Git revision、版本及所有涉及文件的内容。只接受完整未修改的基线或完整应用本补丁的状态。`prepare` 会先在临时目录应用补丁并验证全部结果，再写入源码；重复执行不会重复打补丁。存在其他修改、旧补丁或部分应用时停止，不使用 reset/clean 覆盖本地工作。

`patches/0001-hitcronet-145.patch` 是**完整补丁**，替代历史 `macos/initialize-command-line.patch` 和 `macos/extensions-145.patch`，不要叠加应用。旧补丁仅保留为历史记录。补丁涉及嵌套 BoringSSL checkout，推荐始终使用此脚本统一处理，不要在 Chromium 根目录盲目执行普通 `git apply`。第三方署名和授权见 `THIRD_PARTY_NOTICES.txt`。

## 3. 构建并运行真实库测试

Windows（cmd/PowerShell；按本机路径调整）：

```text
python native/build.py build --source C:/chromium/src --target windows-x64 --test
# 本次 Windows 发布构建使用官方 nightly（默认 stable 不支持 Chromium 的 -Z 参数）：
python native/build.py build --source C:/chromium/src --target windows-x64 --rust-sysroot C:/Users/Administrator/.rustup/toolchains/nightly-x86_64-pc-windows-msvc --test
```

Linux：

```sh
python3 native/build.py build --source /opt/chromium/src --target linux-x64 --test
```

macOS Apple Silicon：

```sh
python3 native/build.py build --source /path/to/chromium/src --target macos-arm64 --test
```

Intel macOS 使用 `--target macos-x64`。如果 GN/Ninja 不在 PATH，显式传实际工具路径：

```sh
python3 native/build.py build --source /path/to/chromium/src --target macos-arm64 \
  --gn /path/to/gn --ninja /path/to/ninja -j 6 --test
```

脚本自动合并 `common.gn` 与对应平台配置，运行 `gn gen --root-target=//components/cronet:cronet`、`ninja ... components/cronet:cronet`。指定根目标只生成 Cronet 及其依赖，避开 Chromium 145 顶层性能测试组在 Cronet-only Linux/Windows 配置下读取未初始化 `data_deps` 的错误。已有的不同 `args.gn` 会导致停止；使用新的 `--output` 目录，或自行核对并调整参数。`--dry-run` 只读源码并输出计划。

本机原有构建目录可以复用：

```sh
python3 native/build.py build \
  --source /Users/apple/chromium-work/chromium-145/src \
  --target macos-arm64 \
  --output /Users/apple/chromium-work/chromium-145/src/out/Cronet-mac-arm64 \
  --mac-sdk /Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk \
  --gn /Users/apple/chromium-work/chromium-145/build-tools/gn \
  --ninja /Users/apple/chromium-work/chromium-145/build-tools/ninja --test
```

## 4. 产物与验证结果

默认输出目录：`SRC/out/HitCronet-TARGET/`。

| 平台 | 动态库 |
| --- | --- |
| Windows | `cronet.145.0.7632.218.dll` |
| Linux | `libcronet.145.0.7632.218.so` |
| macOS | `libcronet.145.0.7632.218.dylib` |

加上 `--test` 才运行 C ABI 符号校验、HTTP/HTTPS、同步/异步、上传、代理认证、WebSocket、TLS 1.3、实际 ClientHello 及内置 Chrome profile 的真实库测试。不依赖 POSIX C stub，因此 Windows 也可执行同一套真实库测试。成功要求 **0 failures、0 errors、0 skipped**。

输出目录中 `hitcronet-build.json` 记录库与补丁 SHA-256、目标平台及测试计数；`hitcronet-tests.xml` 记录真实库测试。未传 `--test` 时 JSON 的 `tests` 为 null，不能将编译成功当成验证成功。单独复测已有产物：

```sh
python native/build.py test --source /path/to/chromium/src --target linux-x64
```

构建验证使用 `HITCRONET_LIBRARY` 或 `Client(library_path=...)` 指向构建目录中的产物。发布时不要把构建目录直接当作用户安装方式：将通过验证的库复制到 `src/hitcronet/_lib/<平台>-<架构>/`，再按 [PyPI 发布指南](https://github.com/mr-keras/hitcronet/blob/main/docs/publishing.md) 构建平台 wheel。用户安装 wheel 后由包自动发现库，不需要配置环境变量或手动传路径。

Linux 构建成功不自动等于满足 manylinux；发布前需单独检查 glibc 基线和动态依赖。Windows 也需检查运行库依赖并在干净系统中加载验证。

这些步骤可放在具有完整 Chromium checkout/toolchain 的 CI runner 上；首次建议手动构建，通过后再接入按平台发布流程。

## GitHub Actions 手动构建

工作流 `.github/workflows/native-build.yml` 只通过 `workflow_dispatch` 手动触发，可选择 `both`、`windows-x64` 或 `linux-x64`，以及 Ninja 并行任务数。每个平台独立构建并运行真实库测试，上传动态库、构建摘要、测试报告和第三方声明；失败时保留日志，不上传未经验证的库。

当前工作流使用**自托管 runner**，需要先按照上文准备固定版本的 Chromium checkout 和平台工具链：

1. 在仓库 Settings → Actions → Runners 中注册 Windows x64 / Linux x64 runner，添加自定义标签 `hitcronet`，保留默认的 `self-hosted`、`Windows` / `Linux`、`X64` 标签。
2. 在 Settings → Secrets and variables → Actions → Variables 中设置 `HITCRONET_WINDOWS_SOURCE` 和 `HITCRONET_LINUX_SOURCE`，值为对应机器的 Chromium `src` 绝对路径。仅构建一个平台时，只需配置该平台。
3. runner 服务的 PATH 必须能找到 `python`（Python 3.9+、x64）、`git`、`gn`、`ninja` 和 `openssl`；Windows 还需 Git Bash。Windows 使用本地 Visual Studio 工具链（工作流设置 `DEPOT_TOOLS_WIN_TOOLCHAIN=0`）。runner 需可安装 Python 测试依赖。
4. 在 Actions → Build native Windows and Linux → Run workflow 中选择 `main` 和目标平台。完成后从该次运行的 Artifacts 下载产物。

构建在现有 Chromium checkout 中应用完整补丁，重复运行会复用构建目录；同一平台的任务串行执行，避免并发修改源码。只从 `main` 执行构建。未注册匹配的 runner 时任务会等待，不会自动准备云端构建机器。完整 Chromium 源码和中间产物需要足够的磁盘与内存，工作流不自动下载源码、安装系统工具链或发布 Release。

## 历史验证（2026-12-08）

- 从固定 Chromium/BoringSSL Git 对象还原干净文件，应用完整补丁后，45 个文件与本机已测试源码完全一致；重复应用检查通过。
- macOS arm64 使用统一脚本在已有构建目录执行 GN 生成和 Ninja 增量构建，Ninja 返回 `no work to do`；32 项真实库测试通过，无跳过。这次没有重新从零编译全部对象。
- 完整项目回归：121 passed，0 skipped。
- 源码安装包包含脚本、平台配置、完整补丁、manifest、授权声明和样本；解压后的构建脚本及 6 项构建安全测试通过。
- Windows x64、Linux x64、macOS x64 尚未编译和运行测试。

记录见 `macos/verification/unified-build-summary.json`、`unified-patch-summary.json` 和 `unified-build-regression.txt`。

## 本机增量编译、编译缓存与快照

优先复用同一 `--output`，GN/Ninja 会自动只构建受影响的对象。不同架构使用不同输出目录，不能将 ARM64 对象当作 x64 缓存。首次构建仍需编译；快照主要减少重新建立相同构建环境的成本。

新的输出目录可启用 ccache（需事先安装）：

```sh
python native/build.py build --source /path/to/chromium/src --target macos-arm64 \
  --output /path/to/chromium/src/out/HitCronet-arm64-cached \
  --ccache /opt/homebrew/bin/ccache --ccache-dir /path/to/compiler-cache -j 6
```

脚本仅为本次构建设置 `CCACHE_COMPILERCHECK=content` 和可选缓存目录，不修改全局 ccache 配置。`cc_wrapper` 会改变 GN 参数；已有输出目录参数不同时脚本仍会停止。Rust、链接和代码生成不由 ccache 缓存。机器内存只有 16 GiB 时，先使用 `-j 6`，根据实际内存压力调整，避免高并发导致交换内存。

构建停止后保存本机输出快照：

```sh
python native/snapshots.py save --source /path/to/chromium/src \
  --target macos-arm64 --output /path/to/chromium/src/out/HitCronet-macos-arm64
```

默认保存在 `~/.cache/hitcronet/snapshots/<key>`。macOS 使用 APFS clonefile 写时复制；不支持克隆的文件系统会报错，不会悄悄复制数 GB 文件。其他系统使用普通文件复制，不承诺存储去重。保存时检测正在运行的 Ninja/Siso 并核对文件列表、大小和修改时间；不要同时手工修改构建目录。

恢复要求原输出目录不存在，且源码路径、输出路径、架构、补丁、GN 参数、工具链和 SDK 匹配：

```sh
python native/snapshots.py restore --source /path/to/chromium/src \
  --target macos-arm64 --output /path/to/chromium/src/out/HitCronet-macos-arm64 \
  --snapshot /path/to/cache/<key>
```

不会覆盖已有输出目录或删除它。恢复后必须再次执行普通 `build` 命令，让 GN/Ninja 核对依赖，再运行测试。快照是本机编译缓存，不是经过验证的发行包，也不能直接移到另一个架构使用。当前未启用自动过期清理，请自行保留需要的快照。

2026-12-09 本机 ARM64 构建的首份 APFS 快照：7,385 个文件、751,833,355 字节逻辑大小，克隆复制与复制后核对耗时约 5.3 秒；这不代表首次编译耗时，也不是整个 save 命令的端到端计时。

## v0.1.0 发布验证（2026-12-10）

见 [统一发布验证](../docs/release-validation.md) 和 [Windows 记录](windows/verification/README.md)。Windows SDK 10.0.26100 必须包含 Debugging Tools；非默认安装位置的 VS 2022 设置 `vs2022_install`。测试的 C stub 在 Windows 使用 MinGW-w64 GCC 构建并导出符号，PATH 需要包含其 bin 目录。

Windows 所需的 net 测试模板选择、unchecked calloc 分发表、PartitionAlloc 关闭时的 OOM 常量与 aligned API 条件均已纳入完整补丁。`windows/compatibility-145.patch` 只用于说明这些兼容修正，使用完整补丁时不要重复应用它。自定义 nightly 通过 `--rust-sysroot` 显式选择，版本写入 args.gn，Rust ThinLTO 关闭；默认路径仍使用 Chromium 固定工具链。
