# Godfather

Godfather 是一个**本地小模型微调工作台**。你不用自己拼一堆零碎脚本——从导入原始材料、挑出/改好训练数据、冻结切分版本、本地 QLoRA 微调，到导出 GGUF 挂进 Ollama 并与原模型同场比对，整条链路都在一个带 Web 界面的本地服务里跑完。

目前内置两类开箱即用的任务包：

- **通用微调（`general_sft`）**：面向问答、分类、摘要、代码或结构化抽取等任意文本任务，支持直接导入已审核的 JSONL，也支持导入原始语料后由教师模型润色或合成。
- **Markdown → LaTeX（`markdown_to_latex`）**：专门处理科研/中文排版场景，自带确定性规则与 Pandoc 转换、沙箱化 XeLaTeX 编译出 PDF、原稿/产物对照批注与局部修补。
- **Cordis 插件扩展**：底层按轻量化 IoC 微内核设计，想加新的任务场景或模型提供方，往 `plugins/` 里放一个带 `apply(ctx)` 的 `.py` 文件就能在页面里热插拔挂载，不用改框架主代码。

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

只用 CPU 时，运行 `uv pip install --torch-backend cpu -e ".[train]"`，再在「训练设置」选择「CPU · LoRA」。GPU 用户可按系统和驱动选择 CUDA 构建。[PyTorch 安装选项](https://pytorch.org/get-started/locally/)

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
   - Markdown → LaTeX 项目里，同目录同名的 `.md` 与 `.tex` 会自动配对，也可以展开节点点「关联 TeX」手动指定，或者在没有配对 TeX 时由系统自动转换、检查通过后入库；参考样例与训练材料分开存放。
3. **试跑与正式训练**（左侧 **「训练」**）：填好包含 `config.json` 与 `.safetensors` 权重的本地基座目录，建议先点「试跑 3 步」确认环境、显存和 loss 正常，再点「开始训练」。每轮默认基于当前累计的可用材料重新组织数据快照并训练。
4. **审核与局部纠偏**（**「待决策」** / **「批注工作台」**）：训练后可自动抽检模型输出；教师拿不准的样例或转换有疑问的材料会流转到「待决策」，也可在「批注工作台」边看原稿边对 PDF 框选或划词标记缺陷，补充/修好材料后再跑下一轮。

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
| 启动一轮材料准备+训练+抽检 | `POST /api/projects/{id}/rounds`（传 `base_model`、`mode`=`smoke`/`train`、`review`） |
| 查看轮次进度或订阅事件 | `GET /api/projects/{id}/rounds` 或 `GET /api/events?project_id={id}` |
| 读取待人工确认的问题 | `GET /api/projects/{id}/questions` |

细粒度直接导入已审核 JSONL、训练前预检（`POST /api/training/preflight`）及完整 PowerShell 自动化脚本见 [训练、导出、评测与 Agent 调用](docs/08-m1-training.md)。

---

## 本地开发与测试

```powershell
uv pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check .
```

---

## 文档导航

| 文档 | 内容说明 |
| --- | --- |
| [系统架构、数据模型与鉴权](docs/01-architecture.md) | Cordis 微内核、SQLite 核心表、防泄漏并查集、LAN 鉴权与安全边界 |
| [任务包与 Windows 安全沙箱](docs/04-taskpack-latex.md) | `markdown_to_latex` 与 `general_sft` 流水线、四层校验、AppContainer 沙箱与 TeX/CUDA 排障 |
| [训练、导出、评测与 Agent 调用](docs/08-m1-training.md) | 一键轮次与高级训练链路、GGUF 导出踩坑、配对评测口径、开训核查清单与 PowerShell 示例 |
| [外部插件开发说明](plugins/README.md) | 如何在 `./plugins/` 下编写热插拔 Cordis 任务包 |
| [LaTeX 模板覆盖说明](config/templates/README.md) | 如何在 `./config/templates/` 自定义导言区模板 |
