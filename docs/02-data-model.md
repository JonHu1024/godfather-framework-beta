# 数据模型与防泄漏切分规则

Godfather 不使用复杂 ORM：所有结构化元数据存放在本地 SQLite（默认 `data/godfather.sqlite3`，WAL 模式），文件产物存放在内容寻址的 `data/artifacts/`。完整建表语句见 [db.py](file:///d:/Codes/Antigravity/Codes/GodfatherFramework/src/godfather/db.py)（当前 `SCHEMA_VERSION = 2`）。

---

## 1. 一张图看清表之间的关系

```text
projects ──┬── source_documents ──┬── material_targets (一对一配对 target_tex)
           │                      └── documents ── document_revisions (blocks + context)
           │                                          ├── generations ── validation_reports
           │                                          └── annotations (绑定 artifact + doc_rev + bbox)
           ├── reference_examples (参考 md / tex / pdf 三元组)
           ├── policies ── policy_preferences
           ├── training_examples ── dataset_snapshots (不可变 train/dev/holdout)
           ├── training_runs ── evaluation_runs / model_versions
           ├── artifacts (原件 / tex / pdf / log / asset / dataset / round_review)
           ├── jobs ── job_logs / events (SSE)
           ├── provider_calls (教师调用缓存、耗时与费用审计)
           ├── pairing_codes / pairing_sessions (局域网项目级凭证)
           ├── controller_actions / question_cards (待决策卡)
           └── resource_locks (全局稀缺资源如 GPU 串行锁)
```

---

## 2. 核心表精讲（说人话版）

### 项目与材料配对
- **`projects`**：存项目名称、`taskpack`（如 `markdown_to_latex`、`general_sft` 或外部插件注册的 ID）、当前激活模型 `active_model`、当前生效策略版本号 `policy_version`。
- **`source_documents`**：保存上传的**原始输入文件**（带内容哈希 `sha256`、`artifact_id`、`dialect`、`status`）。支持软删除标记 `status = 'removed'`：删掉后不会再被新训练轮次或列表查到，但历史上已冻结的数据集快照依然能追溯。
- **`material_targets`**：专门记录「某份 Markdown 材料 ↔ 人工配对的标准 `.tex`」的映射（`source_id -> tex_artifact_id`）。一轮训练准备材料时，命中配对表的会直接按 `manual_import` 生成已接纳样本；更换配对 TeX 时，同一 `source_group_id` 下旧的自动/配对样本会被标记为 `superseded`。
- **`reference_examples`**：存放供教师模型参考的示例三元组（`md_artifact_id` / `tex_artifact_id` / `pdf_artifact_id`）。只作提示参考，绝不放进训练或留出集评测。
- **`artifacts`**：内容寻址仓库索引，记录 `kind`（`markdown` / `tex` / `pdf` / `log` / `asset` / `dataset` / `reference_*` / `round_review`）、`revision`（`sha256:...`）、真实磁盘路径与扩展 `meta_json`。

### 文档结构、生成与批注
- **`documents` & `document_revisions`**：
  - 把 Markdown 解析成按稳定顺序编号的结构块列表 `blocks_json`（如 `block-0001`，含 `kind` / `text` / `level` / `path` / `line_start`..`line_end` / `meta`）及文档上下文 `context_json`。
  - *真实行为提醒*：在「材料」页重新上传同名文件会创建新的 `source_document` 和 `document`；只有通过批注修订写回（`write_back_revision`）才会让同一文档产生 `revision >= 2`。
- **`generations` & `validation_reports`**：
  - 记录每一轮转换的模式（`pandoc_baseline` / `rule_only` / `tool_assisted` / `teacher_direct` / `paired_import`）、使用提供方与模型、输出 `.tex` / `PDF` 产物 ID、`status`（`running` / `succeeded` / `failed`）以及 `stats_json`（含编译日志 `compile.log_artifact_id` 与错误摘要）。
  - 每一轮生成会固定产生 4 条 `validation_reports`（`engineering` / `content` / `layout` / `preference`）。
- **`annotations`**：
  - 每条批注同时绑定了 `artifact_id`、`artifact_revision`、`document_revision`、`page_index` 与归一化坐标 `bbox_json`（`[x, y, w, h]`），防止文档重排或重编译后旧框默默指歪。
  - `source_block_candidates_json` 存候选源码块列表，`mapping_confidence` 为 `confirmed` 或 `needs_review`；只有确认定位后才能触发教师局部修订。

### 规则、样本与冻结快照
- **`policies` & `policy_preferences`**：版本化的项目规范（YAML + sha256），同一项目同时只有一个 `active` 版本；保存同版本号不同内容时会自动加后缀，不会静默覆盖历史策略。
- **`training_examples`**：每条标准化训练样本都会记录 `task_type`、`source_group_id`、`input_payload_json`、`target_payload_json`、`teacher_json`（含教师模型与权重 `digest`）、`policy_version`、`prompt_version`、`label_origin` 与 `status`（`candidate` / `accepted` / `rejected` / `needs_review` / `superseded`）。

`label_origin` 取值约定：

| 取值 | 真正含义 |
| --- | --- |
| `teacher_generated` | 教师模型生成并通过质量检查 |
| `human_reviewed_teacher` | 根据人工批注局部修订并重新编译通过 |
| `rule_synthesized` | 纯确定性规则产出（工具产物，不能算作教师或模型智能） |
| `manual_import` | 人工直接导入的标准答案 / 配对 TeX / 已审核 JSONL |

- **`dataset_snapshots`**：冻结后不可更改。保存 `train` / `dev` / `holdout` 的条目统计 `counts_json`、分组归属与哈希校验 `manifest_json`（含 `holdout_excluded_from_prompt = true`），并在磁盘落盘 LF 换行的 JSONL 与 `sha256` 校验和。

### 训练、评测、队列与待决策
- **`training_runs` / `evaluation_runs` / `model_versions` / `resource_locks`**：记录微调参数快照与指标、同批配对评测结果（每项带分母及失败清单）、导出的 Ollama/GGUF 版本链表（含回滚）和带心跳续租的 GPU 串行锁。
- **`jobs` / `job_logs` / `events`**：后台队列状态机、幂等键唯一索引 `idx_job_idem`、租赁超时接管字段与跨进程可读 SSE 事件表。
- **`provider_calls`**：按 `(cache_key, project_id, status)` 索引的教师响应缓存与成本审计表（缓存键带模型权重 digest，切换底层权重即失效）。
- **`question_cards`**：写入需要人看卡拍板的问题（含 `material_review` 转换告警与 `training_review` 教师抽检疑问，以及开启 `wait_on_teacher_questions` 时的交互问答卡）。
- **`pairing_codes` & `pairing_sessions`**：局域网按项目签发的短期 8 位配对码及兑换后的会话令牌哈希。

---

## 3. 防数据泄漏的切分规则（`src/godfather/datasets.py`）

为了防止“同一个题稍微改两句，一半进 `train` 另一半进 `dev` 或 `holdout`”，快照构建严格走下面 4 步：

1. **先做内容指纹聚类（并查集 `_cluster_groups_by_content`）**：
   - 把 `source_group_id` 相同的样本归在一组；
   - 如果两条记录**输入正文完全一样**（比如同一篇 Markdown 分别跑过 `rule_only` 和 `teacher_direct`），用并查集合并成同一个簇；
   - 对于 `markdown_to_latex`，如果**目标全文 `.tex` 完全一样**，也会合并成一个簇；对于 `general_sft`，刻意**不再按“答案字符串相同”合并**（否则文本分类任务里所有回答是 `"正面"` 的不同样本会被错误糊成一团）。
2. **按簇确定性分桶（`_group_split`）**：对 `sha256(seed :: cluster_rep)` 取值，按归一化后的 `train / dev / holdout` 比例把整簇划入同一集合，保证同簇样本绝不跨集。
3. **写死用途边界**：
   - 训练器（`rounds.py` / `training/runner.py`）锁定只能用 `train` 训练、`dev` 跑训练内评估，禁止拿 `holdout` 训模型；
   - `holdout` 分组会被记录进 `manifest.group_assignments`，在生成手动任务包或筛选教师示例时自动剔除。
4. **人工任务包一致性校验**：导入离线标注结果时会核对 `input_hash`，如果原输入已变化直接拒绝导入。
