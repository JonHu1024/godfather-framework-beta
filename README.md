# Godfather

Godfather 是一个**本地小模型微调工作台**。在网页里导入材料，选择本地模型，先试跑 3 步，再开始训练。开启抽检后，系统会把需要人确认的结果放到「待决策」。修正材料后就可以再训一轮。

[安装与启动](#五分钟跑起来) · [第一次训练](#日常使用四步走) · [Agent 接口](#给-agent-或自动化脚本调用) · [GPU 实测与局限](docs/09-beta-verification.md)

目前内置两类开箱即用的任务包：

- **通用微调（`general_sft`）**：面向问答、分类、摘要、代码或结构化抽取等任意文本任务，支持直接导入已审核的 JSONL，也支持导入原始语料后由教师模型润色或合成。
- **Markdown → LaTeX（`markdown_to_latex`）**：专门处理科研/中文排版场景，自带确定性规则与 Pandoc 转换、沙箱化 XeLaTeX 编译出 PDF、原稿/产物对照批注与局部修补。

需要接入新的任务或模型提供方时，可以[编写 Cordis 插件](plugins/README.md)。

![Godfather 系统架构全景](docs/img/01-架构全景.png)

---

## 为什么不直接手写几个脚本微调？

1. **防“背题”虚高**：切片、冻结数据集时会自动用并查集把同一份文档、同一输入指纹或显式 `source_group_id` 的样本聚成一个簇再分 `train / dev / holdout`，同一组材料绝不会一边进训练集、一边溜进测试集。
2. **真能编出 PDF 才算过关**：`markdown_to_latex` 产物会进隔离目录真实调用 XeLaTeX 编译，检查工程错误、公式/中文保留、版面溢出和偏好规则，不拿“看起来像 TeX”凑数。
3. **教师模型不越权、花销看得见**：教师模型只负责按批注局部改写、辅助合成或事后抽检，不会拿猜测位置覆盖整篇文稿；所有 API 调用、Token 消耗与模型权重摘要都会记账，默认关闭按单价计费的外部付费调用。
4. **评测不掺水**：固定开发集对比采用同输入交错配对运行、关闭随机采样，所有指标强制附带分母与失败明细；导出前还会回读 Ollama Modelfile 模板防止格式对不上。

---

## 五分钟跑起来

### 1. 基础运行（数据整理、规则转换、批注工作台）

支持 **Python 3.10–3.15**。新安装建议使用标准版 Python 3.15 和最新版 `uv`。以下命令适用于 Windows PowerShell。

```powershell
uv venv --python 3.15
uv pip install -e .
.\.venv\Scripts\python.exe -m godfather serve
```

> Linux / macOS 可使用 `.venv/bin/python -m godfather serve`。安装进虚拟环境后也可直接运行 `godfather serve`（缺省子命令即 `serve`）。

打开浏览器访问：<http://127.0.0.1:8760>

常用启动命令：

```powershell
# 自定义端口或数据目录
.\.venv\Scripts\python.exe -m godfather serve --port 8765
$env:GODFATHER_DATA_DIR = "D:\my_gf_data"; .\.venv\Scripts\python.exe -m godfather serve

# 同局域网手机/平板协同审核（会强制开启按项目隔离的 8 位配对码）
.\.venv\Scripts\python.exe -m godfather serve --lan

# 环境自检（LaTeX / Pandoc / Ollama）
.\.venv\Scripts\python.exe -m godfather preflight
```

### 2. 安装本地训练依赖

本地微调需要 PyTorch、Transformers、PEFT 和 Accelerate。**Python 3.15 需要 PyTorch 2.15 或更新版本**。NVIDIA 4bit QLoRA 还需要 bitsandbytes。以下示例适用于 Python 3.15、Windows RTX 50 系列和支持 CUDA 13.2 的驱动。

```powershell
uv pip install --torch-backend cu132 "torch==2.15.0+cu132" -e ".[train,qlora]"
.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

只用 CPU 时，运行 `uv pip install --torch-backend cpu -e ".[train]"`，在训练页的「计算设备」选择「CPU · LoRA」。GPU 用户可按系统和驱动选择 CUDA 构建。[PyTorch 安装选项](https://pytorch.org/get-started/locally/)

补充工具按需安装：

- **XeLaTeX**（TeX Live 或 MiKTeX）：`markdown_to_latex` 编译 PDF 需要；Windows 下会自动启用 AppContainer + 虚拟盘符沙箱隔离。
- **Pandoc**（可选）：跑 `pandoc_baseline` / `tool_assisted` 模式时用到，不装也能直接用内置 `rule_only` 或 `teacher_direct`。
- **llama.cpp + Ollama**（可选）：导出 GGUF、量化与本地基线对照评测时用到。

---

## 日常使用四步走

![一键训练轮次闭环](docs/img/02-一键训练轮次流.png)

```mermaid
flowchart LR
    A["1. 新建项目\n通用微调 / LaTeX"] --> B["2. 导入材料\n自动配对 TeX 或严格 JSONL"]
    B --> C["3. 一键试跑与训练\n聚类快照 -> QLoRA -> 教师抽检"]
    C --> D["4. 待决策 & 批注\n人机核对缺陷后追加再训"]
    C --> E["高级：导出与评测\nGGUF -> Ollama -> 同场对比"]
```

1. **新建项目**：左上角点「新建项目」，选「通用微调」或「Markdown → LaTeX」。
2. **导入材料**（左侧 **「材料」**）：支持一次导入多个文件或整个文件夹。
   - 通用微调项目直接传带答案的 `.jsonl` / `.json` / `.csv` / 文本。
   - Markdown → LaTeX 项目里，同目录的 `讲义.md` 和 `讲义.tex` 会自动配对。展开文档可「关联 TeX」或「更换 TeX」。配对的 TeX 是训练答案，单独导入的「参考样例」只供对照。没有配对时，系统会尝试转换并检查结果。
   - 导入时可在工作区切换页面，完成后回到「材料」检查失败项。勾选多个文件或点「全选」后可「批量删除」。已冻结的训练快照仍保留。
3. **试跑与正式训练**。打开「训练」，点「准备训练权重」下载 Qwen2.5-1.5B Instruct（约 3.1 GB），也可自选本地基座目录。长篇 Markdown 与 TeX 可按对应标题训练，模型会学习生成章节片段。需要完整文档时取消勾选。先「试跑 3 步」检查显存、有效样本和损失，再「开始训练」。每轮从基座开始，使用项目累计的可用材料。
4. **审核与修正**。默认由外部 Agent 抽检。展开「交给 Agent 审核」，复制任务给能访问本机的 Agent。它提交后，你只需在「待决策」核对疑点、标注缺陷。批注不会自动改写答案，请先更换配对 TeX 或补充修正语料，再开始下一轮。
5. **本地使用**。安装 Ollama 后运行 `ollama pull qwen2.5:1.5b` 准备原始学生。训练后点「导出到 Ollama」保存独立版本，有开发集时可与原始学生对比。详见[学生模型与 Agent 教师](docs/10-qwen-student.md)。

> 抽检每轮最多查看 5 条训练样本。想知道模型能否处理新文档，请用未参与训练的材料做[配对评测](docs/08-m1-training.md)。[本次 Beta 验证](docs/09-beta-verification.md)记录了单卡训练、留出样本对比和教师误报情况。

需要精细调超参数、对比基线、导出 Ollama 模型或手动冻结快照，展开左侧 **「高级工具」** 里的「转换规则」「训练数据版本」「模型与评测」；在 **「设置 → 模型接入」** 配置本地 Ollama 或 DeepSeek / 百炼 / Kimi / 智谱 / vLLM 等教师 API。

---

## 给 Agent 或自动化脚本调用

服务启动后可在 <http://127.0.0.1:8760/docs> 查看完整 OpenAPI 文档。核心操作接口如下：

| 想要做什么 | 调用接口 |
| --- | --- |
| 查看材料树与配对状态 | `GET /api/projects/{id}/material-tree` |
| 导入材料或关联配对 TeX | `POST /api/projects/{id}/materials`（关联 TeX 传 `kind=target_tex` 和 `source_id`） |
| 批量删除材料 | `POST /api/projects/{id}/materials/batch-delete`（传 `items: [{kind, id}]`） |
| 批量生成预览 | `POST /api/projects/{id}/generations/batch`（传 `document_ids` 与 `mode`） |
| 准备 Qwen 学生权重 | `POST /api/projects/{id}/rounds/prepare-student` |
| 启动一轮材料准备、训练和抽检 | `POST /api/projects/{id}/rounds`，例如 `{"mode":"smoke","reviewer":"agent","paired_sections":true}`（章节模式仅限 LaTeX） |
| Agent 领取与提交 | `POST /api/projects/{id}/agent-reviews/claim` 与 `POST /api/projects/{id}/agent-reviews/{review_id}/submit`，见[示例](docs/10-qwen-student.md) |
| 快速查看材料数、配对数和近期轮次摘要 | `GET /api/projects/{id}/rounds/overview`，按需用 `GET /api/jobs/{job_id}` 读取材料明细 |
| 查看轮次进度或订阅事件 | `GET /api/projects/{id}/rounds` 或 `GET /api/events?project_id={id}` |
| 读取待人工确认的问题 | `GET /api/projects/{id}/questions` |
| 对已保存的预测重试教师审核 | `POST /api/projects/{id}/rounds/{run_id}/feedback`，可能再次产生教师调用费用 |

细粒度直接导入已审核 JSONL、训练前预检（`POST /api/training/preflight`）及完整 PowerShell 自动化脚本见 [训练、导出、评测与 Agent 调用](docs/08-m1-training.md)。

---

## 本地开发与测试

```powershell
uv pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -W error
.\.venv\Scripts\ruff.exe check .
```

---

## 文档导航

| 文档 | 内容说明 |
| --- | --- |
| [系统架构、数据模型与鉴权](docs/01-architecture.md) | Cordis 微内核、SQLite 核心表、防泄漏并查集、LAN 鉴权与安全边界 |
| [任务包与 Windows 安全沙箱](docs/04-taskpack-latex.md) | `markdown_to_latex` 与 `general_sft` 流水线、四层校验、AppContainer 沙箱与 TeX/CUDA 排障 |
| [训练、导出、评测与 Agent 调用](docs/08-m1-training.md) | 一键轮次与高级训练链路、GGUF 导出踩坑、配对评测口径、开训核查清单与 PowerShell 示例 |
| [Beta 实测记录](docs/09-beta-verification.md) | GPU 配置、训练与留出结果、教师审核误报、验证范围 |
| [外部插件开发说明](plugins/README.md) | 如何在 `./plugins/` 下编写热插拔 Cordis 任务包 |
| [LaTeX 模板覆盖说明](config/templates/README.md) | 如何在 `./config/templates/` 自定义导言区模板 |
