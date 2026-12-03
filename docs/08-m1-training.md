# M1：训练、导出与配对评测指南

Godfather 提供两层入口来完成本地模型微调：日常直接使用网页首页 **「训练」** 的一键轮次；需要手动调超参、挑特定快照、导出进 Ollama 或做开发/留出集同场对照时，进入 **「高级工具 → 模型与评测」**。

---

## 一、主流程：一键训练轮次（`rounds.py`）

在首页 **「训练」** 填入基座模型目录（必须包含 `config.json` 与 `.safetensors` 权重），即可触发：

- **「试跑 3 步」（`mode = "smoke"`）**：`max_steps = 3`、`max_train_samples = 8`、`gradient_accumulation_steps = 1`，快速验证显卡依赖、显存占用、loss 有限且能保存适配器。
- **「开始训练」（`mode = "train"`）**：全量跑完一轮（默认梯度累积 `16`），具体依次做 4 件事：
  1. **整理材料**：对于已配对 TeX 的 Markdown，直接登记为已接纳样本；未配对材料先用 `rule_only` 转换并编译检查；对通用微调未审核语料同样运行规则预处理；凡编译或检查没通过的，自动创建一张问题卡放进 **「待决策」**，本轮不把脏数据放进训练。
  2. **自动切分并冻结快照**：沿用项目上一轮切分 `seed` 与比例（没有历史时尝试寻找能分出非空 `train` 的种子），按内容簇切分并落盘不可变快照。
  3. **独立子进程微调**：申请全局 GPU 锁后拉起 `train_local.py`（默认 4bit QLoRA，若选 `CPU · LoRA` 需关闭 4bit）；训练结束自动在开发集/样本上生成 `review_predictions.jsonl`。
  4. **可选教师抽检（默认开启）**：按设定的默认教师模型抽检最多 5 条预测对比原答案；拿不准或有明显错误、或输出过长超过 18,000 字符的案例会推入 **「待决策」** 让你确认（带「无需修改」和「保存缺陷」两种决定）。

---

## 二、高级链路：训练后端、导出与配对评测（`/api/training/*`）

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
