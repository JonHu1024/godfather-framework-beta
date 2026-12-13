# 系统架构与安全边界

这份文档说明 Godfather 内部怎么拆模块、各层怎么配合，以及哪些红线在代码里被强制写死。

---

## 1. 整体结构一句话看懂

![Godfather 系统架构全景](img/01-架构全景.png)

Godfather 是一个**单机优先的 FastAPI 本地服务**：

- **数据层**：所有项目、材料、样本、队列和审计日志全存在一个本地 SQLite 文件（默认 `data/godfather.sqlite3`，WAL 模式）；原件、PDF、日志、导出文件放在内容寻址的 `data/artifacts/` 与 `data/exports/`。
- **扩展层（Cordis 微内核）**：不再把某个微调任务写死在 `app.py` 里，而是用 `CordisKernel` 把数据库、队列、模型注册表、任务包注册表和训练后端接成服务。
- **执行层**：常规任务（材料生成、教师审核、训练、导出、评测）全部通过 `JobQueue` 异步排队；`embedded` 模式下随 Web 进程在后台线程消费，`external` 模式下可由独立 `godfather worker` 进程消费。
- **前端界面（`web/`）**：原生 ES Modules + 无第三方前端打包框架，随 wheel 一起打进安装包，离线也能打开；通过 SSE（`/api/events`）实时推进度，配合轻量局部刷新与表单状态保留。

### 代码目录导览

| 路径 | 职责 |
| --- | --- |
| `src/godfather/__main__.py` | 命令行入口：`serve`（默认）、`worker`、`preflight` |
| `src/godfather/app.py` | FastAPI 工厂、静态网页托管、局域网/回环安全中间件、内置插件挂载 |
| `src/godfather/settings.py` | `config.yaml`、环境变量（`GODFATHER_*`）与运行时热配置（`runtime_config.json`）加载合并 |
| `src/godfather/db.py` & `storage.py` | SQLite 建表/迁移（`SCHEMA_VERSION = 2`）与内容寻址产物仓库 |
| `src/godfather/jobs.py` & `events.py` | 带租约（lease）、幂等键与永不误判成功的后台任务队列和 SSE 事件中心 |
| `src/godfather/cordis/` | Cordis 微内核：`kernel.py`（IoC / `PluginFiber` / `EffectScope`）、`contracts.py`、`builtins.py` |
| `src/godfather/providers/` | 教师接口适配：`ollama`、`openai_compatible`、`manual_import`、预算扣减与缓存 |
| `src/godfather/taskpacks/` | 内置任务包：`latex/`（`markdown_to_latex`）与 `general_sft/`（`general_sft`） |
| `src/godfather/datasets.py` | 防泄漏并查集聚类、比例试算与不可变 JSONL 快照构建 |
| `src/godfather/training/` | 一键轮次编排（`rounds.py`）、本地与 LLaMA-Factory 后端、GPU 锁、导出、配对评测 |
| `src/godfather/policy/` & `controller/` | YAML 规则解析、偏好检查与确定性下一步动作推荐 |
| `src/godfather/api/` | HTTP 路由，按资源拆分为 `projects`、`pipeline`、`rounds`、`training`、`events`、`cordis_admin` |
| `web/` | 浏览器前端资源（含本地内置的 PDF.js） |

---

## 2. Cordis 微内核是怎么工作的

参考插件系统常见的 IoC + 作用域生命周期设计，主要解决“多任务包共存”和“插件改完不用重启”：

1. **服务注入（`provide` / `inject`）**：启动时由 `mount_builtin_plugins` 将 `app`、`db`、`store`、`queue`、`registry`（提供方）、`taskpacks`、`training_backends` 等基础对象注册成服务。
2. **纤维状态机（`PluginFiber`）**：每个插件处于 `pending` → `loading` → `active` → `disposing` / `disposed` 之一。如果某个插件依赖的上游服务被卸载或停用，内核会自动把下游插件级联退回 `pending`；等依赖恢复再自动唤醒。
3. **自动清场（`EffectScope`）**：插件在 `apply(ctx)` 里通过 `ctx.effect(...)` 注册的队列处理器（`queue.register_disposable`）、提供方（`providers.register`）、任务包（`taskpacks.register`）或事件监听（`ctx.on`），都会在停用/重载时逆序自动卸载，不会残留幽灵处理器。
4. **热插拔目录（`plugins/`）**：同时支持单文件 `plugins/*.py` 与包目录 `plugins/*/plugin.py`，可通过页面按钮或 API 在线扫描与重载。

### 任务包契约（`TaskPackSpec`）

```mermaid
stateDiagram-v2
    [*] --> pending: 注册插件并等待 inject 服务
    pending --> loading: 上游依赖全部就绪
    loading --> active: apply(ctx) 注册 EffectScope 完成
    active --> disposing: 停用 / 热重载 / 上游服务卸载
    disposing --> disposed: 按逆序执行 ctx.effect 清理回调
    disposed --> pending: 若仅重载或依赖恢复
```

