# 任务包详解：Markdown → LaTeX 与 General SFT

Godfather 内置两个开箱即用的 Cordis 任务包。本文用平实语言把它们各自处理什么输入、跑哪些步骤、有哪些常见坑讲清楚。

---

## 一、`markdown_to_latex` 任务包

![Markdown 到 LaTeX 转换与隔离编译](img/03-LaTeX转换与安全沙箱.png)

### 第一次导入时怎样组织文件

在「材料」中选择「训练材料」，点「导入文件夹」。例如，下面两章可以使用相同的文件名，目录路径会把它们区分开。

```text
课程/
├─ 第一章/
│  ├─ 讲义.md
│  └─ 讲义.tex
└─ 第二章/
   ├─ 讲义.md
   └─ 讲义.tex
```

检查文档树中每份讲义旁的「已配对」标记。没有唯一匹配项时，展开对应的 Markdown，点「关联 TeX」。要修正答案，点「更换 TeX」。如果一份文件只用来展示排版风格，请单独导入到「参考样例」。

配对的 TeX 会直接作为训练答案，请在训练前检查公式和编译结果。没有配对的 Markdown 才会在一键训练时尝试自动转换。已准备好配对材料时，直接到「训练」试跑即可。

### 1. 四种生成模式（分别记录、各自算账）

| 模式 | 有无大模型 | 做什么 | 什么时候选它 |
| --- | --- | --- | --- |
| `rule_only` | 无 | 用内置 Python 规则把分块转成 TeX 并进沙箱编 PDF | 最快验证全链路，也适合作为一键轮次的无配对兜底转换 |
| `pandoc_baseline` | 无 | 调本机 `pandoc` 转主体正文，再包进受控导言区编译 | 机器装了 `pandoc` 时，用来建立确定性工具对照基线 |
| `tool_assisted` | 有 | 先让 `pandoc` 转草稿，再让教师按偏好修语义环境和样式 | 节省教师 Token、适合逐步把工具稿改出学术风格 |
| `teacher_direct` | 有 | 教师直接按结构块从 Markdown 合成 TeX（遇故障可有限回退规则） | 用来生产最贴近最终微调学生模型分布的高质量 SFT 样本 |

- 四种模式都在同一套四层校验和沙箱编译下跑，但**工具完成的活儿绝不算进模型的功劳**，调用数与回退次数都会如实写进 `generations.stats_json`。
- 同样的输入/模式/模型/模板组合默认按幂等键复用历史任务；需要重跑时前端勾「强制重跑」或调用 API 传 `force: true` 即可生成全新 `job_id`。

### 2. 流水线是怎么把一篇 Markdown 变成 PDF 的？

1. **分块解析（`mdparse.py`）**：按标题、段落、列表、表格、代码块、数学块、图片等切出带稳定 `block_id` 的结构树，并记录上下文与标题路径；批注与分块切分（`chunk_blocks`）都严禁在公式/代码/表格中间劈开。
2. **内联与表格兼容处理（`assembler.py`）**：
   - 段落和表格内联按 **行内代码（`` `...` ``）→ 数学公式 → 图片 → 粗体/斜体** 的顺序剥离并还原，避免代码里的 `$HOME` 或 `*` 被当成数学或斜体标记；
   - 表格单元格内若出现独立显示公式定界符 `$$...$$` 或 `\[...\]`，会自动降级转成 `$\displaystyle ...$`，并把公式里的裸 `&` 转义成 `\&`，避免在 `tabular` / `longtable` / `tabularx` 中报 `Missing $ inserted.`；正文和独立公式块仍按原规则输出。
3. **受控导言区与 Pandoc 兼容（`templates.py` & `pandoc_base.py`）**：
   - 内置模板 `preamble_zh_ctex`、`preamble_plain`（英文名 `preamble_en_academic` 自动映射到它）默认加载了 `calc`、`longtable`、`booktabs`、`caption` 等包，支持 Pandoc 比例列宽（`\real{0.3333}`）。
   - 针对 Pandoc 3.x 给无标题表格输出的 `\def\LTcaptype{none}` 在 TeX Live 2024+ 新版 `longtable.sty` 中会触发 `No counter 'none' defined` 的问题，`pandoc_base.py` 会通过 `kpsewhich longtable.sty` 自动判断宏包版本，在新版环境下将其改为 `\def\LTcaptype{}`，同时完整保留有标题表格的正常编号。
4. **安全沙箱与失败状态回传（`compiler.py` / `win_sandbox.py` / `pipeline.py`）**：
   - 全平台恒定 `-no-shell-escape`、前置 `openin_any = p` / `openout_any = p`、仅带白名单相对路径附件；Windows 原生再叠一层 AppContainer + `subst` 虚拟盘符。
   - **只要编译失败或工程/内容校验判定为 `fail`**，`.tex` 源码和完整编译 `.log` 依然会保留为可读产物（可在工作台或队列直接点开），同时后台任务 `jobs.status` 会准确标为 `failed`，再也不会出现“没编出 PDF 队列还亮绿灯”。

