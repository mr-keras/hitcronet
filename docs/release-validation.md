# v0.1.0 发布验证 / Release validation

Chromium 145.0.7632.218，2026-12-10。所有测试使用本仓库 Python 源码及真实平台动态库；公网脚本单独执行，不计入 pytest 数量。

| 平台 / Platform | 完整 pytest / Full suite | 环境 / Environment |
| --- | --- | --- |
| macOS arm64 | 199 passed，0 failures/errors/skips，41.00 秒 | Apple Silicon，本机 Python 3.13 |
| Linux x64 | 199 passed，0 failures/errors/skips，48.24 秒 | Ubuntu 22.04.5，Docker Desktop / Rosetta x64 模拟 |
| Windows x64 | 197 passed，2 POSIX-only skipped，0 failures/errors，83.10 秒；原生门禁 82 passed，0 skipped | Windows x64，Python 3.13.13，VS 2022 Build Tools，SDK 10.0.26100 Debugging Tools |

## Windows 构建 / Windows build

Chromium 默认 Rust 1.93-dev 在 root_store_tool 链接时缺少 f16 辅助符号；系统 stable 不支持 Chromium 必需的 `-Z` 参数。本版使用官方 nightly `rustc 1.102.0-nightly (4d56d8a17 2026-12-09)`，通过 `--rust-sysroot` 显式选择，禁用 Rust ThinLTO 并记录编译器版本。未修改系统默认 stable 工具链。

Windows net 测试模板选择、unchecked calloc 分发表、关闭 PartitionAlloc 时的 OOM 常量，以及 aligned allocator API 条件修正，均已纳入完整补丁及 SHA-256 manifest（53 个文件），统一 build --test 入口已验证。C ABI stub 使用 MinGW-w64 GCC，之前排除的 HTTP/2 ABI 用例现已运行。

The Windows build uses an explicit official nightly Rust sysroot. The four
Chromium compatibility fixes are included in the tracked patch and checksum
manifest. The unified build command validates all 82 native checks with zero
skips; full-suite results include the platform-specific snapshot exclusions.

## 发行包 / Artifacts

Windows x64、macOS arm64 wheel 在各自平台构建，带一个对应平台 Cronet 动态库。安装验证必须清除外部库路径，确认自动发现、ABI 版本和引擎创建/关闭。GitHub Release 附源码包、Linux x64 原生库和 SHA-256 校验文件。

Linux 未验证 manylinux 基线，本版不发布 manylinux wheel。Windows ARM64、macOS x64、Linux ARM64 未验证。GitHub 发布与 PyPI 上传是独立动作，本次只发布 GitHub Release。

Linux testing uses emulation, not native x64 hardware. Manylinux compatibility
and the remaining architectures are unverified. This publication is a GitHub
Release; it does not upload files to PyPI.

## 报告 / Reports

- [macOS JUnit](../native/macos/verification/release-full-20261210.xml)
- [Linux JUnit](../native/linux/verification/release-full-20261210.xml)
- [Windows native JUnit](../native/windows/verification/native-tests.xml)
- [Windows full-suite JUnit](../native/windows/verification/full-regression.xml)
- [Windows build summary](../native/windows/verification/build-summary.json)
