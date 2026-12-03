# Godfather

Godfather 是本地模型微调工作台。它将训练样本、冻结快照、微调记录、GGUF 模型和评测结果保存在项目里。通用微调适用于问答、分类和结构化抽取。Markdown → LaTeX 项目还提供编译和 PDF 批注。

## 首次启动

需要 Python 3.10–3.13。下面使用 Windows PowerShell、uv 和推荐的 Python 3.13。

```powershell
uv venv --python 3.13
uv pip install -e .
.\.venv\Scripts\python.exe -m godfather serve
```

打开 [本机工作台](http://127.0.0.1:8760)。安装到虚拟环境后也可用 `godfather serve` 启动。Linux/macOS 使用 `.venv/bin/python`。

## 从材料开始训练

1. 新建项目，选择「通用微调」或「Markdown → LaTeX」。
2. 在「材料」导入文件或文件夹。通用微调需要带答案的 JSONL、JSON、CSV 或文本。Markdown 和同目录同名 TeX 会配对，也可以展开 Markdown 节点手动关联。训练材料和供教师参考的样例分开管理。
3. 在「训练」填写本地基座目录，点「试跑 3 步」或「开始训练」。系统会整理材料、保存本轮实际使用的数据版本，并显示材料状态和训练步数。
4. 教师抽样检查模型输出。复杂案例在「待决策」中并排显示原答案和产物，填写缺陷即可。追加材料后可以再开始一轮。

Markdown 没有配对 TeX 时，工作台会尝试自动转换。只有通过本轮检查的材料才会自动进入训练。每轮默认从所选基座使用当前累计材料重新训练。教师抽检用于发现缺陷，正式验收在「模型与评测」用开发集和留出集完成。

### 安装训练依赖

本地训练需要 PyTorch、Transformers、PEFT 和 Accelerate。NVIDIA 4bit 训练还需要 bitsandbytes。先安装和显卡兼容的 CUDA 版 PyTorch，再安装训练依赖。例如 Windows 上 RTX 50 系列可从官方 CUDA 12.8 源安装：

```powershell
uv pip install --index https://download.pytorch.org/whl/cu128 "torch==2.7.1"
uv pip install -e ".[train,qlora]"
.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

基座目录需包含 `config.json`、分词器和 safetensors 权重。默认训练用 NVIDIA GPU 和 4bit LoRA。用 CPU 试跑时，在「训练设置」选择「CPU · LoRA」。工作台与数据整理可单独安装。XeLaTeX 用于 LaTeX 项目的 PDF 编译。Ollama 和 llama.cpp 用于模型导出及评测。

正式训练前请核对开发集与留出集、确认三步试跑产出适配器，并保存本次使用的快照与基座版本。导出后，先与基座对比评测，再决定是否启用候选版本。

## Agent 调用

在本机 [OpenAPI](http://127.0.0.1:8760/docs) 可查看请求结构。

| 操作 | 接口 |
| --- | --- |
| 查看材料树 | `GET /api/projects/{id}/material-tree` |
| 导入或关联 | `POST /api/projects/{id}/materials`，关联 TeX 时传 `kind=target_tex` 和 `source_id` |
| 批量删除材料 | `POST /api/projects/{id}/materials/batch-delete`，传入 `items`，每项包含 `kind` 和 `id` |
| 批量生成预览 | `POST /api/projects/{id}/generations/batch`，传 `document_ids` 和 `mode` |
| 开始一轮训练 | `POST /api/projects/{id}/rounds`，传 `base_model`、`mode`（`smoke` 或 `train`）、`review` |
| 读取进度 | `GET /api/projects/{id}/rounds` 或订阅该项目的 SSE 事件 |
| 获取待决策 | `GET /api/projects/{id}/questions` |

细粒度接口、部署前检查和显式固定快照的方法见[训练准备审查与 Agent 调用示例](docs/09-training-readiness.md)。

## 开发

```powershell
uv pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check .
```

- [架构](docs/01-architecture.md)
- [API 与队列](docs/03-api-and-events.md)
- [Windows LaTeX](docs/06-windows-latex.md)
- [训练、导出与评测](docs/08-m1-training.md)
- [插件开发](plugins/README.md)
