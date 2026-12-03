# 训练准备审查与 Agent 自动化调用指南

在用真实语料与大尺寸基座模型（如 Qwen2.5-1.5B/7B）开跑正式微调前，建议先按本文确认所有开关与约束，也可直接套用文末的 PowerShell / HTTP 脚本由 Agent 自动驱动整条链路。

---

## 一、关键防呆修正一览（为什么之前会踩坑）

| 重点检查项 | 已落地的代码保护 |
| --- | --- |
| **依赖与量化严检** | `pyproject.toml` 声明了独立可选依赖组 `[train]` 与 `[qlora]`；共享预检会校验基座目录（`config.json` + `.safetensors`）、CUDA 设备可用性、4bit 下 `bitsandbytes` 状态，绝不静默退化。 |
| **训练集 / 留出集绝对隔离** | `rounds.py` 与 `api/training.py` 锁定训练仅使用 `train`、训练内评测仅使用 `dev`；仅独立评测接口开放 `holdout` 用于最终验收。 |
| **通用样本聚类不误杀标签** | `general_sft` 按实际输入正文指纹与显式 `source_group_id` 聚类，不再把答案相同（如多条样本标签都是 `"是"`）的不同问题合并到同一个分组。 |
| **本机与热重载安全** | 未开 `--lan` 时本机 API 校验 `Origin` / `Sec-Fetch-Site` 与回环 Host；`serve --reload` 重启子进程通过环境变量继承监听地址与 LAN 配对状态。 |
| **快速直通路径** | 「材料」到「训练」可一键串通；对于已审核好的通用 SFT 问答，可直接走 `/datasets/labeled` 一步入库为 `accepted`。 |
| **等待显存时取消不写错状态** | 若在等 GPU 锁期间被用户取消，worker 在拿到/退出等待后重新读取数据库最新取消态，直接收敛到 `cancelled`。 |

---

## 二、正式开训前请人工核实的 6 件事

1. **同一套来源保持同一份冻结快照**：不同 `seed`、不同比例下，同源材料（尤其是人工改写后的同义版本）如未填写一致的 `source_group_id`，仍可能跨进不同集合；正式汇报前请从**同一份**冻结快照里取 `train`、`dev` 与 `holdout`。
2. **保护基座目录不被覆写**：训练与后续 GGUF 导出阶段都会按路径重读基座权重，确保基座文件夹内容在微调期间稳定不变。
3. **贴合实际任务的业务评分**：通用 `general_sft` 内置评分反映“非空、文本相似度、JSON 合法率”；若是分类或信息抽取任务，发布前务必结合业务脚本跑一次准确率或关键字段抽查。
4. **先释放常驻显存，再测真实长样本**：如果 Ollama 正挂着大模型占显存，训练前先调用「卸载 Ollama 模型」（`ollama stop`）；另外 3 步试跑默认只读前 8 条样本，正式开训前拿包含最长输入的那批样本验证一次峰值显存（或调小 `max_seq_length`）。
5. **多轮对话或宽松语料导入先核数**：单轮已审核数据优先走严格接口 `/datasets/labeled`（逐行校验且保留错误行号报错），避免旧宽松解析器把缺失或长对话扁平化。
6. **保管好本机数据目录**：`data/runtime_config.json` 会在本机保存配置覆盖（虽然 API 响应脱敏，磁盘本机文件仍需注意权限，或直接改用环境变量 `GODFATHER_OPENAI_API_KEY` 注入密钥）。

---

## 三、Agent / 脚本自动化调用规范与示例

- 完整接口结构见本机 <http://127.0.0.1:8760/docs>。
- `POST /api/training/preflight?project_id=...` 只检查、不建运行，可放心地在开训前反复探测 `ready` 与 `checks`。
- `POST /api/projects/{id}/datasets/labeled` 按内容与来源幂等入库，重复传同一份 JSONL 不会产生重复训练样本。
- `POST /api/training/runs` 与 `POST /api/projects/{id}/rounds` **每次调用都会新建一轮运行**；若请求超时，请先 `GET /api/projects/{id}/rounds` 或 `/api/training/runs` 查询后再决定是否重试。

### PowerShell 一键脚本：导入已审核 JSONL → 冻结快照 → 预检 → 启动 3 步试跑

把前两行的本地文件路径和基座目录换成你自己的即可直接执行：

```powershell
$Dataset = "D:\data\reviewed.jsonl"
$BaseModel = "D:\models\Qwen2.5-1.5B-Instruct"
$Server = "http://127.0.0.1:8760"

function Post-Json($Uri, $Payload) {
    Invoke-RestMethod -Method Post -Uri $Uri -ContentType "application/json; charset=utf-8" -Body (
        ConvertTo-Json -InputObject $Payload -Depth 8 -Compress
    )
}

# 1. 创建通用微调项目
$Project = Post-Json "$Server/api/projects" @{ name = "第一次微调"; taskpack = "general_sft" }
$Datasets = "$Server/api/projects/$($Project.id)/datasets"

# 2. 严格导入已审核 JSONL 样本
$Import = curl.exe --fail-with-body --silent --show-error -F "file=@$Dataset" "$Datasets/labeled"
if ($LASTEXITCODE -ne 0) { throw "导入失败：$Import" }
$Import | ConvertFrom-Json

# 3. 试算并冻结快照（正式训练请再核对 counts.dev 和 counts.holdout）
$Split = @{ seed = "godfather-1" }
$Preview = Post-Json "$Datasets/snapshots/preview" $Split
if ($Preview.counts.train -lt 1) { throw "训练集为空，请检查样本分组与比例" }
$Snapshot = Post-Json "$Datasets/snapshots" $Split

# 4. 预检基座、依赖、CUDA 与 4bit 后端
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
if (-not $Preflight.ready) { throw "请先处理预检失败项再开训" }

# 5. 提交 3 步试跑并查询状态
$Run = Post-Json "$Server/api/training/runs?project_id=$($Project.id)" $Request
Invoke-RestMethod "$Server/api/training/runs/$($Run.run_id)"
```
