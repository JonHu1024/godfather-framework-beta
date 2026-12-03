"""生成架构与流程全景图（PNG）。

为什么不用 AI 随意生图：架构图的价值在于每个节点都与代码模块一一对应；
用脚本绘制可以在模块演进时随时重跑脚本刷新图片，保证文档图文不错位。

用法：
    python scripts/make_diagrams.py
输出：
    docs/img/*.png
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "img"

# ---- 字体：兼容原生 Windows、WSL 与常见 Linux 发行版 ----
CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/mnt/c/Windows/Fonts/msyh.ttc",
    "/home/jon_hu/.local/share/fonts/msyh.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]
for font_path in CANDIDATES:
    if Path(font_path).exists():
        try:
            font_manager.fontManager.addfont(font_path)
            name = font_manager.FontProperties(fname=font_path).get_name()
            plt.rcParams["font.sans-serif"] = [name]
            break
        except Exception:  # noqa: BLE001
            continue
plt.rcParams["axes.unicode_minus"] = False

# ---- 配色（克制深灰对比面板 + 清晰语义强调） ----
BG = "#111318"
BOX_EDGE = "#2c3340"
BOX_FACE = "#191d24"
INNER_FACE = "#14181f"
ACCENT = "#4fd1a5"
ACCENT2 = "#6ea8fe"
WARN = "#f4b942"
DANGER = "#ef6b6b"
TEXT = "#eef2f6"
MUTED = "#98a2b3"

FIG_W = 13.0


def box(
    ax,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    subtitle: str = "",
    *,
    edge: str = BOX_EDGE,
    face: str = BOX_FACE,
    title_color: str = TEXT,
    dashed: bool = False,
    title_size: float = 11.5,
    sub_size: float = 8.8,
) -> tuple[float, float]:
    """画圆角卡片，返回中心坐标 (cx, cy)。"""
    patch = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle="round,pad=0.01,rounding_size=0.018",
        linewidth=1.35,
        edgecolor=edge,
        facecolor=face,
        linestyle="--" if dashed else "-",
        zorder=2,
    )
    ax.add_patch(patch)
    if subtitle:
        lines_n = subtitle.count("\n") + 1
        title_ratio = 0.84 if lines_n >= 4 else (0.72 if lines_n == 3 else 0.65)
        sub_ratio = 0.40 if lines_n >= 4 else (0.32 if lines_n == 3 else 0.29)
        ax.text(
            x + w / 2,
            y + h * title_ratio,
            title,
            ha="center",
            va="center",
            color=title_color,
            fontsize=title_size,
            weight="bold",
            parse_math=False,
            zorder=3,
        )
        ax.text(
            x + w / 2,
            y + h * sub_ratio,
            subtitle,
            ha="center",
            va="center",
            color=MUTED,
            fontsize=sub_size,
            linespacing=1.35,
            parse_math=False,
            zorder=3,
        )
    else:
        ax.text(
            x + w / 2,
            y + h / 2,
            title,
            ha="center",
            va="center",
            color=title_color,
            fontsize=title_size,
            weight="bold",
            parse_math=False,
            zorder=3,
        )
    return (x + w / 2, y + h / 2)


def arrow(
    ax,
    p1: tuple[float, float],
    p2: tuple[float, float],
    label: str = "",
    *,
    color: str = ACCENT,
    style: str = "-|>",
    rad: float = 0.0,
    lx: float = 0.0,
    ly: float = 0.0,
    fontsize: float = 8.6,
    dashed: bool = False,
) -> None:
    ax.add_patch(
        FancyArrowPatch(
            p1,
            p2,
            arrowstyle=style,
            mutation_scale=13,
            linewidth=1.35,
            color=color,
            connectionstyle=f"arc3,rad={rad}",
            linestyle="--" if dashed else "-",
            shrinkA=3,
            shrinkB=3,
            zorder=1,
        )
    )
    if label:
        mx = (p1[0] + p2[0]) / 2 + lx
        my = (p1[1] + p2[1]) / 2 + ly
        ax.text(
            mx,
            my,
            label,
            ha="center",
            va="center",
            color=color,
            fontsize=fontsize,
            parse_math=False,
            zorder=4,
            bbox=dict(boxstyle="round,pad=0.2", fc=BG, ec="none", alpha=0.92),
        )


def new_fig(height: float):
    fig, ax = plt.subplots(figsize=(FIG_W, height), dpi=160)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    return fig, ax


def save(fig, name: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    fig.savefig(path, facecolor=BG, bbox_inches="tight", pad_inches=0.22)
    plt.close(fig)
    print(f"  写出 {path.relative_to(ROOT)}")
    return path


# ==========================================================================
# 图 1：系统架构全景（Cordis 微内核 + 前后端 + 外部执行边界）
# ==========================================================================
def diagram_architecture() -> Path:
    fig, ax = new_fig(8.0)
    ax.text(0.5, 0.965, "Godfather 系统架构全景", ha="center", va="center", color=TEXT, fontsize=17, weight="bold")
    ax.text(
        0.5,
        0.926,
        "浏览器界面 → FastAPI 路由与鉴权 → Cordis 微内核 + AppContext → 插件任务包 → 本地外部工具",
        ha="center",
        va="center",
        color=MUTED,
        fontsize=10,
    )

    lx, lw = 0.03, 0.59
    rx, rw = 0.71, 0.26

    # 1. 浏览器层
    box(
        ax,
        lx,
        0.76,
        lw,
        0.115,
        "浏览器工作台（web/ 原生 ES 模块 + 内置 PDF.js）",
        "工作区：训练 · 材料 · 待决策 · 批注工作台    |    高级：转换规则 · 数据版本 · 模型与评测",
        edge=ACCENT,
        title_size=11.5,
    )

    # 2. FastAPI 层
    box(
        ax,
        lx,
        0.60,
        lw,
        0.105,
        "FastAPI 路由与安全边界（api/ + app.py）",
        "回环 Origin 校验 · --lan 项目级 8 位配对码 · REST 参数校验 · /api/events SSE 实时流",
        edge=BOX_EDGE,
        title_size=11,
    )

    # 3. Cordis + AppContext 核心底座
    core_y, core_h = 0.34, 0.205
    box(ax, lx, core_y, lw, core_h, "", edge=ACCENT2)
    ax.text(
        lx + 0.018,
        core_y + core_h - 0.032,
        "Cordis 微内核 & AppContext（IoC 服务总线 · EffectScope 热卸载 · 共享底座）",
        ha="left",
        va="center",
        color=ACCENT2,
        fontsize=10.5,
        weight="bold",
        zorder=3,
    )
    parts = [
        (0.05, "db", "SQLite 元数据\n(20+ 表 WAL)"),
        (0.195, "store", "内容寻址仓库\nartifacts / exports"),
        (0.34, "queue", "任务队列\n租约 + 幂等键"),
        (0.485, "teacher", "教师网关\n预算与缓存"),
    ]
    pw = 0.13
    for x, t, s in parts:
        box(ax, x, core_y + 0.025, pw, 0.105, t, s, edge=ACCENT2, face=INNER_FACE, title_size=10, sub_size=7.8)

    # 4. 可插拔能力层
    caps = [
        (0.05, "taskpacks/latex", "Markdown→TeX\n沙箱编译 + 批注"),
        (0.195, "taskpacks/general_sft", "通用指令微调\n多格式 + 严格JSONL"),
        (0.34, "plugins/*.py", "外部热插拔扩展\n在线扫描 / 热重载"),
        (0.485, "training + rounds", "一键轮次 · 数据聚类\n微调 · 导出 · 评测"),
    ]
    for x, t, s in caps:
        box(ax, x, 0.145, pw, 0.125, t, s, edge=ACCENT, face=BOX_FACE, title_size=9.2, sub_size=7.8)

    # 底座 -> 能力层垂直连接
    for x in (0.115, 0.26, 0.405, 0.55):
        arrow(ax, (x, core_y + 0.025), (x, 0.273), color=MUTED)

    # 层间主箭头
    arrow(ax, (0.33, 0.76), (0.33, 0.708), "HTTP JSON + SSE", lx=0.09, ly=0.0, color=ACCENT)
    arrow(ax, (0.33, 0.60), (0.33, 0.548), "鉴权后分发", lx=0.07, ly=0.0, color=ACCENT2)

    # 5. 右侧外部进程 / 资源边界
    ax.text(rx + rw / 2, 0.895, "外部进程与本地存储", ha="center", va="center", color=WARN, fontsize=11, weight="bold")
    exts = [
        (0.75, "教师推理服务", "Ollama / DeepSeek / 百炼等 API"),
        (0.60, "Windows TeX 沙箱", "AppContainer + subst + xelatex"),
        (0.45, "Pandoc（可选）", "无标题 longtable 版本兼容"),
        (0.30, "本地基座模型", "config.json + safetensors"),
        (0.15, "训练 / 导出工具", "PyTorch QLoRA · llama.cpp · Ollama"),
    ]
    for y, t, s in exts:
        box(ax, rx, y, rw, 0.095, t, s, edge=WARN, face="#1f1b13", title_size=10, sub_size=8)

    # 右侧统一总线，不交叉连线
    bus_x = 0.648
    for y_dst, lbl in [
        (0.797, "抽检/合成"),
        (0.647, "安全编译"),
        (0.497, "工具基线"),
        (0.347, "读权重"),
        (0.197, "训练/GGUF"),
    ]:
        ax.plot([lx + lw, bus_x], [0.22, 0.22], color=WARN, linewidth=1.35, zorder=1)
        ax.plot([bus_x, bus_x], [0.22, y_dst], color=WARN, linewidth=1.35, zorder=1)
        arrow(ax, (bus_x, y_dst), (rx - 0.004, y_dst), label=lbl, color=WARN, ly=0.022, fontsize=8)

    ax.text(
        0.5,
        0.045,
        "安全红线：LaTeX 恒定禁 shell-escape · 局域网默认项目级配对隔离 · holdout 永不进训练集或提示词",
        ha="center",
        va="center",
        color=MUTED,
        fontsize=9.3,
    )
    return save(fig, "01-架构全景.png")


# ==========================================================================
# 图 2：一键训练轮次闭环（材料 → 快照 → 训练 → 抽检 → 待决策）
# ==========================================================================
def diagram_round_loop() -> Path:
    fig, ax = new_fig(5.8)
    ax.text(0.5, 0.95, "「材料 → 训练 → 纠偏」一键轮次闭环", ha="center", va="center", color=TEXT, fontsize=16, weight="bold")
    ax.text(
        0.5,
        0.905,
        "在网页「训练」页点击「试跑 3 步」或「开始训练」，后台串联执行以下全部环节",
        ha="center",
        va="center",
        color=MUTED,
        fontsize=9.5,
    )

    steps = [
        ("1. 导入与配对", "材料树自动配对\n同名 .md + .tex\n或严格 JSONL"),
        ("2. 材料预处理", "有配对直接用\n缺 TeX 先跑规则\n编译检验是否可用"),
        ("3. 聚类冻结快照", "并查集按内容聚合\n按簇切分防泄漏\ntrain / dev / holdout"),
        ("4. 独立进程微调", "申请 GPU 串行锁\n只用 train 训 LoRA\n生成抽检预测文件"),
        ("5. 教师抽检 5 条", "对比原答案与预测\n确认通过放行\n疑似缺陷进待决策"),
    ]
    w, gap = 0.165, 0.03
    x0, y, h = 0.028, 0.56, 0.24
    centers = []
    for i, (t, s) in enumerate(steps):
        x = x0 + i * (w + gap)
        edge = ACCENT if i in (0, 2, 3) else BOX_EDGE
        centers.append(box(ax, x, y, w, h, t, s, edge=edge, title_size=10, sub_size=8))
    for a, b in zip(centers, centers[1:], strict=False):
        arrow(ax, (a[0] + w / 2 + 0.004, y + h / 2), (b[0] - w / 2 - 0.004, y + h / 2), color=ACCENT)

    # 分流框：待决策 & 批注工作台
    box(
        ax,
        0.16,
        0.24,
        0.31,
        0.18,
        "「待决策」人工拍板",
        "未编过的材料 + 教师拿不准的抽检样本\n左右并排对照原答案 vs 模型产物",
        edge=WARN,
        face="#1f1b13",
        title_size=10.5,
        sub_size=8.3,
    )
    box(
        ax,
        0.53,
        0.24,
        0.31,
        0.18,
        "「批注工作台」精细标缺陷",
        "左看原稿 · 右看 PDF 或生成 TeX 源码\n框选位置或划词写说明 → 改好材料开下一轮",
        edge=ACCENT2,
        face=INNER_FACE,
        title_size=10.5,
        sub_size=8.3,
    )

    arrow(ax, (centers[1][0], y), (0.28, 0.425), "不通过材料", color=WARN, dashed=True, lx=-0.04, ly=0.01)
    arrow(ax, (centers[4][0], y), (0.36, 0.425), "疑似缺陷", color=WARN, dashed=True, lx=0.06, ly=0.01)
    arrow(ax, (0.472, 0.33), (0.526, 0.33), "点开对照标注", color=ACCENT2, ly=0.025)

    # 回流到下一轮（文字落在底部水平返回线正中，远离卡片）
    ax.plot([0.685, 0.685], [0.24, 0.125], color=ACCENT, linewidth=1.35, zorder=1)
    ax.plot([0.685, 0.11], [0.125, 0.125], color=ACCENT, linewidth=1.35, zorder=1)
    arrow(ax, (0.11, 0.125), (0.11, 0.555), "", color=ACCENT)
    ax.text(
        0.40,
        0.125,
        "补齐材料后从当前累计样本重新训练",
        ha="center",
        va="center",
        color=ACCENT,
        fontsize=8.8,
        parse_math=False,
        zorder=4,
        bbox=dict(boxstyle="round,pad=0.22", fc=BG, ec="none", alpha=0.95),
    )

    ax.text(
        0.5,
        0.04,
        "关键保证：每轮默认从基座模型出发重新训练，防止轮次叠加遗忘；未审核通过的材料不会污染训练集",
        ha="center",
        va="center",
        color=MUTED,
        fontsize=9.2,
    )
    return save(fig, "02-一键训练轮次流.png")


# ==========================================================================
# 图 3：LaTeX 转换、表格兼容与 Windows 隔离沙箱
# ==========================================================================
def diagram_latex_pipeline() -> Path:
    fig, ax = new_fig(6.2)
    ax.text(0.5, 0.955, "Markdown → LaTeX 转换、表格兼容与隔离编译", ha="center", va="center", color=TEXT, fontsize=16, weight="bold")

    # 顶层主线 5 步
    top = [
        ("Markdown 原文", "稳定 block_id 分块\n公式/代码/表格不劈断"),
        ("四种转换模式", "rule_only · pandoc\ntool_assisted · teacher"),
        ("组装与模板", "表格显示公式转 \\displaystyle\ncalc + LTcaptype 兼容"),
        ("OS 级编译沙箱", "Windows AppContainer\n+ subst + -no-shell-escape"),
        ("四层检查 & 输出", "工程/内容/版面/偏好\n保留 .tex / PDF / .log"),
    ]
    w, gap = 0.165, 0.03
    x0, y, h = 0.028, 0.64, 0.21
    centers = []
    for i, (t, s) in enumerate(top):
        x = x0 + i * (w + gap)
        edge = DANGER if i == 3 else (ACCENT if i in (0, 4) else BOX_EDGE)
        centers.append(box(ax, x, y, w, h, t, s, edge=edge, title_size=9.8, sub_size=8))
    for a, b in zip(centers, centers[1:], strict=False):
        arrow(ax, (a[0] + w / 2 + 0.004, y + h / 2), (b[0] - w / 2 - 0.004, y + h / 2), color=ACCENT)

    # 下方拆解：为什么表格与 Windows 沙箱不会再莫名崩溃
    box(
        ax,
        0.03,
        0.16,
        0.44,
        0.34,
        "两类高频表格问题处理（assembler + pandoc_base）",
        "1. 内联优先顺序：先剥离行内代码，再提取公式与图片，最后转粗斜体\n"
        "   （防止代码里的 $HOME 或 * 被当成数学/强调标记）\n"
        "2. 表格公式降级：表格单元内 $$...$$ / \\[...\\] → $\\displaystyle ...$\n"
        "   同时将公式内裸 & 转义为 \\&，杜绝 Missing $ inserted\n"
        "3. Pandoc 兼容：内置模板默认加载 calc 支持比例列宽；\n"
        "   通过 kpsewhich 检测新版 longtable.sty，把 \\LTcaptype{none} 改为空值",
        edge=ACCENT2,
        face=INNER_FACE,
        title_size=10.5,
        sub_size=8.2,
    )
    box(
        ax,
        0.53,
        0.16,
        0.44,
        0.34,
        "Windows 隔离沙箱（win_sandbox.py）与失败回传",
        "1. 每次编译新建临时 AppContainer，默认无权读写用户桌面/文档/仓库\n"
        "2. 用 godfatherTexToolchain SID 仅对 TeX 工具链根目录授只读权限 (RX)\n"
        "3. 用 subst 映射工作目录与工具链到空闲盘符，避开 Kpathsea 越级枚举\n"
        "4. JobObject 绑定超强杀进程树；初始化失败直接 fail-closed 报错\n"
        "5. 只要编译或四层检查判定 fail：队列同步标为 failed，\n"
        "   但完整保留 .tex 与 .log 产物，可在队列/工作台直接点击诊断",
        edge=DANGER,
        face="#1e1517",
        title_size=10.5,
        sub_size=8.2,
    )

    arrow(ax, (centers[2][0], y), (0.25, 0.505), color=ACCENT2, dashed=True)
    arrow(ax, (centers[3][0], y), (0.75, 0.505), color=DANGER, dashed=True)

    return save(fig, "03-LaTeX转换与安全沙箱.png")


# ==========================================================================
# 图 4：高级训练、导出、配对评测与版本发布
# ==========================================================================
def diagram_training_export() -> Path:
    fig, ax = new_fig(5.4)
    ax.text(0.5, 0.945, "高级训练、GGUF 导出、同批配对评测与安全发布", ha="center", va="center", color=TEXT, fontsize=15.5, weight="bold")

    stages = [
        ("冻结快照", "SHA-256 校验\n只读 train 集"),
        ("严格预检", "依赖/基座/4bit\n缺一即拒跑"),
        ("独立训练", "截断 Prompt 头\n答案补 EOS"),
        ("合并与量化", "merge_lora\n→ GGUF q4_k_m"),
        ("注册 Ollama", "模板防字面量\n/api/show 回读"),
        ("配对评测", "dev / holdout\n同输入固定种子"),
        ("激活 / 回滚", "校验门槛拦截\n沿历史链回退"),
    ]
    n = len(stages)
    w, gap = 0.11, 0.03
    x0, y, h = 0.025, 0.56, 0.21
    centers = []
    for i, (t, s) in enumerate(stages):
        x = x0 + i * (w + gap)
        edge = ACCENT if i in (0, n - 1) else BOX_EDGE
        centers.append(box(ax, x, y, w, h, t, s, edge=edge, title_size=9.5, sub_size=7.6))
    for a, b in zip(centers, centers[1:], strict=False):
        arrow(ax, (a[0] + w / 2 + 0.003, y + h / 2), (b[0] - w / 2 - 0.003, y + h / 2), color=ACCENT)

    box(
        ax,
        0.18,
        0.31,
        0.64,
        0.11,
        "GPU 全局资源锁（resource_locks）：训练 / 合并导出 / 评测串行抢锁",
        "避免 8GB 消费级显卡同时启动训练与 Ollama 推理导致爆显存；支持心跳续租防过期误抢",
        edge=WARN,
        face="#1f1b13",
        title_size=10.5,
        sub_size=8.6,
    )
    for c in centers[2:6]:
        arrow(ax, (c[0], y), (c[0], 0.425), color=WARN, dashed=True)

    notes = [
        "· 禁止拿 train 划分跑评测，所有比率分母必须包含调用失败样本（不允许“删失败凑满分”）",
        "· 「取消」用进程树强杀防止僵尸进程占卡；「重启」明确按“从头重训”执行而不伪造续训语义",
        "· 导出失败不篡改原训练的 succeeded 记录，补全 llama.cpp 路径后可直接重新导出",
    ]
    for idx, line in enumerate(notes):
        ax.text(0.5, 0.19 - idx * 0.058, line, ha="center", va="center", color=MUTED, fontsize=9.3, parse_math=False)

    return save(fig, "04-训练导出与评测.png")


def main() -> int:
    print("生成最新版架构与流程配图：")
    if OUT.exists():
        for stale in OUT.glob("*.png"):
            stale.unlink()
    diagram_architecture()
    diagram_round_loop()
    diagram_latex_pipeline()
    diagram_training_export()
    print("全部完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
