# M1：训练、导出与配对评测指南

Godfather 提供两层入口来完成本地模型微调：日常直接使用网页首页 **「训练」** 的一键轮次；需要手动调超参、挑特定快照、导出进 Ollama 或做开发/留出集同场对照时，进入 **「高级工具 → 模型与评测」**。

---

## 一、主流程：一键训练轮次（`rounds.py`）

```mermaid
flowchart LR
    M["材料树 & 配对 TeX"] --> R1["主入口：「训练」一键轮次\n自动备料 -> 冻结快照 -> QLoRA -> 抽检 5 条"]
    M --> R2["高级：「模型与评测」\n自调超参 -> 导出 GGUF -> 配对评测 -> 激活"]
    R1 --> DB[("共享快照表 & GPU 资源锁")]
    R2 --> DB
```

首页 **「训练」** 可直接准备 [Qwen2.5-1.5B 学生权重并使用 Agent 审核](10-qwen-student.md)，也可填入包含 `config.json` 与 `.safetensors` 的本地基座目录。长文按标题训练时只学习配对的章节片段。下文的教师服务重试和自动分流规则适用于选择「已配置的教师模型」的轮次。

- **「试跑 3 步」（`mode = "smoke"`）**：`max_steps = 3`、`max_train_samples = 8`、`gradient_accumulation_steps = 1`，快速验证显卡依赖、显存占用、loss 有限且能保存适配器。
- **「开始训练」（`mode = "train"`）**：全量跑完一轮（默认梯度累积 `16`），具体依次做 4 件事：
  1. **整理材料**：对于已配对 TeX 的 Markdown，直接登记为已接纳样本；未配对材料先用 `rule_only` 转换并编译检查；对通用微调未审核语料同样运行规则预处理；凡编译或检查没通过的，自动创建一张问题卡放进 **「待决策」**，本轮不把脏数据放进训练。
  2. **自动切分并冻结快照**：沿用项目上一轮切分 `seed` 与比例（没有历史时尝试寻找能分出非空 `train` 的种子），按内容簇切分并落盘不可变快照。
  3. **独立子进程微调**：申请全局 GPU 锁后拉起 `train_local.py`（默认 4bit QLoRA，若选 `CPU · LoRA` 需关闭 4bit）；启用抽检时，从本轮训练集中按来源抽取输入完整的样本，生成 `review_predictions.jsonl`。抽检只用于排查问题。请用开发集或留出集验证泛化效果。
  4. **可选教师抽检（默认开启）**。每轮最多抽查 5 条训练集预测，先与参考答案比对，再把需要判断的样本交给教师模型。你可以在「待决策」查看原输入、参考答案和产物，选择「无需修改」或「保存缺陷」。

### 已配置的教师模型如何分流

- **与参考答案一致**包括完全相同的输出。对于未要求精确格式的任务，系统也识别单个公式的等价定界符和少量中文句末标点差异。这些样本无需调用教师。
- **待人工**包括教师无法确定的样本，以及数值、肯定或否定结论、公式、花括号或 LaTeX 环境存在明显差异的样本。没有输出或三段内容合计超过 18,000 字符时，也会转交人工。系统不会据此自动改写标签。
- **教师通过**包括教师判为正确或仅有轻微差异的样本。切换教师前，建议用一组包含正确、错误、等价改写的本领域例子校准，尤其要检查错译和事实颠倒。
- **未完成**表示预测失败或教师未返回可用的判断。教师只返回 `needs_human` 时仍会生成待决策卡片。仅返回 `pass` 或 `minor` 且没有 JSON 对象时，系统不会自动放行。
- **重试教师审核**使用已保存的预测。教师服务异常时，先检查模型接入和预算。重试会重新请求需要教师判断的样本，按量计费的服务可能再次收费。若预测本身生成失败，重试教师不会重新生成预测。
- Agent 可读取 `feedback.reference_matches`、`feedback.passed`、`feedback.needs_review` 与 `feedback.unavailable`。`passed` 包含 `reference_matches`。两者相减就是教师判断通过的数量。

---

## 如何看训练进度

