import { api, artifactUrl, cachedProjectData } from "../api.js";
import { empty, fmtTime, h, showError, toast } from "../ui.js";

export function render(state) {
  const root = h("div", { class: "stack-lg", "data-testid": "view-inbox" },
    h("div", { class: "page-head" }, h("h1", {}, "待决策")));
  const projectId = state.currentProjectId;
  if (!projectId) {
    root.append(empty("请先创建或选择项目。"));
    return root;
  }
  const list = h("div", { class: "stack" });
  const completed = h("details", { class: "card" }, h("summary", {}, "已处理"));
  const completedList = h("div", { class: "stack" });
  completed.append(completedList);
  completed.hidden = true;
  root.append(list, completed);
  const draft = new Map();
  const previews = new Map();
  const query = new URLSearchParams(location.hash.split("?")[1]);
  let focused = query.get("question");
  let position = 0;
  let lastData = "";
  const isLatex = state.projects.find((project) => project.id === projectId)?.taskpack === "markdown_to_latex";
  let detached = false;
  let version = 0;

  function textPreview(id, label, opened) {
    if (!id) return null;
    const output = h("pre", { class: "artifact-preview" });
    const details = h("details", { open: opened }, h("summary", {}, label), output);
    const load = async () => {
      try {
        if (!previews.has(id)) previews.set(id, api.artifactText(id).catch((error) => { previews.delete(id); throw error; }));
        output.textContent = await previews.get(id);
      } catch (error) {
        output.textContent = error.message;
      }
    };
    details.ontoggle = () => { if (details.open && !output.textContent) load(); };
    if (opened) load();
    return details;
  }

  async function refresh() {
    const token = ++version;
    try {
      const cards = await api.questions(projectId);
      if (detached || token !== version) return;
      showCards(cards);
    } catch (error) {
      if (!detached) showError(error);
    }
  }

  function showCards(cards) {
    const data = JSON.stringify(cards);
    if (lastData === data) return;
    lastData = data;
    const waiting = cards.filter((card) => card.status === "open");
    const resolved = cards.filter((card) => card.status === "answered");
    // 一次只读取当前案例的附件，长列表也不会同时发出数百次文件请求。
    const showCurrent = () => {
      if (!waiting.length) {
        list.replaceChildren(empty("目前没有需要你处理的案例。"));
        return;
      }
      const match = waiting.findIndex((card) => card.id === focused);
      position = match < 0 ? Math.min(position, waiting.length - 1) : match;
      focused = waiting[position].id;
      const move = (next) => { focused = waiting[next].id; showCurrent(); };
      const controls = h("div", { class: "row-between" },
        h("strong", {}, "待决策 " + (position + 1) + " / " + waiting.length),
        h("div", { class: "row" },
          h("button", { type: "button", class: "btn sm", disabled: !position, onClick: () => move(position - 1) }, "上一项"),
          h("button", { type: "button", class: "btn sm", disabled: position === waiting.length - 1,
            onClick: () => move(position + 1) }, "下一项")));
      list.replaceChildren(controls, makeCard(waiting[position]));
    };
    showCurrent();
    completed.hidden = !resolved.length;
    completedList.replaceChildren(...resolved.map((card) => h("section", { class: "subcard stack" },
      h("strong", {}, card.question), h("span", { class: "muted" }, card.answer?.answer || "已保存"))));
  }

  function makeCard(card) {
    const context = card.context || {};
    const review = ["training_review", "material_review"].includes(context.kind);
    const input = h("textarea", {
      placeholder: review ? "描述产物里的缺陷。可以写页码、行号或引用有问题的片段。" : "填写你的决定",
      maxlength: 6000, "aria-label": review ? "缺陷说明" : "处理意见",
      "data-testid": "inbox-answer-" + card.id,
    });
    input.value = draft.get(card.id) || "";
    input.oninput = () => draft.set(card.id, input.value);
    const submit = h("button", { type: "button", class: "btn primary sm" }, review ? "保存缺陷" : "保存回答");
    const ok = review ? h("button", { type: "button", class: "btn sm" }, "无需修改") : null;
    const status = h("span", { role: "status", class: "muted" });
    async function save(decision) {
      if (submit.disabled) return;
      const answer = decision === "ok" ? "无需修改" : input.value.trim();
      if (!answer) { status.textContent = "请先填写处理意见。"; input.focus(); return; }
      submit.disabled = true;
      if (ok) ok.disabled = true;
      try {
        await api.answerQuestion(card.id, { answer, ...(review ? { decision } : {}) });
        if (!review && card.job_id) await api.resumeJob(card.job_id);
        draft.delete(card.id);
        await refresh();
        window.dispatchEvent(new CustomEvent("gf:counts"));
        toast("已保存处理意见", "ok");
      } catch (error) {
        status.textContent = error.message;
      } finally {
        submit.disabled = false;
        if (ok) ok.disabled = false;
      }
    }
    submit.onclick = () => save("defect");
    if (ok) ok.onclick = () => save("ok");
    const showExample = context.kind === "training_review";
    return h("section", { class: "card stack", id: "question-" + card.id, "data-testid": "inbox-card-" + card.id },
      h("div", { class: "row-between" }, h("h2", {}, card.question), h("span", { class: "muted" }, fmtTime(card.created_at))),
      context.reason ? h("p", {}, context.reason) : null,
      showExample ? h("div", { class: "grid cols-2 review-comparison" },
        textPreview(context.reference_artifact_id, isLatex ? "参考 TeX" : "参考答案", true),
        context.candidate_artifact_id ? textPreview(context.candidate_artifact_id, "模型产物", true)
          : h("p", { class: "muted" }, "模型没有生成内容。")) : null,
      showExample ? textPreview(context.source_artifact_id, "查看原输入", false) : null,
      context.generation_id && (context.pdf_artifact_id || context.candidate_artifact_id) ? h("a", {
        href: "#/workbench?generation=" + encodeURIComponent(context.generation_id) + "&question=" + encodeURIComponent(card.id),
      }, "打开产物并标注") : null,
      context.kind === "material_review" && context.source_artifact_id ? h("div", { class: "row" },
        h("a", { href: artifactUrl(context.source_artifact_id), target: "_blank", rel: "noopener" }, "原始材料"),
        h("a", { href: "#/materials" }, isLatex ? "补充配对文件" : "补充带答案的语料")) : null,
      input, h("div", { class: "row" }, submit, ok, status));
  }

  root.refresh = refresh;
  window.addEventListener("gf:teardown", () => { detached = true; }, { once: true });
  const cached = cachedProjectData(projectId, "questions");
  if (cached) showCards(cached);
  refresh();
  return root;
}