所有通用模块（材料解析、训练数据组织、评测打分、Ollama 导出）都只认契约不写死业务：

- `id`、`name`、`input_formats`、`modes`
- `ingest_material`：把上传原件解析进文档/样本结构
- `run_generation` / `run_revision`：按模式产生产物或局部修订
- `format_training_example`：把一条数据库样本转成 `(system, user, assistant)` 对话格式
- `score_prediction`：面向该任务类型的评测打分器

---

## 3. “材料 → 训练 → 审核” 主链路与高级链路

![一键训练轮次闭环](img/02-一键训练轮次流.png)

```text
  上传材料 ──▶ 「训练」一键轮次 (training.round)
                  ├─ 1. 检查或配对源材料（缺 TeX 的 Markdown 先尝试 rule_only + 真实编译）
                  ├─ 2. 不合格材料生成 question_card 推入「待决策」
                  ├─ 3. 按内容聚类复用/重建 train/dev/holdout 快照
                  ├─ 4. 抢占 GPU 锁，拉起独立子进程训 LoRA/QLoRA（输出 review_predictions.jsonl）
                  └─ 5. 可选抽检最多 5 条预测，先核对参考答案与规则，再由教师判断其余样本
                          └─ 疑似缺陷转到「待决策」，保留输入、参考答案与模型输出
```

训练首页通过 `GET /api/projects/{id}/rounds/overview` 获取材料统计和近期轮次摘要。展开材料明细时再读取对应任务。网页中的批量导入按项目记录进度，在同一标签页切换工作区视图时会继续处理文件。关闭或刷新网页可能中断尚未上传的文件。

需要自定义超参数、导出 GGUF 或对比基座时，从「高级工具 → 模型与评测」进入。两个入口共用快照、GPU 资源锁和训练记录表。

---

## 4. API 鉴权、任务队列与实时事件流转

启动服务后可在 <http://127.0.0.1:8760/docs> 查看并调试完整 OpenAPI 接口文档。一次后台请求从鉴权到进度推送的完整流转如下：

```mermaid
sequenceDiagram
    participant C as 浏览器 / Agent
    participant G as _pairing_guard 中间件
    participant Q as SQLite JobQueue
    participant W as Worker (内嵌/独立进程)
    participant E as SSE /api/events

    C->>G: POST /api/projects/{id}/rounds
    G->>G: 校验回环 Origin 或 --lan 项目令牌
    G->>Q: 入队 job_id + 幂等键
    Q-->>C: 立即返回 200 {job_id, status: queued}
    W->>Q: 抢占租约 lease 并执行任务
    W->>E: emit_event(stage, done, total, msg)
    E-->>C: event: progress 实时推送前端
```

- **本机访问（未开 `--lan`）**：默认只允许本机回环地址（`127.0.0.1` / `localhost` / `::1`）。所有 `/api/*` 请求都会核对浏览器 `Origin` 与 `Sec-Fetch-Site`，防止陌生网页跨站调用你本机上的 Godfather。
- **局域网访问（`--lan` 或非回环 `--host`）**：
  - 除 `/api/system/pairing` 与 `/api/system/pairing/redeem` 外，其余 API 必须携带项目级会话令牌（Header `x-godfather-session` 或 `x-godfather-pairing`；静态产物下载 URL 与 SSE 支持 `?session=...`）。
  - 会话令牌绑定单个项目：访问别的项目资源返回 `403 scope_mismatch`（或对对象查询返回 `404` 避免越权探测）。
  - 远程设备**无权访问**模型密钥修改（`/api/models-access`）、插件装卸（`/api/plugins`）、本机预算金额、本机目录路径以及 `/docs` 接口文档。

---

## 5. SQLite 数据模型与防泄漏切分规则

Godfather 不使用复杂 ORM：所有结构化元数据存放在本地 SQLite（默认 `data/godfather.sqlite3`，WAL 模式），文件产物存放在内容寻址的 `data/artifacts/`。完整建表语句见 [db.py](../src/godfather/db.py)（当前 `SCHEMA_VERSION = 2`）。

```mermaid
erDiagram
    projects ||--o{ source_documents : "导入原件"
    source_documents ||--o| material_targets : "人工配对 target_tex"
    source_documents ||--o{ documents : "解析文档"
    documents ||--o{ document_revisions : "结构块版本"
    documents ||--o{ generations : "生成轮次"
    generations ||--o{ validation_reports : "4层校验报告"
    documents ||--o{ annotations : "修订绑定批注"
    projects ||--o{ reference_examples : "参考样例"
    projects ||--o{ policies : "策略规则版本"
    policies ||--o{ policy_preferences : "明细偏好"
    projects ||--o{ training_examples : "标准训练样本"
    projects ||--o{ dataset_snapshots : "不可变快照"
    dataset_snapshots ||--o{ training_runs : "驱动微调"
    training_runs ||--o{ evaluation_runs : "配对评测"
    training_runs ||--o{ model_versions : "导出版本链"
    projects ||--o{ jobs : "队列任务"
    jobs ||--o{ job_logs : "运行日志"
    projects ||--o{ question_cards : "待决策卡"
    projects ||--o{ provider_calls : "教师调用审计"
```

