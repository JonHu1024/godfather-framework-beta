// 前端入口：路由、项目切换、Cordis 任务包元数据、SSE 实时连接与全局作业跟踪
import { api, pairingHeader } from "./api.js";
import { refreshPairing } from "./pairing.js";
import { applySidebarCollapsed, applyTheme, currentProject, setCurrentProject, state } from "./state.js";
import { clear, h, modal, showError, toast } from "./ui.js";
import { render as renderDashboard } from "./views/dashboard.js";
import { render as renderMaterials } from "./views/materials.js";
import { render as renderInbox } from "./views/inbox.js";
import { render as renderWorkbench } from "./views/workbench.js";
import { render as renderGuide } from "./views/guide.js";

const lazy = (load) => async (state) => (await load()).render(state);
const ROUTES = {
  dashboard: renderDashboard,
  materials: renderMaterials,
  inbox: renderInbox,
  workbench: renderWorkbench,
  datasets: lazy(() => import("./views/datasets.js")),
  policy: lazy(() => import("./views/policy.js")),
  training: lazy(() => import("./views/training.js")),
  models: lazy(() => import("./views/models_access.js")),
  plugins: lazy(() => import("./views/plugins.js")),
  guide: renderGuide,
  queue: lazy(() => import("./views/queue.js")),
};
const PAGE_NAMES = {
  dashboard: "训练", materials: "材料", inbox: "待决策",
  datasets: "训练数据版本", policy: "转换规则", training: "模型与评测", models: "模型接入",
  plugins: "插件管理", guide: "使用说明", queue: "后台任务", workbench: "批注工作台",
};

let eventSource = null;
let renderToken = 0;
let refreshTimer = null;

let mountedView = null;
let mountedKey = "";