- 「材料处理明细」显示每份材料准备了多少条样本。数据划分显示冻结快照内的条数。试跑最多取 8 条训练样本，再由分词预检过滤，因此「有效样本」可能更少。
- 本地 CUDA 训练的 `metrics.peak_cuda_allocated_bytes` 记录从模型加载到训练结束时 PyTorch 累计观测到的显存分配峰值，不含其他进程或驱动保留的显存。CPU 训练返回 `null`。
- 「训练损失」衡量本次训练中模型预测答案的误差。比较不同轮次时请保持基座、样本和分词设置一致，并查看独立评测结果。
- 训练进程的输出会逐行写入运行目录的 `train.log`。日志中的 `loss` 是当前记录区间的损失，`train_loss` 是训练结束时汇总的平均损失。中断后可以查看已经写入的日志。重新开始一轮默认会从基座重新训练。
- 本地训练会为完整答案和结束符预留空间。放不下时跳过整条样本，记录在 `dropped_oversized_answer_samples`。如果只是输入过长，则从输入左侧裁剪并计入 `truncated_samples`。原始材料和已冻结的快照都不变。
- 正式训练前请核对裁剪数量。转换长文档时，建议按章节配对拆分 Markdown 和 TeX，避免模型学到缺少上下文的转换。增大序列长度前请检查模型的上下文上限与显存。
- 「待决策」中的缺陷说明用于记录人工意见，不会自动改写答案。需要修正训练目标时，请更换对应 TeX，或移除有误的语料并重新导入修正版，再开始下一轮。

## 二、高级链路：训练后端、导出与配对评测（`/api/training/*`）

![高级训练、导出与配对评测](img/04-训练导出与评测.png)

展开 **「高级工具 → 模型与评测」**，完整能力如下：

```text
冻结快照（train/dev/holdout）
   │
   ▼  预检（依赖 / 基座文件 / CUDA / 4bit bitsandbytes）+ 抢占 GPU 锁
独立训练进程（local 或 llamafactory 后端）
   │  产出 LoRA 适配器或权重 + metrics_json + 日志
   ▼
合并基座权重（merge_lora.py）
   │
   ▼  llama.cpp convert_hf_to_gguf.py → llama-quantize（如 q4_k_m）
Modelfile → ollama create godfather-latex:v001（全局唯一递增编号）
   │
   ▼  回读 Ollama /api/show 验证模板生效
固定开发集 / 留出集同批配对评测（候选 vs 基线）→ 激活或沿链回滚
```

### 1. 两个训练后端怎么选

| 后端 ID | 底层实现 | 特点 |
| --- | --- | --- |
| `local`（默认） | `godfather.training.scripts.train_local`（`transformers + PEFT + accelerate + bitsandbytes`） | 依赖最少、Windows 下最稳，自带严谨的预检和样本截断保护 |
| `llamafactory` | `llamafactory-cli` 适配器 | 自动生成训练 YAML 与 `dataset_info.json`，适合本机已配好 LLaMA-Factory 且需要其原生特性时使用 |

### 2. 训练防呆规则（虽然反直觉，但都是硬经验）

| 规则 | 为什么要这么做 |
| --- | --- |
| 训练集为空 / 预检任一致命项不通过 → 直接拒绝开训 | 绝不悄悄降级（比如你选了 4bit 却没装 `bitsandbytes`，直接终止报错而不是假装训了全量） |
| 答案末尾强制拼上 `eos_token` | 没学到结束符时，模型推理会一直吐满 `max_tokens` 拖垮评测 |
| 空答案样本一律剔除并记数 | 避免拿 Prompt 最后一个 token 充当监督标签 |
| 序列超长时优先截断 **Prompt 开头** | 从整段末尾截断会把答案切没，导致模型只看提问、算不出正确 loss |
| 「取消」用进程树强杀（Windows 用 `taskkill /T`，POSIX 用进程组信号） | 防止网页点取消后显卡上还挂着僵尸训练进程吃显存 |
| 「重启/恢复」界面标为「重新开始」 | `local` 后端不保存完整优化器状态，因此从头用同参数再训，不冒充精确续训 |
| 导出失败**不修改**原训练的 `succeeded` 状态 | 训好就是训好了，换配好 `llama_cpp_dir` 后直接重导就行 |

### 3. 导出 Ollama 的大坑：`TEMPLATE` 字符串陷阱

早期排查发现：在 `Modelfile` 里写 `TEMPLATE qwen` 时，Ollama 会把它当作**字面量模板 `"qwen"`** 而不是内置模板名，导致模型每次推理只在前面收到四个字母。

现在的导出策略（`training/export.py`）：

- **分词器自带 `chat_template` 时**：不写自定义 `TEMPLATE` 行，由 GGUF 里打包的分词器聊天模板直接交给 Ollama 处理，保证推理格式与训练完全一致；
- **使用本框架固定提示模板时**：写入与训练脚本逐字匹配的 `### 指令\n{{ .Prompt }}\n\n### 回答\n`；
- **用户手动传入合法 Go template（含 `{{`）时**：使用用户模板；
- 执行完 `ollama create` 后立刻回读 `/api/show`，如果发现模板是一个不含 `{{` 的短字符串，直接报错提示，不让坏模型默默上线。

### 4. 同场配对评测（`training/evaluate.py`）与发布激活

