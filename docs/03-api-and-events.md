# API 与实时事件接口参考

所有接口均可通过运行服务后的 <http://127.0.0.1:8760/docs> 在线调试。以下对照当前后端路由源码整理按业务域分组的完整接口列表。

---

## 1. 访问控制与鉴权规则

- **本机访问（未开 `--lan`）**：默认只允许本机回环地址（`127.0.0.1` / `localhost` / `::1`）。所有 `/api/*` 请求都会核对浏览器 `Origin` 与 `Sec-Fetch-Site`，防止陌生网页跨站调用你本机上的 Godfather。
- **局域网访问（`--lan` 或非回环 `--host`）**：
  - 除 `/api/system/pairing` 与 `/api/system/pairing/redeem` 外，其余 API 必须携带项目级会话令牌（Header `x-godfather-session` 或 `x-godfather-pairing`；静态产物下载 URL 与 SSE 支持 `?session=...`）。
  - 会话令牌绑定单个项目：访问别的项目资源返回 `403 scope_mismatch`（或对对象查询返回 `404` 避免越权探测）。
  - 远程设备**无权访问**模型密钥修改、插件装卸、本机预算金额、本机目录路径以及 `/docs` 接口文档。

---

## 2. 系统、配对、Cordis 插件与模型接入

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/system/preflight` | 本机环境自检（LaTeX 引擎/字体、Pandoc、教师提供方健康度、任务包、预算、worker 配置） |
| `GET /api/system/pairing?project_id=...` | 查看当前项目的 8 位配对码与剩余有效期（仅本机请求会自动轮换过期码） |
| `POST /api/system/pairing/redeem` | 用 8 位配对码兑换项目会话令牌 `session_token`（含来源 IP 防爆破限流） |
| `POST /api/system/pairing/rotate` | 立即轮换指定项目配对码并踢出所有旧设备会话 |
| `GET /api/system/pairing/sessions` | 查看指定项目或全部活跃配对设备会话列表 |
| `GET /api/taskpacks` | 列出所有已注册 Cordis 任务包规格与能力字段 |
| `GET /api/plugins` | 查看全部 `PluginFiber` 状态、提供方与导出目录（仅本机返回目录路径） |
| `POST /api/plugins/discover` | 在线扫描 `./plugins/` 热装载外部插件（仅本机） |
| `POST /api/plugins/{plugin_name}/enable` / `disable` / `reload` | 在线启用、停用或热重载插件（仅本机） |
| `GET /api/models-access` / `PUT /api/models-access` | 读取/热保存教师默认提供方、远程 API（密钥脱敏不回显）、Ollama、预算、LaTeX 与导出路径 |
| `POST /api/models-access/test` | 探活远程或 Ollama 模型列表，或真实发起一次测试对话 Ping |
| `GET /api/models-access/models?provider=...` | 获取当前提供方下可选模型清单 |
| `POST /api/models-access/ollama/unload` | 一键通知 Ollama 卸载模型以腾出显卡显存 |

---

## 3. 项目、材料与一键训练轮次

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/projects` / `POST /api/projects` | 列出或创建项目（传 `name`、`taskpack`、`description`） |
| `GET /api/projects/{id}` / `PATCH` / `DELETE` | 读取详情、更新项目设置/`active_model`、删除项目 |
| `GET /api/projects/{id}/overview` | 项目仪表盘统计（文档/轮次/批注/样本计数、四层检查分布、近期生成与活跃任务、控制器建议） |
| `GET /api/projects/{id}/activity-counts` | 顶部栏角标快速查询：运行中任务数与未决问题数 |
| `POST /api/projects/{id}/materials` | 流式上传材料（`kind`: `markdown`/`corpus`/`dataset`/`asset`/`reference_md`/`reference_tex`/`reference_pdf`/`target_tex`；关联 TeX 时传 `source_id`） |
| `GET /api/projects/{id}/materials` | 获取平铺材料、参考样例与产物资产清单 |
| `GET /api/projects/{id}/material-tree` | 获取按路径与配对关系组织好的材料树（含 `sources` / `references` / `attachments` / `labeled_uploads`） |
| `DELETE /api/projects/{id}/materials/{kind}/{material_id}` | 软删或删除单项材料 |
| `POST /api/projects/{id}/materials/batch-delete` | 批量删除多项材料（传 `items: [{kind, id}]`） |
| `POST /api/projects/{id}/rounds` | 启动一轮自动化训练（材料检查+自动快照+微调+可选抽检；`mode`: `smoke`/`train`） |
| `GET /api/projects/{id}/rounds` | 查询项目最近的一键轮次进度与材料处理详情 |
| `POST /api/projects/{id}/rounds/{run_id}/feedback` | 对某轮成功的训练预测重跑教师抽检（`review_predictions`） |
| `POST /api/projects/{id}/rounds/{job_id}/cancel` | 取消进行中的一键训练或教师抽检任务 |