function currentRoute() {
  const hash = (location.hash || "#/dashboard").replace(/^#\/?/, "");
  const name = hash.split("?")[0] || "dashboard";
  if (name === "documents") return "materials";
  if (name === "review") return "workbench";
  return Object.hasOwn(ROUTES, name) ? name : "dashboard";
}

function setActiveNav(route) {
  document.querySelectorAll("#sidenav [data-nav]").forEach((link) => {
    link.classList.toggle("active", link.dataset.nav === route);
  });
}

function setDrawerOpen(open) {
  const nav = document.getElementById("sidenav");
  const backdrop = document.getElementById("nav-backdrop");
  if (!nav || !backdrop) return;
  nav.classList.toggle("open", open);
  backdrop.classList.toggle("hidden", !open);
}

function updateBadges() {
  const jobsEl = document.getElementById("badge-jobs");
  const annEl = document.getElementById("badge-ann");
  const inboxEl = document.getElementById("badge-inbox");
  const pill = document.getElementById("btn-active-jobs-pill");
  const setBadge = (el, n) => {
    if (!el) return;
    const count = Number(n || 0);
    el.textContent = String(count);
    el.classList.toggle("hidden", count <= 0);
  };
  setBadge(jobsEl, state.navCounts.jobs);
  setBadge(annEl, state.navCounts.annotations);
  setBadge(inboxEl, state.navCounts.inbox);
  if (pill) {
    const running = Number(state.navCounts.jobs || 0);
    pill.textContent = running > 0 ? `运行中任务 ${running}` : "无运行任务";
    pill.classList.toggle("hidden", running <= 0);
    pill.classList.toggle("pill-accent", running > 0);
  }
}

async function refreshGlobalCounts() {
  if (!state.currentProjectId) {
    state.navCounts = { jobs: 0, annotations: 0, inbox: 0 };
    updateBadges();
    return;
  }
  const projectId = state.currentProjectId;
  try {
    const counts = await api.activityCounts(projectId);
    if (state.currentProjectId !== projectId) return;
    state.navCounts = counts;
    updateBadges();
  } catch {
    // 后台角标刷新不干扰主界面。
  }
}

function updateProjectBadge() {
  const badge = document.getElementById("project-taskpack-badge");
  if (!badge) return;
  const proj = currentProject();
  if (!proj) {
    badge.textContent = "未选择项目";
    badge.className = "pill pill-muted";
    return;
  }
  const spec = state.taskpacks.find((t) => t.id === proj.taskpack);
  badge.textContent = spec ? spec.name : proj.taskpack || "markdown_to_latex";
  badge.className = "pill pill-accent";
}

async function loadMetadata() {
  const [taskpacks, list] = await Promise.all([api.taskpacks().catch(() => null), api.projects()]);
  state.taskpacks = taskpacks?.taskpacks || [];
  state.defaultTaskpack = taskpacks?.default || "markdown_to_latex";
  state.projects = list;
  const select = document.getElementById("project-select");
  clear(select);
  if (!list.length) {
    select.append(h("option", { value: "" }, "暂无项目（点击右侧新建）"));
    setCurrentProject("");
  } else {
    const exists = list.some((p) => p.id === state.currentProjectId);
    if (!exists) setCurrentProject(list[0].id);
    for (const p of list) {
      select.append(
        h(
          "option",
          { value: p.id, selected: p.id === state.currentProjectId },
          p.name
        )
      );
    }
  }
  state.loaded = true;
  updateProjectBadge();
  refreshPairing();
}

async function renderCurrent() {
  const token = ++renderToken;
  const route = currentRoute();
  const key = [state.currentProjectId, route, location.hash.split("?")[1] || ""].join(":");
  setActiveNav(route);
  setDrawerOpen(false);
  const main = document.getElementById("main");
  if (key === mountedKey && mountedView?.refresh) {
    await mountedView.refresh();
    return;
  }
  window.dispatchEvent(new CustomEvent("gf:teardown"));
  const changingPage = key !== mountedKey;
  mountedKey = key;
  mountedView = null;
  try {
    const view = ROUTES[route](state);
    if (typeof view?.then === "function") {
      if (changingPage) clear(main).append(h("div", { class: "page-head" }, h("h1", {}, PAGE_NAMES[route])));
      main.setAttribute("aria-busy", "true");
    }
    const container = typeof view?.then === "function" ? await view : view;
    if (token !== renderToken || !container) return;
    mountedView = container;
    clear(main).append(container);
  } catch (error) {
    if (token !== renderToken) return;
    showError(error);
    main.append(h("div", { class: "alert danger" }, error.message));
  } finally {
    if (token === renderToken) main.removeAttribute("aria-busy");
  }
}

function openNewProjectModal() {
  const nameInput = h("input", {
    placeholder: "例如：高等数学讲义转 TeX，或 客服问答微调",
    style: { width: "100%" },
    "data-testid": "new-project-name",
  });
  const packs = state.taskpacks.length
    ? state.taskpacks
    : [
        {
          id: "markdown_to_latex",
          name: "Markdown → LaTeX",
          description: "面向 Markdown 转 LaTeX 的完整编译、PDF 批注与微调闭环。",
        },
        {
          id: "general_sft",
          name: "通用指令微调（General SFT）",
          description: "支持 JSONL / CSV / Markdown 问答与摘要等任意 SFT 微调。",
        },
      ];
  const taskSelect = h(
    "select",
    { style: { width: "100%" }, "data-testid": "new-project-taskpack" },
    packs.map((t) => h("option", {
      value: t.id,
      selected: t.id === (packs.some((pack) => pack.id === "general_sft") ? "general_sft" : state.defaultTaskpack),
    }, t.id === "general_sft" ? "通用微调（问答、分类、抽取）" : t.name))
  );
  const descBox = h("div", { class: "subcard muted", style: { fontSize: "12.5px" } });
  const syncPackDesc = () => {
    const chosen = packs.find((t) => t.id === taskSelect.value);
    descBox.textContent = chosen ? chosen.description : "";
  };
  taskSelect.addEventListener("change", syncPackDesc);
  syncPackDesc();

  const noteInput = h("textarea", {
    placeholder: "备注（可选，例如训练目标模型规模、格式约束）",
    style: { width: "100%" },
    "data-testid": "new-project-desc",
  });

  modal({
    title: "新建微调项目",
    body: h(
      "div",
      { class: "stack" },
      h("label", { class: "stack" }, h("span", { class: "muted" }, "项目名称 *"), nameInput),
      h("label", { class: "stack" }, h("span", { class: "muted" }, "训练目标"), taskSelect, descBox),
      h("details", {}, h("summary", {}, "添加项目描述"), noteInput)
    ),
    okText: "创建并进入",
    onOk: async () => {
      const name = nameInput.value.trim();
      if (!name) {
        toast("请输入项目名称", "warn");
        return false;
      }
      const created = await api.createProject({
        name,
        taskpack: taskSelect.value,
        description: noteInput.value.trim(),
      });
      await loadMetadata();
      setCurrentProject(created.id);
      document.getElementById("project-select").value = created.id;
      updateProjectBadge();
      toast(`已创建项目「${name}」`, "ok");
      connectEvents();
      if (currentRoute() === "dashboard") await renderCurrent();
      else location.hash = "#/dashboard";
    },
  });
}

async function openPreflightModal() {
  try {
    const data = await api.preflight();
    state.preflight = data;
    const providerCards = (data.providers || []).map((p) =>
      h(
        "div",
        { class: "row-between subcard" },
        h("span", {}, h("strong", {}, p.provider), " ", h("span", { class: "muted" }, p.message || "")),
        h("span", { class: `pill ${p.ok ? "pill-ok" : "pill-warn"}` }, p.ok ? "可用" : "未就绪")
      )
    );
    modal({
      title: "运行环境与健康自检",
      body: h(
        "div",
        { class: "stack" },
        h(
          "div",
          { class: "row-between subcard" },
          h("span", {}, h("strong", {}, "系统平台"), " ", h("span", { class: "muted" }, `${data.platform?.os || "?"} / Python ${data.platform?.python || "?"}`)),
          h("span", { class: "pill pill-accent" }, `默认教师：${data.default_teacher_provider || "ollama"}`)
        ),
        h(
          "div",
          { class: "row-between subcard" },
          h("span", {}, h("strong", {}, `LaTeX (${data.latex?.engine || "xelatex"})`), " ", h("span", { class: "muted" }, data.latex?.version || data.latex?.message || "")),
          h("span", { class: `pill ${data.latex?.ok ? "pill-ok" : "pill-warn"}` }, data.latex?.ok ? "可用" : "不可用")
        ),
        h(
          "div",
          { class: "row-between subcard" },
          h("span", {}, h("strong", {}, "Pandoc"), " ", h("span", { class: "muted" }, data.pandoc?.version || "未检测到（纯规则/教师/SFT模式仍可用）")),
          h("span", { class: `pill ${data.pandoc?.ok ? "pill-ok" : "pill-muted"}` }, data.pandoc?.ok ? "已安装" : "可选")
        ),
        h("div", { class: "stack" }, h("strong", {}, "教师模型提供方状态"), ...providerCards),
        h(
          "div",
          { class: "subcard" },
          h("div", { class: "muted", style: { fontSize: "12px" } }, `已挂载 Cordis 任务包：${(data.taskpacks || []).map((t) => t.id).join("、") || "无"}`),
          data.data_dir ? h("div", { class: "muted mono-wrap", style: { fontSize: "12px", marginTop: "4px" } }, `数据目录：${data.data_dir}`) : null
        )
      ),
      okText: "去模型接入中心",
      onOk: () => {
        location.hash = "#/models";
      },
    });
  } catch (error) {
    showError(error);
  }
}

function connectEvents() {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  const connEl = document.getElementById("conn-status");
  const qs = new URLSearchParams({ project_id: state.currentProjectId || "", live: "true" });
  refreshGlobalCounts();
  const header = pairingHeader();
  const token = header["x-godfather-session"] || header["x-godfather-pairing"] || "";
  if (token) qs.set("session", token);

  eventSource = new EventSource(`/api/events?${qs.toString()}`);
  eventSource.onopen = () => {
    if (connEl) {
      connEl.textContent = "实时已连接";
      connEl.className = "pill pill-ok";
    }
  };
  eventSource.onerror = () => {
    if (connEl) {
      connEl.textContent = "实时重连中…";
      connEl.className = "pill pill-warn";
    }
  };
  eventSource.addEventListener("progress", (ev) => {
    try {
      const payload = JSON.parse(ev.data);
      state.events.unshift(payload);
      if (state.events.length > 150) state.events.length = 150;
      window.dispatchEvent(new CustomEvent("gf:event", { detail: payload }));

      if (["succeeded", "failed", "queued", "cancelled", "paused_budget", "paused_resource", "waiting_user"].includes(payload.stage)) {
        clearTimeout(refreshTimer);
        refreshTimer = setTimeout(() => {
          refreshGlobalCounts();
        }, 250);
      }
    } catch {
      // ignore malformed SSE frame
    }
  });
}

function bindGlobalUi() {
  applyTheme(state.theme);
  applySidebarCollapsed(state.sidebarCollapsed);
  const themeBtn = document.getElementById("btn-theme");
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      applyTheme(state.theme === "dark" ? "light" : "dark");
    });
  }

  document.getElementById("btn-sidebar-collapse")?.addEventListener("click", () => {
    applySidebarCollapsed(!state.sidebarCollapsed);
  });

  document.getElementById("btn-nav-toggle")?.addEventListener("click", () => {
    const isOpen = document.getElementById("sidenav")?.classList.contains("open");
    setDrawerOpen(!isOpen);
  });
  document.getElementById("nav-backdrop")?.addEventListener("click", () => setDrawerOpen(false));
  document.getElementById("modal-close-x")?.addEventListener("click", () => {
    document.getElementById("modal")?.close();
  });

  document.getElementById("project-select").addEventListener("change", (event) => {
    setCurrentProject(event.target.value);
    updateProjectBadge();
    refreshPairing();
    connectEvents();
    renderCurrent();
  });

  document.getElementById("btn-new-project").addEventListener("click", openNewProjectModal);
  document.getElementById("btn-preflight").addEventListener("click", openPreflightModal);
  document.getElementById("btn-active-jobs-pill")?.addEventListener("click", () => {
    location.hash = "#/dashboard";
  });

  window.addEventListener("hashchange", renderCurrent);
  window.addEventListener("gf:counts", refreshGlobalCounts);
  window.addEventListener("gf:refresh", async (ev) => {
    const requestedRoute = ev?.detail?.route;
    if (requestedRoute && requestedRoute !== currentRoute()) {
      location.hash = `#/${requestedRoute}`;
      return;
    }
    await renderCurrent();
  });
  window.addEventListener("gf:auth-denied", () => {
    const connEl = document.getElementById("conn-status");
    if (connEl) {
      connEl.textContent = "等待配对凭证";
      connEl.className = "pill pill-warn";
    }
    refreshPairing();
  });
}

async function init() {
  bindGlobalUi();
  try {
    await loadMetadata();
  } catch (error) {
    showError(error);
  }
  connectEvents();
  await renderCurrent();
}

init();