### 3. 四层质量检查

| 层级 | 检查什么 | 常见结果说明 |
| --- | --- | --- |
| **工程层 (`engineering`)** | 退出码、超时、缺引用图片、未定义交叉引用/文献、`! ` 致命报错 | 任一致命问题直接 `fail` |
| **内容层 (`content`)** | 标题/列表是否丢项、公式源码串是否保留、`\ref` 是否找得到 `\label`、中文是否大面积丢失 | 公式做过等价改写时提示 `warn` 让人抽眼确认；丢段/全英文丢失判 `fail` |
| **版面层 (`layout`)** | 统计编译日志里的 `Overfull \hbox` / `Underfull` / `Float lost` 信号 | 仅提示警告信号，真实美观与跨页遮挡仍需人在 PDF 预览看 |
| **偏好层 (`preference`)** | 对照项目 `policy.yaml` 里的 `require_package` / `require_environment` / `forbid_command` | 违背项目硬规则时告警或判不通过 |

### 4. 批注、待决策与修订边界

```mermaid
flowchart TD
    A["PDF 框选 / TeX 划词保存批注\n绑定 artifact_revision + bbox"] --> B{"是否已确认关联源块\nconfirmed ?"}
    B -->|needs_review| C["禁止静默修订\n需人工勾选确认 block_ids"]
    C --> B
    B -->|confirmed| D["POST /annotations/{id}/accept\n教师按意见只改定位块"]
    D --> E["写回新版 document_revision\n重新组装 + 沙箱编译 + 4层检查"]
    E -->|通过| F["生成样本\nlabel_origin = human_reviewed_teacher"]
    E -->|失败| G["标注失败保留 .tex/.log\n队列标为 failed 等排查"]
```

- 在工作区「批注工作台」中，左边固定对照原稿或配对 TeX，右边支持在 PDF 画框或在生成的 `.tex` 源码里直接划选片段写缺陷描述；保存后会记录在 `annotations` 表中（强绑定产物 `artifact_revision` 与坐标，防止文件重排错位）。
- 对需要多块联合修订的场景，底层 `/api/annotations/{id}/accept` 接口会强制要求 `source_block_candidates` 处于 `confirmed` 状态，只改定位到的代码块并重编验证后记为 `human_reviewed_teacher`。
- 若策略开启 `validator_config.wait_on_teacher_questions: true`，教师遇到歧义返回问题时会把任务暂停成可恢复的 `waiting_user`，用户到「待决策」回答后用 `/api/jobs/{id}/resume` 从当前轮次继续。

---

## 二、`general_sft` 任务包（通用指令微调）

当你微调的模型不是做 Markdown 转 LaTeX，而是做 **问答、分类、抽取、摘要、代码生成** 时，新建项目选 `general_sft`：

- **支持两种导入路径**：
  1. **直接导入已审核样本（推荐已有干净数据时使用）**：通过 `POST /api/projects/{id}/datasets/labeled` 上传每行一个 JSON 对象的 UTF-8 JSONL（严格要求非空 `instruction` 与 `output`，可选 `input` / `system` / `source_group_id`），逐行 Pydantic 校验并按内容指纹去重后直接标为 `accepted`。
  2. **常规材料页导入（需要加工或混合格式时）**：导入 `.jsonl` / `.json` / `.csv` / `.tsv` / `.md` / `.txt`，`parse_sft_source_items` 会自动识别常见的 `messages`、`instruction/input/output`、`prompt/response`、`question/answer` 或分隔符文本，在「训练」页点击试跑/正式训练或按 `rule_only` / `tool_assisted` / `teacher_direct` 跑生成入库。
- **专用评测指标**：除了非空率之外，还会计算参考文本字符相似度（`mean_similarity`）与参考为 `{...}` / `[...]` 时的 JSON 格式合法率。

---

## 三、Windows 原生 TeX 安全沙箱与环境排障

Godfather 面向原生 Windows（PowerShell，Python 3.10–3.13）做了专门适配与沙箱隔离，覆盖 XeLaTeX 编译、Pandoc 表格兼容、本地 CUDA 训练与 `llama.cpp` 导出。

### 1. Windows 原生 TeX 编译隔离沙箱（`win_sandbox.py`）

