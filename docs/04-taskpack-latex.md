# 任务包详解：Markdown → LaTeX 与 General SFT

Godfather 内置两个开箱即用的 Cordis 任务包。本文用平实语言把它们各自处理什么输入、跑哪些步骤、有哪些常见坑讲清楚。

---

## 一、`markdown_to_latex` 任务包

定位：解决中文与科技类 Markdown 转 LaTeX 时公式乱拆、表格崩溃、`ctex` 字体找不到、编译失败却被当成成功、改一点却把全篇搞乱的问题。

### 1. 四种生成模式（分别记录、各自算账）

| 模式 | 有无大模型 | 做什么 | 什么时候选它 |
| --- | --- | --- | --- |
| `rule_only` | 无 | 用内置 Python 规则把分块转成 TeX 并进沙箱编 PDF | 最快验证全链路，也适合作为一键轮次的无配对兜底转换 |
| `pandoc_baseline` | 无 | 调本机 `pandoc` 转主体正文，再包进受控导言区编译 | 机器装了 `pandoc` 时，用来建立确定性工具对照基线 |
| `tool_assisted` | 有 | 先让 `pandoc` 转草稿，再让教师按偏好修语义环境和样式 | 节省教师 Token、适合逐步把工具稿改出学术风格 |
| `teacher_direct` | 有 | 教师直接按结构块从 Markdown 合成 TeX（遇故障可有限回退规则） | 用来生产最贴近最终微调学生模型分布的高质量 SFT 样本 |

- 四种模式都在同一套四层校验和沙箱编译下跑，但**工具完成的活儿绝不算进模型的功劳**，调用数与回退次数都会如实写进 `generations.stats_json`。
- 同样的输入/模式/模型/模板组合默认按幂等键复用历史任务；需要重跑时前端勾「强制重跑」或调用 API 传 `force: true` 即可生成全新 `job_id`。

### 2. 流水线是怎么把一篇 Markdown 变成 PDF 的？

1. **分块解析（`mdparse.py`）**：按标题、段落、列表、表格、代码块、数学块、图片等切出带稳定 `block_id` 的结构树，并记录上下文与标题路径；批注与分块切分（`chunk_blocks`）都严禁在公式/代码/表格中间劈开。
2. **内联与表格兼容处理（`assembler.py`）**：
   - 段落和表格内联按 **行内代码（`` `...` ``）→ 数学公式 → 图片 → 粗体/斜体** 的顺序剥离并还原，避免代码里的 `$HOME` 或 `*` 被当成数学或斜体标记；
   - 表格单元格内若出现独立显示公式定界符 `$$...$$` 或 `\[...\]`，会自动降级转成 `$\displaystyle ...$`，并把公式里的裸 `&` 转义成 `\&`，避免在 `tabular` / `longtable` / `tabularx` 中报 `Missing $ inserted.`；正文和独立公式块仍按原规则输出。
3. **受控导言区与 Pandoc 兼容（`templates.py` & `pandoc_base.py`）**：
   - 内置模板 `preamble_zh_ctex`、`preamble_plain`（英文名 `preamble_en_academic` 自动映射到它）默认加载了 `calc`、`longtable`、`booktabs`、`caption` 等包，支持 Pandoc 比例列宽（`\real{0.3333}`）。
   - 针对 Pandoc 3.x 给无标题表格输出的 `\def\LTcaptype{none}` 在 TeX Live 2024+ 新版 `longtable.sty` 中会触发 `No counter 'none' defined` 的问题，`pandoc_base.py` 会通过 `kpsewhich longtable.sty` 自动判断宏包版本，在新版环境下将其改为 `\def\LTcaptype{}`，同时完整保留有标题表格的正常编号。
4. **安全沙箱与失败状态回传（`compiler.py` / `win_sandbox.py` / `pipeline.py`）**：
   - 全平台恒定 `-no-shell-escape`、前置 `openin_any = p` / `openout_any = p`、仅带白名单相对路径附件；Windows 原生再叠一层 AppContainer + `subst` 虚拟盘符。
   - **只要编译失败或工程/内容校验判定为 `fail`**，`.tex` 源码和完整编译 `.log` 依然会保留为可读产物（可在工作台或队列直接点开），同时后台任务 `jobs.status` 会准确标为 `failed`，再也不会出现“没编出 PDF 队列还亮绿灯”。

### 3. 四层质量检查

| 层级 | 检查什么 | 常见结果说明 |
| --- | --- | --- |
| **工程层 (`engineering`)** | 退出码、超时、缺引用图片、未定义交叉引用/文献、`! ` 致命报错 | 任一致命问题直接 `fail` |
| **内容层 (`content`)** | 标题/列表是否丢项、公式源码串是否保留、`\ref` 是否找得到 `\label`、中文是否大面积丢失 | 公式做过等价改写时提示 `warn` 让人抽眼确认；丢段/全英文丢失判 `fail` |
| **版面层 (`layout`)** | 统计编译日志里的 `Overfull \hbox` / `Underfull` / `Float lost` 信号 | 仅提示警告信号，真实美观与跨页遮挡仍需人在 PDF 预览看 |
| **偏好层 (`preference`)** | 对照项目 `policy.yaml` 里的 `require_package` / `require_environment` / `forbid_command` | 违背项目硬规则时告警或判不通过 |

### 4. 批注、待决策与修订边界

- 在工作区「批注工作台」中，左边固定对照原稿或配对 TeX，右边支持在 PDF 画框或在生成的 `.tex` 源码里直接划选片段写缺陷描述；保存后会记录在 `annotations` 表中（强绑定产物 `artifact_revision` 与坐标，防止文件重排错位）。
- 对需要多块联合修订的场景，底层 `/api/annotations/{id}/accept` 接口会强制要求 `source_block_candidates` 处于 `confirmed` 状态，只改定位到的代码块并重编验证后记为 `human_reviewed_teacher`。
- 若策略开启 `validator_config.wait_on_teacher_questions: true`，教师遇到歧义返回问题时会把任务暂停成可恢复的 `waiting_user`，用户到「待决策」回答后用 `/api/jobs/{id}/resume` 从当前轮次继续。

---

## 二、`general_sft` 任务包（通用指令微调）

当你微调的模型不是做 Markdown 转 LaTeX，而是做 **问答、分类、抽取、摘要、代码生成** 时，新建项目选 `general_sft`：

- **支持两种导入路径**：
  1. **直接导入已审核样本（推荐已有干净数据时使用）**：通过 `POST /api/projects/{id}/datasets/labeled` 上传每行一个 JSON 对象的 UTF-8 JSONL（严格要求非空 `instruction` 与 `output`，可选 `input` / `system` / `source_group_id`），逐行 Pydantic 校验并按内容指纹去重后直接标为 `accepted`。
  2. **常规材料页导入（需要加工或混合格式时）**：导入 `.jsonl` / `.json` / `.csv` / `.tsv` / `.md` / `.txt`，`parse_sft_source_items` 会自动识别常见的 `messages`、`instruction/input/output`、`prompt/response`、`question/answer` 或分隔符文本，在「训练」页点击试跑/正式训练或按 `rule_only` / `tool_assisted` / `teacher_direct` 跑生成入库。
- **专用评测指标**：除了非空率之外，还会计算参考文本字符相似度（`mean_similarity`）与参考为 `{...}` / `[...]` 时的 JSON 格式合法率。
