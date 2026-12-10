# Windows x64 验证 / Verification — 2026-12-10

> 最新源码库：0.1.2 开发版（2026-12-11）已修复 IP profile 的 SNI 兼容问题并重建三平台库。当前库哈希及回归结果见 [修复验证](../../../docs/sni-http3-fix-20261211.md)；下文保留早期构建的历史记录。

Chromium **145.0.7632.218** 已在 Windows x64 实际编译，DLL SHA-256：

`3eaa3f99e79cd64b46df39195a6003a204ffae3f0c8f5513efab4ee997da796f`

统一 `native/build.py build --test`：**82 passed，0 failures/errors/skips，79.48 秒**。包括 HTTP/HTTPS、上传、同步/异步、代理认证、WebSocket、TLS/JA3/JA4、HTTP/2、HTTP/3 和 C ABI 兼容测试。

完整 pytest：**197 passed、2 POSIX-only skipped、0 failures/errors，83.10 秒**。结果见 [full-regression.xml](full-regression.xml)。两个 `test_snapshot_process_listing_non_utf8` 参数用例专门检查 POSIX `ps` 字节解码，在 Windows 不适用并按现有平台标记跳过。其他用例均运行，不再排除 HTTP/2 ABI 测试。

Full pytest runs all Windows-applicable tests. The two POSIX process-listing
cases are explicitly skipped on Windows; the native verification has zero skips.

## 构建配置

- Python 3.13.13，VS 2022 Build Tools / MSVC 14.44.35207。
- Windows SDK 10.0.26100，包含 Debugging Tools。
- 官方 Rust nightly 1.102.0（2026-12-09），自定义 sysroot；Rust ThinLTO 关闭。
- `vs2022_install` 指向实际 BuildTools 目录，`DEPOT_TOOLS_WIN_TOOLCHAIN=0`。
- 测试 stub 由 MinGW-w64 UCRT64 GCC 编译；OpenSSL 用于本地测试证书。
- 四处 Windows/Cronet 兼容修正现已写入正式完整补丁，不依赖临时文件。

```powershell
$env:DEPOT_TOOLS_WIN_TOOLCHAIN = '0'
$env:vs2022_install = 'C:/Program Files (x86)/Microsoft Visual Studio/2022/BuildTools'
python native/build.py build --source C:/src/chromium-145.0.7632.218/src --target windows-x64 --rust-sysroot C:/Users/Administrator/.rustup/toolchains/nightly-x86_64-pc-windows-msvc --gn C:/src/chromium-145.0.7632.218/src/buildtools/win/gn.exe --ninja C:/src/chromium-145.0.7632.218/src/third_party/ninja/ninja.exe --test
```

自定义 nightly 与默认 Chromium rust-dev 不同；不宣称验证了默认工具链或 Windows ARM64。wheel 安装后 ABI v2 及引擎创建/关闭已验证。完整平台范围见 [统一发布验证](../../../docs/release-validation.md)。
