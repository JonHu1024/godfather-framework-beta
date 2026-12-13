import { api, cachedProjectData } from "../api.js";
import { importState } from "../imports.js";
import { confirmDialog, fmtTime, h, modal, pill, showError, toast } from "../ui.js";

const drafts = new Map();
const PHASES = { prepare: "整理材料", generate: "整理材料", train: "模型训练", teacher_review: "教师审核" };
const STATUS = {
  queued: "排队中", running: "进行中", succeeded: "已完成", failed: "失败",
  cancelled: "已取消", paused_resource: "等待显存", paused_budget: "等待预算", waiting_user: "等待决策",
};
const ACTIVE = ["queued", "running", "paused_resource", "paused_budget", "waiting_user"];

export function render(state) {
  const root = h("div", { class: "stack-lg", "data-testid": "view-dashboard" });
  const projectId = state.currentProjectId;
  if (!projectId) {
    root.append(h("section", { class: "welcome" },
      h("div", { class: "stack-lg" }, h("h1", {}, "开始第一次微调"),
        h("p", {}, "用自己的材料训练本地模型。支持通用问答、分类、抽取和 Markdown 转 LaTeX。"),
        h("div", { class: "row" }, h("button", {
          type: "button", class: "btn primary", onClick: () => document.getElementById("btn-new-project").click(),
        }, "新建项目"), h("a", { class: "btn", href: "#/guide" }, "使用说明")))),
    h("ol", { class: "journey" }, [
      ["导入材料", "准备带答案的语料，或上传同名的 Markdown 和 TeX。"],
      ["试跑与训练", "选择本地基座模型，先试跑 3 步检查环境，再正式训练。"],
      ["核对结果", "教师抽查训练样本。需要你确认的案例会出现在「待决策」。"],
    ].map(([title, detail], i) => h("li", {}, h("span", {}, i + 1), h("h2", {}, title), h("p", {}, detail)))));
    return root;
  }

  const project = state.projects.find((item) => item.id === projectId);
  const isLatex = project?.taskpack === "markdown_to_latex";
  const modelPath = h("input", { type: "text", placeholder: "例如 D:\\models\\Qwen2.5-1.5B-Instruct", autocomplete: "off" });
  const useTeacher = h("input", { type: "checkbox", checked: true });
  const gpu = h("select", {}, h("option", { value: "cuda" }, "NVIDIA GPU · 4bit"), h("option", { value: "cpu" }, "CPU · LoRA"));
  const seqLength = h("input", { type: "number", value: "2048", min: "128", max: "32768" });
  const summary = h("div", { class: "training-materials", "data-testid": "training-materials" });
  const settings = h("details", { class: "training-options" },
    h("summary", {}, "训练设置"),
    h("div", { class: "grid cols-2" }, h("label", { class: "stack" }, "最大序列长度", seqLength),
      h("p", { class: "muted" }, "输入和答案共享此长度。若答案无法完整放入，本轮会跳过该样本。")));
  const start = h("button", { type: "button", class: "btn primary" }, "开始训练");
  const smoke = h("button", { type: "button", class: "btn" }, "试跑 3 步");
  const history = h("div", { class: "stack", "aria-live": "polite" });
  const historySection = h("section", { class: "stack", hidden: true }, h("h2", {}, "训练进度"), history);
  const formError = h("div", { role: "alert", class: "training-error" });
  const networkError = h("div", { role: "status", class: "training-error" });
  let materials;
  let initialized = false;
  let busy = false;
  let rows = [];
  let loaded = false;
  let signature = "";
  let inFlight = false;
  let refreshPending = false;
  let timer;
  let destroyed = false;

  function remember() {
    drafts.set(projectId, {
      base_model: modelPath.value, device: gpu.value, max_seq_length: seqLength.value, review: useTeacher.checked,
    });
  }
  for (const control of [modelPath, gpu, seqLength, useTeacher]) control.addEventListener("input", remember);

  function syncButtons() {
    const active = rows.some((row) => row.type === "training.round" && ACTIVE.includes(row.status));
    const importing = importState(projectId)?.active;
    const available = materials?.sources || materials?.accepted;
    start.disabled = smoke.disabled = busy || active || importing || !loaded || !available;
  }

  function showMaterials() {
    const batch = importState(projectId);
    const { sources = 0, paired = 0, accepted = 0 } = materials || {};
    const available = sources || accepted;
    const title = batch?.active ? "正在导入 " + batch.done + " / " + batch.total
      : sources ? sources + " 份训练材料" + (isLatex ? " · " + paired + " 份已配对" : "")
        : accepted ? accepted + " 条已接纳样本" : "先导入训练材料";
    const hint = batch?.active ? "当前批次导入完成后就可以开始训练。"
      : !available ? (isLatex ? "同名的 Markdown 和 TeX 会自动配对。" : "上传带答案的 JSONL、CSV 或 Markdown。")
        : isLatex && paired < sources ? "未配对的 " + (sources - paired) + " 份将尝试自动转换，检查失败时交给你确认。"
          : "本轮将从基座模型开始，使用当前项目中可用的训练样本。";
    summary.replaceChildren(h("div", {}, h("strong", {}, title), h("p", {}, hint)),
      h("a", { class: "btn" + (available || batch?.active ? "" : " primary"), href: "#/materials" },
        batch?.active ? "查看导入" : available ? "追加材料" : "导入材料"));
    syncButtons();
  }

  async function submit(mode) {
    if (start.disabled) return;
    if (!seqLength.value || !seqLength.checkValidity()) {
      settings.open = true;
      seqLength.focus();
      formError.textContent = "最大序列长度需为 128 到 32768 之间的整数。";
      return;
    }
    if (!modelPath.value.trim()) {
      modelPath.focus();
      formError.textContent = "请填写基座目录。";
      return;
    }
    remember();
    formError.textContent = "";
    busy = true;
    syncButtons();
    try {
      await api.startRound(projectId, {
        base_model: modelPath.value.trim(), mode, review: useTeacher.checked,
        device: gpu.value, load_in_4bit: gpu.value === "cuda", max_seq_length: Number(seqLength.value),
      });
      loaded = false;
      toast("已提交训练，本页会更新进度", "ok");
      await refresh();
      window.dispatchEvent(new CustomEvent("gf:counts"));
    } catch (error) {
      formError.textContent = error.message;
    } finally {
      busy = false;
      syncButtons();
    }
  }

  async function refresh() {
    if (destroyed) return;
    if (inFlight) { refreshPending = true; return; }
    inFlight = true;
    try {
      const overview = await api.roundOverview(projectId);
      if (!destroyed) {
        networkError.textContent = "";
        showRounds(overview);
      }
    } catch (error) {
      if (!destroyed) networkError.textContent = "进度更新失败，正在重试。" + error.message;
    } finally {
      inFlight = false;
      if (refreshPending) { refreshPending = false; refresh(); }
    }
  }

  function showRounds(overview) {
    rows = overview.rounds;
    if (!initialized) {
      const previous = drafts.get(projectId) || rows.find((row) => row.base_model);
      if (previous) {
        modelPath.value = previous.base_model;
        gpu.value = previous.device === "cpu" ? "cpu" : "cuda";
        seqLength.value = previous.max_seq_length ?? 2048;
        useTeacher.checked = Boolean(previous.review ?? true);
      }
      initialized = true;
    }
    loaded = true;
    if (JSON.stringify(materials) !== JSON.stringify(overview.materials)) {
      materials = overview.materials;
      showMaterials();
    } else syncButtons();
    const next = JSON.stringify(rows);
    if (next === signature) return;
    signature = next;
    const open = new Set([...history.querySelectorAll("details[open]")].map((node) => node.dataset.roundMaterials));
    historySection.hidden = !rows.length;
    history.replaceChildren(...rows.map((row) => roundCard(row, open.has(row.id))));
  }

  function materialDetails(row, expanded) {
    if (!row.material_count) return null;
    const body = h("ul", { class: "round-materials" });
    const details = h("details", { open: expanded, dataset: { roundMaterials: row.id } },
      h("summary", {}, "材料处理明细（" + row.material_count + "）"), body);
    details.ontoggle = async () => {
      if (!details.open || body.hasChildNodes()) return;
      body.append(h("li", {}, "正在读取材料明细…"));
      try {
        const job = await api.jobDetail(row.id);
        body.replaceChildren(...(job.result?.materials || []).map((item) => h("li", {},
          h("strong", {}, item.name), " · " + (item.status === "ready" ? "已准备 " + item.samples + " 条" : item.detail || "需检查材料"),
          item.question_id ? h("a", { href: "#/inbox?question=" + encodeURIComponent(item.question_id) }, "查看待决策") : null)));
      } catch (error) {
        body.replaceChildren(h("li", {}, error.message));
      }
    };
    return details;
  }

  function trainingMetrics(metrics) {
    if (!metrics?.global_step) return null;
    const notes = [];
    if (metrics.truncated_samples) notes.push(metrics.truncated_samples + " 条输入裁掉了开头");
    if (metrics.dropped_oversized_answer_samples) notes.push(metrics.dropped_oversized_answer_samples + " 条答案过长，已跳过");
    if (metrics.dropped_empty_answer_samples) notes.push(metrics.dropped_empty_answer_samples + " 条空样本已跳过");
    const fields = [
      ["有效样本", metrics.samples], ["训练步数", metrics.global_step],
      ["训练损失", Number.isFinite(metrics.train_loss) ? metrics.train_loss.toFixed(4) : null],
      ["训练用时", Number.isFinite(metrics.duration_seconds) ? metrics.duration_seconds + " 秒" : null],
    ];
    return h("div", { class: "stack" },
      h("dl", { class: "training-metrics" }, fields.filter(([, value]) => value != null)
        .map(([label, value]) => h("div", {}, h("dt", {}, label), h("dd", {}, value)))),
      notes.length ? h("p", { class: "import-issues" }, notes.join("。") + "。请检查材料或调整最大序列长度。") : null);
  }

  function roundError(error) {
    if (!error) return null;
    const message = error.replace(/^(?:(?:PermanentJobError|RuntimeError|TrainingFailed|ValueError):\s*)+/, "")
      .split("（退出码 ")[0].trim();
    return h("div", { class: "notice danger" }, message || error,
      message && message !== error ? h("details", {}, h("summary", {}, "查看错误详情"), error) : null);
  }

  function roundCard(row, expanded) {
    const running = ACTIVE.includes(row.status);
    const result = row.result || {};
    const feedback = row.type === "training.feedback" ? result : result.feedback;
    const progress = row.progress_total > 0 ? h("progress", {
      value: Math.min(row.progress_done || 0, row.progress_total), max: row.progress_total,
      "aria-label": PHASES[row.stage] || "进度",
    }) : null;
    const title = row.type === "training.feedback" ? "教师反馈" : row.mode === "smoke" ? "三步试跑" : "训练";
    return h("article", { class: "card stack round-card", "data-testid": "round-card" },
      h("div", { class: "row-between" },
        h("div", { class: "row" }, h("strong", {}, title), pill(STATUS[row.status] || row.status,
          row.status === "failed" ? "danger" : row.status === "succeeded" ? "ok" : "accent"),
        h("span", { class: "muted" }, fmtTime(row.created_at))),
        running ? h("button", {
          type: "button", class: "btn sm", onClick: async () => {
            if (!await confirmDialog("取消这项任务？已保存的产物会保留。")) return;
            try { await api.cancelRound(projectId, row.id); await refresh(); }
            catch (error) { showError(error); }
          },
        }, "取消") : null),
      running && row.stage ? h("div", { class: "row" }, PHASES[row.stage] || "后台处理中", progress,
        row.progress_total ? String(row.progress_done || 0) + " / " + String(row.progress_total) : null) : null,
      row.status.startsWith("paused_") ? h("button", {
        class: "btn sm", type: "button", onClick: async () => {
          try { await api.resumeJob(row.id); await refresh(); } catch (error) { showError(error); }
        },
      }, "继续任务") : null,
      roundError(row.error),
      trainingMetrics(result.training?.metrics),
      result.counts ? h("p", { class: "muted" },
        "数据划分 · 训练 " + result.counts.train + " 条 · 开发 " + result.counts.dev + " 条 · 留出 " + result.counts.holdout + " 条") : null,
      materialDetails(row, expanded),
      feedback ? h("div", { class: "stack" },
        feedback.status === "complete" || feedback.status === "partial"
          ? h("div", { class: "row" },
            (feedback.reference_matches ? "与参考答案一致 " + feedback.reference_matches + " 项，" : "")
            + "教师通过 " + (feedback.passed - (feedback.reference_matches || 0)) + " 项，待人工 " + feedback.needs_review
            + " 项" + (feedback.unavailable ? "，未完成 " + feedback.unavailable + " 项" : ""),
          feedback.needs_review ? h("a", { href: "#/inbox" }, "查看待决策") : null)
          : null,
        feedback.detail ? h("p", { class: "muted" }, feedback.detail) : null,
        feedback.status === "partial" ? h("div", { class: "row" },
          h("a", { href: "#/models" }, "教师设置"),
          h("button", { type: "button", class: "btn sm", onClick: async (event) => {
            const button = event.currentTarget;
            button.disabled = true;
            try { await api.retryFeedback(projectId, row.run_id); await refresh(); }
            catch (error) { showError(error); }
            finally { button.disabled = false; }
          } }, "重试教师审核")) : null) : null,
      !running && result.training?.status === "succeeded"
        ? h("a", { href: "#/training", class: "muted" }, "查看适配器、导出与评测") : null);
  }

  start.onclick = () => submit("train");
  smoke.onclick = () => submit("smoke");
  root.append(
    h("div", { class: "page-head" }, h("h1", {}, "训练"),
      h("button", { type: "button", class: "btn ghost sm", "data-testid": "dash-pairing-btn",
        onClick: () => openPairing(projectId) }, "设备配对")),
    networkError, summary,
    h("section", { class: "card training-form" },
      h("div", { class: "training-fields" },
        h("label", { class: "stack" }, h("strong", {}, "基座模型目录"), modelPath),
        h("label", { class: "stack" }, h("strong", {}, "计算设备"), gpu)),
      h("p", { class: "muted" }, "选择本机包含 config.json 和 .safetensors 权重的文件夹。"),
      h("div", { class: "row-between" },
        h("label", { class: "row" }, useTeacher, "训练后交给教师抽查最多 5 条训练样本"),
        h("a", { href: "#/models" }, "教师设置")),
      settings, formError,
      h("div", { class: "training-submit row" }, start, smoke,
        h("span", { class: "muted" }, "首次建议试跑，确认环境和显存可用。"))),
    historySection
  );
  syncButtons();
  function onImport(event) {
    if (event.detail.projectId !== projectId) return;
    showMaterials();
    if (!importState(projectId).active) refresh();
  }
  window.addEventListener("gf:import", onImport);
  root.refresh = refresh;
  function onEvent(event) {
    if (event.detail?.project_id !== projectId || !event.detail.job_id) return;
    clearTimeout(timer);
    timer = setTimeout(refresh, 250);
  }
  window.addEventListener("gf:event", onEvent);
  const poller = setInterval(() => { if (!loaded || networkError.textContent || rows.some((row) => ACTIVE.includes(row.status))) refresh(); }, 2500);
  window.addEventListener("gf:teardown", () => {
    destroyed = true;
    clearTimeout(timer);
    clearInterval(poller);
    window.removeEventListener("gf:import", onImport);
    window.removeEventListener("gf:event", onEvent);
  }, { once: true });
  const cached = cachedProjectData(projectId, "rounds/overview");
  if (cached) showRounds(cached);
  refresh();
  return root;
}

async function openPairing(projectId) {
  try {
    const info = await api.pairingInfo(projectId);
    modal({
      title: "局域网设备配对",
      body: info.required ? h("div", { class: "stack" },
        h("strong", { class: "mono" }, info.code || "—"),
        h("p", {}, "在另一台设备打开工作台并输入配对码。"),
        h("button", { type: "button", class: "btn sm", onClick: async (event) => {
          const button = event.currentTarget;
          button.disabled = true;
          try {
            const next = await api.rotatePairing(projectId);
            button.parentElement.querySelector("strong").textContent = next.code || "—";
          } catch (error) { showError(error); }
          finally { button.disabled = false; }
        } }, "轮换配对码并退出旧设备")) : h("p", {}, "使用 godfather serve --lan 启动后可进行配对。"),
      okText: "关闭",
    });
  } catch (error) {
    showError(error);
  }
}
