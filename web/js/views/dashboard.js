import { api, cachedProjectData } from "../api.js";
import { confirmDialog, empty, fmtTime, h, modal, pill, showError, toast } from "../ui.js";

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
    return h("div", { class: "stack-lg", "data-testid": "view-dashboard" },
      h("div", { class: "page-head" }, h("h1", {}, "训练")),
      h("section", { class: "card stack" }, h("h2", {}, "开始第一次微调"),
        h("p", { class: "muted" }, "先创建项目，再导入训练材料。"),
        h("div", { class: "row" }, h("button", {
          type: "button", class: "btn primary", onClick: () => document.getElementById("btn-new-project").click(),
        }, "新建项目"))));
  }

  const project = state.projects.find((item) => item.id === projectId);
  const modelPath = h("input", { type: "text", placeholder: "例如 D:\\models\\Qwen2.5-1.5B-Instruct", autocomplete: "off" });
  const useTeacher = h("input", { type: "checkbox", checked: true });
  const gpu = h("select", {}, h("option", { value: "cuda" }, "NVIDIA GPU · 4bit"), h("option", { value: "cpu" }, "CPU · LoRA"));
  const seqLength = h("input", { type: "number", value: "2048", min: "128", max: "32768" });
  const start = h("button", { type: "button", class: "btn primary" }, "开始训练");
  const smoke = h("button", { type: "button", class: "btn" }, "试跑 3 步");
  const history = h("div", { class: "stack", "aria-live": "polite" });
  const formError = h("div", { role: "status" });
  let busy = false;
  let rows = [];
  let loaded = false;
  let signature = "";
  let inFlight = false;
  let timer;
  let destroyed = false;

  function syncButtons() {
    const blocked = busy || rows.some((row) => row.type === "training.round" && ACTIVE.includes(row.status));
    start.disabled = smoke.disabled = blocked;
  }

  async function submit(mode) {
    if (busy) return;
    if (!modelPath.value.trim()) {
      modelPath.focus();
      formError.textContent = "请填写基座目录。";
      return;
    }
    formError.textContent = "";
    busy = true;
    syncButtons();
    try {
      await api.startRound(projectId, {
        base_model: modelPath.value.trim(), mode, review: useTeacher.checked,
        device: gpu.value, load_in_4bit: gpu.value === "cuda", max_seq_length: Number(seqLength.value),
      });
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
    if (inFlight || destroyed) return;
    inFlight = true;
    try {
      const nextRows = await api.rounds(projectId);
      if (!destroyed) showRounds(nextRows);
    } catch (error) {
      if (!loaded && !destroyed) history.replaceChildren(h("p", { class: "notice danger" }, error.message));
    } finally {
      inFlight = false;
    }
  }

  function showRounds(nextRows) {
    rows = nextRows;
    if (!loaded && !modelPath.value) modelPath.value = rows.find((row) => row.base_model)?.base_model || "";
    loaded = true;
    syncButtons();
    const next = JSON.stringify(rows);
    if (next === signature) return;
    signature = next;
    const open = new Set([...history.querySelectorAll("details[open]")].map((node) => node.dataset.roundMaterials));
    history.replaceChildren(...(rows.length
      ? rows.map((row) => roundCard(row, open.has(row.id)))
      : [empty("训练提交后，材料处理、模型训练和教师审核的进度会显示在这里。")]));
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
    const items = result.materials || [];
    return h("article", { class: "subcard stack", "data-testid": "round-card" },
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
      row.error ? h("p", { class: "notice danger" }, row.error) : null,
      result.counts ? h("p", { class: "muted" },
        "训练 " + result.counts.train + " 条 · 开发 " + result.counts.dev + " 条 · 留出 " + result.counts.holdout + " 条") : null,
      items.length ? h("details", { open: expanded, dataset: { roundMaterials: row.id } },
        h("summary", {}, "查看材料处理进度（" + items.length + "）"),
        h("ul", { class: "round-materials" }, items.map((item) => h("li", {},
          h("strong", {}, item.name), " · " + (item.status === "ready" ? "已准备 " + item.samples + " 条" : item.detail || "等待材料"),
          item.question_id ? h("a", { href: "#/inbox?question=" + encodeURIComponent(item.question_id) }, "查看待决策") : null)))) : null,
      feedback ? h("div", { class: "stack" },
        feedback.status === "complete" || feedback.status === "partial"
          ? h("div", { class: "row" }, "教师已处理 " + feedback.passed + " 项，待人工 " + feedback.needs_review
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
      !running && row.status === "succeeded" && result.training
        ? h("a", { href: "#/training", class: "muted" }, "查看适配器、导出与评测") : null);
  }

  start.onclick = () => submit("train");
  smoke.onclick = () => submit("smoke");
  root.append(
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "训练"), h("p", {}, project?.name || "")),
      h("div", { class: "row" }, h("a", { class: "btn", href: "#/materials" }, "导入或追加材料"),
        h("button", { type: "button", class: "btn ghost sm", "data-testid": "dash-pairing-btn",
          onClick: () => openPairing(projectId) }, "设备配对"))),
    h("section", { class: "card stack" }, h("h2", {}, "开始一轮训练"),
      h("label", { class: "stack" }, h("strong", {}, "基座模型目录"), modelPath),
      h("label", { class: "row" }, useTeacher, "训练后请教师审核最多 5 条训练样本"),
      h("details", {}, h("summary", {}, "训练设置"),
        h("div", { class: "grid cols-2" }, h("label", { class: "stack" }, "计算设备", gpu),
          h("label", { class: "stack" }, "最大序列长度", seqLength)),
        h("a", { href: "#/models" }, "设置教师模型")),
      h("div", { class: "row" }, start, smoke),
      formError),
    h("section", { class: "card stack" }, h("h2", {}, "训练进度"), history)
  );
  root.refresh = refresh;
  function onEvent(event) {
    if (event.detail?.project_id !== projectId || !event.detail.job_id) return;
    clearTimeout(timer);
    timer = setTimeout(refresh, 250);
  }
  window.addEventListener("gf:event", onEvent);
  const poller = setInterval(() => { if (!loaded || rows.some((row) => ACTIVE.includes(row.status))) refresh(); }, 2500);
  window.addEventListener("gf:teardown", () => {
    destroyed = true;
    clearTimeout(timer);
    clearInterval(poller);
    window.removeEventListener("gf:event", onEvent);
  }, { once: true });
  const cached = cachedProjectData(projectId, "rounds");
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
