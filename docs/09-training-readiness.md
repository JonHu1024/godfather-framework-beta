# 训练准备审查与 Agent 调用

2026-11-30 审查 `9a0c870`。覆盖项目首次使用、数据导入与切分、训练配置与进程、导出评测、局域网边界，以及 Windows 安装。正式训练是否可启动，取决于实际基座和实际语料的试跑。

## 本轮修正

| 优先级 | 审查发现 | 本地修正 |
| --- | --- | --- |
| P0 | README 使用未定义的 `[train]`。开训环境缺 PEFT、Accelerate 或 bitsandbytes 时，旧预检可能通过，训练也可能把请求的量化或 LoRA 降级。 | 声明 `train` 和 `qlora` 依赖。共享预检检查基座文件、训练依赖、设备和 4bit 后端。LoRA 或 4bit 初始化失败会终止，显式 CPU 训练交给 Trainer 的 CPU 模式。 |
| P0 | 创建运行和 worker 数据准备允许将 `holdout` 作为训练集。 | 训练固定使用 `train`，训练相关评测使用 `dev`；独立评测端点继续支持 `holdout`。 |
| P0 | 通用微调把相同答案视为数据泄漏。分类标签重复时，大量独立输入会被合并成同一个簇，无法切分。 | 按实际输入和显式来源聚类通用样本。不同问题可以共享同一个分类标签。 |
| P0 | 回环 API 默认信任浏览器来源。`serve --reload` 的子进程重新加载设置时，原先可能丢失命令行的 LAN 配对状态。 | 本机 API 校验浏览器来源和默认回环 Host。重载子进程继承 CLI 最终确定的监听与 LAN 设置。 |
| P1 | 现成问答也必须走材料、生成、候选样本、批量接纳、冻结五个入口。训练页面把所有超参数同时展开。 | 通用微调首页可以直接上传已审核 JSONL，一次导入、逐行校验并去重。训练首页先显示快照和基座目录，提供检查配置、三步试跑、正式训练。 |
| P1 | wheel 缺 Web 静态文件。默认命令解析会读取不存在的子命令选项。 | wheel 打包网页及其静态资源，直接运行默认进入服务。 |
| P1 | 等待 GPU 时取消，旧 worker 可能在等待结束后把运行写成暂停。 | worker 在等待返回后重新读取取消状态。 |
| P1 | LLaMA-Factory 接收的文件扩展名、数据集名和消息字段与实际产物不一致，适配器输出目录也未与运行器对齐。 | 对齐 YAML 后缀、顶层数据集名、ShareGPT 消息映射和适配器目录。外部后端的真实运行仍待验证。见 [LLaMA-Factory 数据准备文档](https://llamafactory.readthedocs.io/en/latest/getting_started/data_preparation.html#openai-format)。 |

## 正式开训前要核实的缺口

| 优先级 | 发现和影响 | 本次训练的处理 |
| --- | --- | --- |
| P0 | 分组保护以单份快照为边界。不同 seed、比例或合并后的内容簇，可能使以前参与训练的样本进入新快照的留出集。现有内容比较也无法覆盖同义改写。见 [快照分组](../src/godfather/datasets.py)。 | 从同一份冻结快照取训练、开发和留出数据。对同源材料填写一致的 `source_group_id`。最终留出集需要核对是否已出现在过往训练或教师上下文。 |
| P0 | 本地运行记录了路径与可选的 `base_revision`，导出时重新读取该路径。目录被覆盖后，记录无法证明导出使用了同一份权重。见 [训练脚本](../src/godfather/training/scripts/train_local.py)和[导出链路](../src/godfather/training/export.py)。 | 用独立目录保存基座、分词器及文件哈希，训练和导出期间固定目录内容。 |
| P1 | 通用评测把 JSON 判断装入 `has_latex`、把中文保留写为常量。激活流程允许没有评测的候选，通过率主要反映格式和非空。见 [通用评分器](../src/godfather/taskpacks/general_sft/plugin.py)和[激活校验](../src/godfather/training/models.py)。 | 发布前在固定数据上用业务评分。分类看标签正确率，抽取看字段准确率或合法性，开放问答用人工抽样。根据任务给基线和候选设置相同的提示条件。 |
| P1 | 默认锁协调工作台内部任务，外部进程仍可能抢显存。现有预检检测设备与依赖，峰值显存取决于基座、上下文长度和批大小。见 [资源锁](../src/godfather/training/resources.py)和[运行器](../src/godfather/training/runner.py)。 | 先释放推理常驻显存，再用实际基座和覆盖长样本的语料试跑。三步默认只取训练集前 8 条，长上下文需要单独覆盖。 |
| P1 | 旧的宽松语料解析会跳过错误行或文本回退，且把多轮 `messages` 的 user 和 assistant 分别拼接。见 [语料解析](../src/godfather/taskpacks/general_sft/pipeline.py)。 | 已审核单轮数据走新的严格 JSONL 入口。使用旧入口前核对样本数、历史对话顺序和缺失答案。 |
| P1 | 远程教师配置对 API 响应脱敏，设置文件会写入原始值。见 [运行时配置保存](../src/godfather/settings.py)。 | 保护本机数据目录。统一训练流程可由本地主机独立运行；工作台支持从环境变量读入教师密钥。 |
| P2 | 仓库缺少自动 Windows 训练流水线。LLaMA-Factory 与导出/Ollama 涉及各自的外部依赖；不同后端对训练参数的支持不完全一致。 | 首轮使用 `local` 后端。将安装、三步 QLoRA、导出和评测作为后续自动验收项目。 |

## 启动门槛

1. **数据**。用实际语料冻结一份快照。训练集、开发集、留出集都有代表性样本。记录快照 ID、SHA-256、分组和标签来源。
2. **运行**。在实际基座上运行三步检查。核对设备、是否使用 4bit/LoRA、步数、有限的 loss，以及适配器路径。补测长样本并观察显存。
3. **结果**。正式训练完成后，导出候选并和基座比较。只使用开发集迭代，把留出集保留给最终验收。

## 本轮验证

- Windows 11 和 RTX 5060 Laptop，PyTorch `2.7.1+cu128`、Transformers `4.57.6`、PEFT `0.18.1`、bitsandbytes `0.50.2`。
- pytest 的 286 项测试和 Ruff 检查通过。wheel 包含网页及 PDF.js 静态资源。
- API 冒烟包含 24 条合成输入，快照分成训练 21 条、开发 1 条、留出 2 条。真实 NF4 LoRA 训练 3 步完成，保存了 `adapter_model.safetensors`。
- Chrome 端从空项目完成 JSONL 导入、冻结、基座目录检查和 GPU 训练。使用随机初始化的微型 Qwen2 基座与合成数据，生成的适配器也完成了基座合并。正式语料、正式基座和当前 Windows 环境中的 GGUF/Ollama 链路仍待验证。

## Agent 接口

本机服务默认端口 `8760`，请求结构可在 [OpenAPI](http://127.0.0.1:8760/docs) 查询。接口中的 `ready` 代表基础训练条件，正式任务还应检查 `counts.dev` 和 `counts.holdout`。预检不创建运行，重复上传同一批已审核样本也不会产生新的相同样本。提交运行的端点每次调用都会创建新运行，超时后先查列表再决定是否重发。

| 步骤 | 方法与路径 |
| --- | --- |
| 创建项目 | `POST /api/projects`，传 `name` 和 `taskpack: "general_sft"` |
| 导入已审核问答 | `POST /api/projects/{project_id}/datasets/labeled`，multipart 字段 `file` |
| 试算切分 | `POST /api/projects/{project_id}/datasets/snapshots/preview` |
| 冻结快照 | `POST /api/projects/{project_id}/datasets/snapshots` |
| 检查配置 | `POST /api/training/preflight?project_id={project_id}`，返回 `ready`、`counts` 和逐项 `checks` |
| 排队运行 | `POST /api/training/runs?project_id={project_id}`，返回 `run_id` 和 `job_id` |
| 轮询运行 | `GET /api/training/runs/{run_id}` 或 `GET /api/jobs/{job_id}` |

下面的 PowerShell 示例启动三步试跑。用已有 JSONL 和本地基座目录替换前两行。

```powershell
$Dataset = "D:\data\reviewed.jsonl"
$BaseModel = "D:\models\Qwen2.5-1.5B-Instruct"
$Server = "http://127.0.0.1:8760"

function Post-Json($Uri, $Payload) {
    Invoke-RestMethod -Method Post -Uri $Uri -ContentType "application/json; charset=utf-8" -Body (
        ConvertTo-Json -InputObject $Payload -Depth 8 -Compress
    )
}

$Project = Post-Json "$Server/api/projects" @{ name = "第一次微调"; taskpack = "general_sft" }
$Datasets = "$Server/api/projects/$($Project.id)/datasets"
$Import = curl.exe --fail-with-body --silent --show-error -F "file=@$Dataset" "$Datasets/labeled"
if ($LASTEXITCODE -ne 0) { throw "导入失败：$Import" }
$Import | ConvertFrom-Json

$Split = @{ seed = "godfather-1" }
$Preview = Post-Json "$Datasets/snapshots/preview" $Split
if ($Preview.counts.train -lt 1) { throw "训练集为空，请检查样本分组和比例" }
$Snapshot = Post-Json "$Datasets/snapshots" $Split
$Request = @{
    dataset_snapshot_id = $Snapshot.id
    base_model = $BaseModel
    device = "cuda"
    max_steps = 3
    max_train_samples = 8
    gradient_accumulation_steps = 1
    logging_steps = 1
}
$Preflight = Post-Json "$Server/api/training/preflight?project_id=$($Project.id)" $Request
$Preflight.checks | Format-Table code, ok, fatal, detail
if (-not $Preflight.ready) { throw "请先处理预检问题" }

$Run = Post-Json "$Server/api/training/runs?project_id=$($Project.id)" $Request
Invoke-RestMethod "$Server/api/training/runs/$($Run.run_id)"
```
