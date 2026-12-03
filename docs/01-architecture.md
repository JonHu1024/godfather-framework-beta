# 系统架构与安全边界

这份文档说明 Godfather 内部怎么拆模块、各层怎么配合，以及哪些红线在代码里被强制写死。

---

## 1. 整体结构一句话看懂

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

所有通用模块（材料解析、训练数据组织、评测打分、Ollama 导出）都只认契约不写死业务：

- `id`、`name`、`input_formats`、`modes`
- `ingest_material`：把上传原件解析进文档/样本结构
- `run_generation` / `run_revision`：按模式产生产物或局部修订
- `format_training_example`：把一条数据库样本转成 `(system, user, assistant)` 对话格式
- `score_prediction`：面向该任务类型的评测打分器

---

## 3. “材料 → 训练 → 审核” 主链路与高级链路

```text
  上传材料 ──▶ 「训练」一键轮次 (training.round)
                  ├─ 1. 检查或配对源材料（缺 TeX 的 Markdown 先尝试 rule_only + 真实编译）
                  ├─ 2. 不合格材料生成 question_card 推入「待决策」
                  ├─ 3. 按内容聚类复用/重建 train/dev/holdout 快照
                  ├─ 4. 抢占 GPU 锁，拉起独立子进程训 LoRA/QLoRA（输出 review_predictions.jsonl）
                  └─ 5. 可选：教师抽检最多 5 条预测，疑似缺陷推入「待决策」
```

同时，面向需要精细控制的场景，原本的 **高级链路**（转换规则 → 手动批量审样本/试算快照 → `模型与评测` 自配超参训练、GGUF 导出、同批交错配对评测、模型激活/回滚）全部完整保留，两套入口共用同一套底层快照、GPU 资源锁和训练记录表。

---

## 4. 不可退让的安全与防呆边界

1. **LaTeX 编译器隔离**：
   - 全平台强制传 `-no-shell-escape`，前置临时 `texmf.cnf` 写死 `openin_any = p` 与 `openout_any = p`，清掉代理环境变量，仅放行本次编译声明的相对路径素材，并带超时进程树强杀。
   - **Windows 原生环境**额外强制启用 OS 级 AppContainer + JobObject + `subst` 虚拟盘符隔离（`win_sandbox.py`）；只要沙箱初始化失败就 **fail-closed 直接中止报错**，绝不退回无隔离编译。
2. **本机与局域网访问边界**：
   - 未启用局域网模式时，本机 `/api/*` 请求会校验 `Host` 与浏览器 `Origin` / `Sec-Fetch-Site`，防止跨站网页偷调本机接口。
   - 只要监听地址不是本机回环地址或开启 `--lan`（`uvicorn --reload` 子进程同样强制继承该状态），就必须通过项目级 8 位一次性配对码兑换会话令牌；跨项目访问任何资源一律按属主拒绝；远端设备无权访问或修改 `/api/models-access`、`/api/plugins` 与 `/docs` 接口文档。
3. **数据集防泄漏**：`holdout` 划分禁止写入手动任务包和教师示范片段，且训练器 (`rounds.py` / `api/training.py`) 强制锁定训练只读 `train`、训练内评测只读 `dev`。
4. **密钥与预算闸门**：API Key 从不在 `/api/models-access` 响应中明文回显；按已知单价计费的外部调用在 `budget.paid_calls_enabled = false` 时会被直接拦截。