- **只允许用 `dev` 或 `holdout` 评测**：提交 `split="train"` 会被接口直接拒绝（拿训练集考试毫无意义）。
- **同输入交错配对执行**：对同一条输入紧挨着跑基线和候选，且固定 `temperature = 0.0` 与采样种子（`providers.ollama.seed`），并记录双方的权重 `digest`，避免先后批处理引发的冷启动与显存状态漂移混入分差。
- **所有指标强制带分母**：
  - `non_empty_rate`（非空输出数 / 总样本数）
  - `has_latex_rate`（LaTeX 结构或 JSON 合法数 / 总样本数）
  - `mean_block_coverage`（源块覆盖率 / 可比较块数）
  - `mean_similarity`（参考文本字符相似度均值）
  - `cjk_rate`（中文保留未丢失数 / 总样本数）
  - `mean_latency_ms`（平均单条毫秒延迟 / 有耗时样本数）
- **激活护栏与沿链回滚**：启用候选版本前会校验 GGUF/Ollama 模型确实存在且若有评测不得全空或显著劣于基线（必要时传 `force=true` 强制切换）；回滚沿 `previous_version` 单向指针回退一步，不会在两个版本间来回震荡。

---

## 三、正式开训前请人工核实的 6 件事

### 先用独立项目检查本机 GPU

在项目根目录运行下面的命令，把模型路径换成本机的基座目录。脚本会创建独立的验证项目和 8 条合成样本，实际执行 3 步 QLoRA 训练。加上 `--skip-export` 后，脚本会在训练检查结束时退出，不会导出或切换模型。

```powershell
.\.venv\Scripts\python.exe scripts/verify_m1.py --base-model D:/models/Qwen2.5-1.5B-Instruct --device cuda --max-steps 3 --skip-export
```

检查末行是否显示 `steps=3`、`device=cuda` 和 `4bit=nf4`。每次验证都会保留单独的运行目录。可在该目录的 `train_metrics.json` 中查看训练进程分配的显存峰值（`peak_cuda_allocated_bytes`，单位为字节），其他应用和驱动占用另计。

这一步只检查本机能否完成训练。判断模型有没有学会任务时，请保留未参与训练的文档，在相同提示和解码设置下对比基座与微调模型。对于 Markdown 转 LaTeX，还要检查公式、环境、遗漏段落和编译结果。可参考[本次单卡验证的设置和结果](09-beta-verification.md)。

### 再检查正式数据

用真实语料与大尺寸基座模型（如 Qwen2.5-1.5B/7B）开跑正式微调前，建议先逐项核实：

1. **同一套来源保持同一份冻结快照**：不同 `seed`、不同比例下，同源材料（尤其是人工改写后的同义版本）如未填写一致的 `source_group_id`，仍可能跨进不同集合；正式汇报前请从**同一份**冻结快照里取 `train`、`dev` 与 `holdout`。
2. **保护基座目录不被覆写**：训练与后续 GGUF 导出阶段都会按路径重读基座权重，确保基座文件夹内容在微调期间稳定不变。
3. **贴合实际任务的业务评分**：通用 `general_sft` 内置评分反映“非空、文本相似度、JSON 合法率”；若是分类或信息抽取任务，发布前务必结合业务脚本跑一次准确率或关键字段抽查。
4. **先释放常驻显存，再测真实长样本**：如果 Ollama 正挂着大模型占显存，训练前先调用「卸载 Ollama 模型」（`ollama stop`）；另外 3 步试跑默认只读前 8 条样本，正式开训前拿包含最长输入的那批样本验证一次峰值显存（或调小 `max_seq_length`）。
5. **多轮对话或宽松语料导入先核数**：单轮已审核数据优先走严格接口 `/datasets/labeled`（逐行校验且保留错误行号报错），避免旧宽松解析器把缺失或长对话扁平化。
6. **保管好本机数据目录**：`data/runtime_config.json` 会在本机保存配置覆盖（虽然 API 响应脱敏，磁盘本机文件仍需注意权限，或直接改用环境变量 `GODFATHER_OPENAI_API_KEY` 注入密钥）。

---

## 四、Agent / 脚本自动化调用规范与示例

- 完整接口结构见本机 <http://127.0.0.1:8760/docs>。
- `POST /api/training/preflight?project_id=...` 只检查、不建运行，可放心地在开训前反复探测 `ready` 与 `checks`。
- `GET /api/projects/{id}/rounds/overview` 适合轮询。用 `GET /api/jobs/{job_id}` 获取单次任务详情。轮次任务的审核统计在 `result.feedback`，独立重试任务的审核统计直接位于 `result`。
- `POST /api/projects/{id}/rounds/{run_id}/feedback` 对保留了审核预测的运行重新提交审核。训练任务成功时也要检查审核状态，`partial` 表示有未完成项，`unavailable` 表示没有可供审核的预测。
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