---

## 4. 文档、生成、批注、样本与规则

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/projects/{id}/documents` / `POST` / `GET /api/documents/{doc_id}` | 文档列表、从产物解析新建文档、查最新修订与分块结构 |
| `POST /api/projects/{id}/generations` | 触发单篇生成（传 `document_id`、`mode`、`provider`、`model`、`template_name`、`force`；`force=True` 忽略幂等缓存强制重跑） |
| `POST /api/projects/{id}/generations/batch` | 对 `document_ids` 批量投递生成任务 |
| `GET /api/projects/{id}/generations` / `GET /api/generations/{gen_id}` | 列表及含 4 层校验报告的生成详情 |
| `GET /api/projects/{id}/review-items` / `GET /api/generations/{gen_id}/review` | 「批注工作台」产物选择器与原稿/产物对照详情 |
| `GET /api/artifacts/{id}` / `GET /api/artifacts/{id}/content` | 查产物元信息或直接读取文件内容（PDF / TeX / 日志 / 图片） |
| `GET/POST /api/projects/{id}/annotations` | 按文档/状态查批注，或创建绑定 `artifact_revision` 与 `bbox` 的新批注 |
| `PATCH` / `DELETE /api/annotations/{id}` | 修改缺陷描述或关联源块，或删除批注 |
| `POST /api/annotations/{id}/accept` | 确认 `block_ids`（多选）并触发教师局部修订并重编 |
| `GET /api/projects/{id}/questions` / `POST /api/questions/{qid}/answer` | 读取「待决策」问题卡并提交回答/审核结论 |
| `GET /api/projects/{id}/examples` / `PATCH /api/examples/{eid}` / `POST .../examples/batch-status` | 查看与批量更改训练样本状态（`accepted` / `rejected` / `candidate` / `needs_review`） |
| `POST /api/projects/{id}/datasets/labeled` | **通用微调专享**：一步导入并校验已审核的单轮 JSONL（每行须含非空 `instruction` 与 `output`，自动去重并标为 `accepted`） |
| `POST /api/projects/{id}/datasets/snapshots/preview` / `POST/GET .../snapshots` | 只读试算切分比例与去重簇数；冻结及列出不可变快照 |
| `GET /api/projects/{id}/datasets/taskpack` / `POST .../datasets/import` | 导出不含 `holdout` 的人工离线打包包，以及带 `input_hash` 校验的结果回导 |
| `GET/POST /api/projects/{id}/policies` / `GET .../active` / `PATCH .../policies/{pid}` | 列出、保存/解析新 YAML 规则、查当前生效策略或切换历史策略版本 |
| `GET/POST /api/projects/{id}/controller/state` / `propose` / `actions` | 查询当前项目状态、生成确定性建议动作并校验/执行 |

---

## 5. 训练后端、导出、评测、任务与 SSE 事件

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/training/backends` / `GET /api/training/resources` | 查看 `local` / `llamafactory` 后端能力及实时 GPU 锁/Ollama 显存占用 |
| `POST /api/training/preflight?project_id=...` | 仅做依赖、基座目录、设备、4bit 与样本数预检（返回 `ready` 与逐项 `checks`，不入队） |
| `POST /api/training/runs` / `GET /api/training/runs` / `GET /api/training/runs/{run_id}` | 提交、列表与查询微调训练运行（`GET` 带运行日志尾段与指标） |
| `POST /api/training/runs/{run_id}/cancel` / `export` | 终止训练进程树；将已完成适配器合并基座→GGUF→量化→注册进 Ollama |
| `GET/POST /api/training/evaluations` | 用 `dev` 或 `holdout` 固定集对候选与基线同场配对评测（禁止传 `train`） |
| `GET /api/training/models` / `POST .../models/{id}/activate` / `POST .../models/rollback` | 查看版本、按评测与产物校验后启用（`force=true` 可跳过告警）、沿链回滚上一版本 |
| `GET /api/projects/{id}/jobs` / `GET /api/jobs/{job_id}` / `POST .../cancel` / `resume` | 查看队列列表与日志、取消队列任务或恢复 `waiting_user` / `paused_*` 任务 |
| `GET /api/events?project_id=...` / `GET /api/events/history` | **SSE 实时事件流**（`event: progress`）与历史事件回溯 |

### SSE 事件推送负载示例

`GET /api/events?project_id=prj-xxx` 会以标准 `text/event-stream` 推送：

```text
id: 42
event: progress
data: {"id": 42, "project_id": "prj-xxx", "job_id": "job-xxx", "stage": "train", "done": 10, "total": 120, "message": "...", "ts": "2026-12-03T11:20:00+08:00", "artifact_ids": [], "cost": {}, "payload": {}}
```

客户端重连可带 `?last_id=42`（或标准请求头 `Last-Event-ID`）继续接收之后的新事件，无新事件时服务端每隔约 15 秒发送 `: ping` 保活。
