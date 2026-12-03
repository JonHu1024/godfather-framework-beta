# Windows 环境、TeX 安全沙箱与排障指南

Godfather 面向原生 Windows（PowerShell，Python 3.10–3.13）做了专门适配与沙箱隔离，覆盖 XeLaTeX 编译、Pandoc 表格兼容、本地 CUDA 训练与 `llama.cpp` 导出。

---

## 1. Windows 原生 TeX 编译隔离沙箱（`win_sandbox.py`）

在 Windows 上不能只靠 TeX 配置里的 `openin_any = p` 撑安全边界——如果某天调用了外部命令或非标准引擎，进程必须被操作系统本身关进笼子里。因此只要在 Windows 上调用 `compile_tex()`，框架就会强制启用 **OS 级隔离沙箱**：

1. **临时 AppContainer 配置档**：每次编译生成独立名字的 `CreateAppContainerProfile`，编译完成在 `finally` 里销毁。它默认没有权限读写你电脑上的用户目录、文档目录、其他项目目录或网络代理环境。
2. **工具链只读权限与工作目录读写**：
   - 使用固定能力 SID `godfatherTexToolchain`（通过 `DeriveCapabilitySidsFromName` 生成），只对 TeX 工具链根目录授只读执行权限 `(OI)(CI)RX`（跳过已自带 `ALL APPLICATION PACKAGES` 权限的 `C:\Windows`）。
   - 只对当前作业专属目录 `work_dir` 授完整控制权限 `(OI)(CI)F`，且将 `TEMP`、`TMP`、`LOCALAPPDATA`、`APPDATA`、`USERPROFILE`、`HOME`、`TEXMFVAR`、`TEXMFCACHE`、`TEXMFCONFIG` 全部重定向到 `work_dir` 内部。
3. **虚拟盘符映射（`subst`）解决 Kpathsea 上级目录枚举**：
   - Kpathsea 初始化会沿路径向上调用 `GetLongPathNameW`，如果路径挂在受限盘符根目录（如 `C:\Users\...` 或 `D:\`），低权限 AppContainer 枚举祖先目录可能失败。
   - 沙箱在空闲盘符 `Z:`..`M:` 上用 `subst` 临时把 `work_dir` 和工具链根目录各自映射成独立盘符，并同步重写 `args`、`PATH` 与 `TEXMFCNF`（统一以正斜杠给 Kpathsea）。
4. **Desktop 与 Unicode 环境块细节**：
   - 为子进程设置 `lpDesktop = "WinSta0\\Default"`，避免从后台服务或无交互桌面启动时 `xelatex.EXE` / `user32.dll` 出现 `0xC0000142 (STATUS_DLL_INIT_FAILED)`。
   - 生成严格按变量名大小写不敏感字典序排列的 Unicode 环境块（Win32 硬性要求），并在调用 `.cmd` / `.bat` 时显式走 `%COMSPEC% /c`。
5. **JobObject 进程树管控与 Fail-Closed 原则**：
   - 附加 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`，超时立即 `TerminateJobObject` 杀整棵进程树。
   - 如果沙箱初始化任何一步失败（抛出 `SandboxInitError`），**直接返回失败（`exit_code = -5`），绝不降级回无隔离 `Popen`**。

> **排障提示**：如果你的 TeX Live 装在普通用户无权改 ACL 的受保护目录（比如由管理员装在根目录且未向 `ALL APPLICATION PACKAGES` 开放读权限），首次配置工具链可读权限可能报 `SandboxInitError`。确保 TeX 工具链目录对 `ALL APPLICATION PACKAGES` 或 `godfatherTexToolchain` 具备只读执行权限，或在用户可写目录安装 TeX Live（如 `D:\Environment\texlive\2025`）。

---

## 2. TeX Live / MiKTeX & Pandoc 常见问题

- **`TEXMFCNF` 分号分隔**：Windows 端列表必须用分号 `;` 拼接（POSIX 才用冒号 `:`），否则 Kpathsea 找不到配置文件；我们的临时 `texmf.cnf` 目录恒定插在列表最前面以保证 `openin_any = p` 生效，且清除了所有代理变量。
- **MiKTeX 自动装包**：第一次编译缺 `.sty` 时，打开 **MiKTeX Console → Settings → General**，把 *Always install missing packages on-the-fly* 设为开启；后台无界面模式 `-interaction=nonstopmode` 无法点击安装弹窗。
- **中文模板字体（`fontset: auto`）**：Windows 下 `preamble_zh_ctex` 自动选用 `ctex` 自带的 `windows` 字体方案（宋体/黑体等），无需手工装 Linux `fandol`。
- **Pandoc 与无标题表格**：如在本机跑 `pandoc_baseline` / `tool_assisted`，需本机装有 `pandoc.exe`（或配在 `config.yaml` 的 `pandoc.binary`）。框架已通过 `kpsewhich` 自动识别现代 `longtable.sty`（TeX Live 2024+）并改写 `\def\LTcaptype{none}` 为 `\def\LTcaptype{}`，同时模板默认加载了 `calc` 支持比例列宽表格。

---

## 3. Windows 本地 CUDA 微调与导出环境

1. **安装顺序不能反**：先装适配显卡驱动的 PyTorch CUDA 版（例如 RTX 50 系列用 CUDA 12.8 源），再装 `.[train,qlora]`：
   ```powershell
   uv pip install --index https://download.pytorch.org/whl/cu128 "torch==2.7.1"
   uv pip install -e ".[train,qlora]"
   .\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"
   ```
2. **子进程编码与 Socket 修复**：`TrainingBackend.env_for_run()` 会强制注入 `PYTHONUTF8=1`，并透传 `SystemRoot`、`WINDIR`、`COMSPEC`、`USERPROFILE`、`TEMP`、`CUDA_VISIBLE_DEVICES`，避免 `import torch` 报错 `WinError 10106` 或中文 JSONL 按 GBK 读取炸掉。
3. **`llama.cpp` 导出路径**：较新版 `llama.cpp` 在 Windows CMake 构建下会把 `llama-quantize.exe` 放在 `build\bin\Release\`。在网页 **「设置 → 模型接入」** 或 `config.yaml` 中将 `export.llama_cpp_dir` 指向包含 `convert_hf_to_gguf.py` 的仓库根目录即可，导出程序会自动在仓库根目录与常见 `build\bin` 子目录搜寻 `llama-quantize.exe`。

*(注：若在 WSL2 中桥接调用 Windows TeX Live，`compiler.py` 保留了 `wslpath` 与 PowerShell 跨界传参兼容逻辑；不过在常规 Windows 使用场景下，建议直接用原生 Windows Python + `.venv` 运行服务端和训练，显卡与文件沙箱链路都最直接。)*