```mermaid
flowchart LR
    Host["Godfather 进程"] -->|新建临时 AppContainer + JobObject| Box["受限编译进程\nxelatex.EXE -no-shell-escape"]
    Box -->|只读 RX: godfatherTexToolchain| Y["虚拟盘 Y:\nTeX 工具链目录"]
    Box -->|完整读写 F| Z["虚拟盘 Z:\n当前作业 work_dir + TEMP + TEXMFVAR"]
    Box -.->|OS 拦截拒绝 + openin_any=p| Deny["用户目录 / 仓库代码 / 网络代理"]
    Host -.->|初始化报错 SandboxInitError| Fail["fail-closed 直接报错\n不回退无隔离执行"]
```

只要在 Windows 上调用 `compile_tex()`，框架就会强制启用 **OS 级隔离沙箱**：

1. **临时 AppContainer 配置档**：每次编译生成独立名字的 `CreateAppContainerProfile`，编译完成在 `finally` 里销毁，默认无权读写用户目录、其他项目或网络代理环境。
2. **最小权限 ACL**：用固定能力 SID `godfatherTexToolchain`（`DeriveCapabilitySidsFromName`）仅对 TeX 工具链根目录授只读执行 `(OI)(CI)RX`（跳过已自带 `ALL APPLICATION PACKAGES` 权限的 `C:\Windows`）；只对当次作业 `work_dir` 授完整控制 `(OI)(CI)F`，并把 `TEMP` / `TMP` / `LOCALAPPDATA` / `USERPROFILE` / `TEXMFVAR` / `TEXMFCACHE` 全重定向进 `work_dir`。
3. **虚拟盘符映射（`subst`）**：Kpathsea 初始化会向上枚举路径，AppContainer 在受限祖先目录下可能被拦；沙箱在空闲盘符 `Z:`..`M:` 上用 `subst` 分别映射 `work_dir` 与工具链目录，并重写 `args`、`PATH` 与 `TEXMFCNF`（正斜杠）。
4. **Desktop 与环境块细节**：设置 `lpDesktop = "WinSta0\\Default"` 避免后台服务启动时报 `0xC0000142`；按大小写不敏感字典序构造 Unicode 环境块，`.cmd` / `.bat` 走 `%COMSPEC% /c`。
5. **JobObject 与 Fail-Closed**：附加 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 超时强杀整棵进程树；沙箱初始化任一步抛 `SandboxInitError` 时**直接返回 `exit_code = -5`，绝不降级无隔离运行**。

> **排障提示**：如果 TeX Live 装在普通用户无权改 ACL 的受保护目录，首次配置工具链权限可能报 `SandboxInitError`。确保工具链目录对 `ALL APPLICATION PACKAGES` 或 `godfatherTexToolchain` 开放只读执行，或将 TeX Live 装在用户可写目录。

### 2. TeX Live / MiKTeX & Pandoc 常见问题

- **`TEXMFCNF` 分号分隔**：Windows 必须用分号 `;` 拼接（POSIX 才用 `:`），临时 `texmf.cnf` 目录恒插在最前面保证 `openin_any = p` 生效，且清除全部代理环境变量。
- **MiKTeX 自动装包**：第一次编译缺 `.sty` 时，在 **MiKTeX Console → Settings → General** 将 *Always install missing packages on-the-fly* 设为开启；后台无界面模式 `-interaction=nonstopmode` 无法点击安装弹窗。
- **中文模板字体（`fontset: auto`）**：Windows 下 `preamble_zh_ctex` 自动选用 `ctex` 自带的 `windows` 字体方案，无需手工装 Linux `fandol`。

### 3. Windows 本地 CUDA 微调与 `llama.cpp` 导出

1. **选择匹配的 PyTorch 构建**。Python 3.15 需要 PyTorch 2.15 或更新版本。Windows RTX 50 系列的 CUDA 安装命令见 [安装本地训练依赖](../README.md#2-安装本地训练依赖)。
2. **子进程编码与 Socket 修复**：`TrainingBackend.env_for_run()` 会强制注入 `PYTHONUTF8=1`，并透传 `SystemRoot`、`WINDIR`、`COMSPEC`、`USERPROFILE`、`TEMP`、`CUDA_VISIBLE_DEVICES`，避免 `import torch` 报 `WinError 10106` 或中文 JSONL 读取编码错误。
3. **`llama.cpp` 导出路径**：在网页 **「设置 → 模型接入」** 或 `config.yaml` 中将 `export.llama_cpp_dir` 指向包含 `convert_hf_to_gguf.py` 的仓库根目录，程序会自动在根目录与 `build\bin\Release\` 等常见 CMake 子目录查找 `llama-quantize.exe`。

*(注：若在 WSL2 桥接调用 Windows TeX Live，`compiler.py` 保留了 `wslpath` 与 PowerShell 跨界兼容；常规 Windows 部署建议直接用原生 Windows Python + `.venv`。)*