### 核心表速览

| 模块 | 核心表 | 作用与关键语义 |
| --- | --- | --- |
| **项目与材料** | `projects`、`source_documents`、`material_targets`、`reference_examples`、`artifacts` | 管理任务包配置、软删除原件（`status = 'removed'` 历史快照仍可溯源）、人工 `source_id -> target_tex` 配对、参考样例与内容寻址文件库 |
| **文档与批注** | `documents`、`document_revisions`、`generations`、`validation_reports`、`annotations` | 按 `block_id` 切块；记录每轮生成与 4 层校验；批注强绑定 `artifact_revision` 与归一化 `bbox`，确认 `source_block_candidates` 后才可触发局部修订 |
| **规则与样本** | `policies`、`policy_preferences`、`training_examples`、`dataset_snapshots` | 版本化 YAML 策略（同项目仅一个 `active`）；样本记录 `label_origin`（`teacher_generated` / `human_reviewed_teacher` / `rule_synthesized` / `manual_import`）；冻结后不可修改的快照 JSONL + `sha256` 清单 |
| **训练与运维** | `training_runs`、`evaluation_runs`、`model_versions`、`resource_locks`、`jobs`、`job_logs`、`events`、`provider_calls`、`question_cards`、`pairing_codes`、`pairing_sessions` | 记录超参与指标、带分母的同批配对评测、Ollama 版本链回滚、GPU 心跳锁、幂等队列、带权重 digest 的教师缓存、待决策问题卡与局域网一次性配对会话 |

### 防数据泄漏的并查集切分规则（`src/godfather/datasets.py`）

```mermaid
flowchart LR
    E["全部候选/已接纳样本"] --> K1["提取输入正文指纹\n+ source_group_id"]
    E -->|仅 markdown_to_latex| K2["提取目标全文 .tex 指纹"]
    K1 --> UF["并查集聚类成簇\n同源/同输入合并"]
    K2 --> UF
    UF --> H["sha256(seed :: 簇代表元)\n按比例整簇分配"]
    H --> T["train\n仅用于微调训练"]
    H --> D["dev\n开发集对比迭代"]
    H --> O["holdout\n留出终检 · 禁入提示词/打包"]
```

- **内容指纹聚类（`_cluster_groups_by_content`）**：把 `source_group_id` 相同、或**输入正文完全一致**的记录用并查集合并成簇；对于 `markdown_to_latex`，**目标全文 `.tex` 完全一致**也会合并；对于 `general_sft`，刻意**不按“答案字符串相同”合并**（避免分类任务里答案同为 `"正面"` 的不同题被误合）。
- **整簇确定性分桶（`_group_split`）**：对 `sha256(seed :: cluster_rep)` 取值，按比例把整簇划入 `train / dev / holdout`，保证同源材料绝不跨集；且训练器锁定只读 `train` / `dev`，人工离线打包与参考提示同样排除 `holdout`。

---

## 6. 不可退让的安全与防呆边界

1. **LaTeX 编译器隔离**：
   - 全平台强制传 `-no-shell-escape`，前置临时 `texmf.cnf` 写死 `openin_any = p` 与 `openout_any = p`，清掉代理环境变量，仅放行本次编译声明的相对路径素材，并带超时进程树强杀。
   - **Windows 原生环境**额外强制启用 OS 级 AppContainer + JobObject + `subst` 虚拟盘符隔离（`win_sandbox.py`）；只要沙箱初始化失败就 **fail-closed 直接中止报错**，绝不退回无隔离编译。
2. **本机与局域网访问边界**：
   - 未启用局域网模式时，本机 `/api/*` 请求会校验 `Host` 与浏览器 `Origin` / `Sec-Fetch-Site`，防止跨站网页偷调本机接口。
   - 只要监听地址不是本机回环地址或开启 `--lan`（`uvicorn --reload` 子进程同样强制继承该状态），就必须通过项目级 8 位一次性配对码兑换会话令牌；跨项目访问任何资源一律按属主拒绝；远端设备无权访问或修改 `/api/models-access`、`/api/plugins` 与 `/docs` 接口文档。
3. **数据集防泄漏**：`holdout` 划分禁止写入手动任务包和教师示范片段，且训练器 (`rounds.py` / `api/training.py`) 强制锁定训练只读 `train`、训练内评测只读 `dev`。
4. **密钥与预算闸门**：API Key 从不在 `/api/models-access` 响应中明文回显；按已知单价计费的外部调用在 `budget.paid_calls_enabled = false` 时会被直接拦截。
