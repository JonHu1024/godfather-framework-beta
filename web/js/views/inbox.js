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
    const waiting = cards.filter((card) => card.status === "open");
    const resolved = cards.filter((card) => card.status === "answered");
    list.replaceChildren(...(waiting.length ? waiting.map(makeCard) : [empty("目前没有需要你处理的案例。")]));
    completed.hidden = !resolved.length;
    completedList.replaceChildren(...resolved.map((card) => h("section", { class: "subcard stack" },
      h("strong", {}, card.question), h("span", { class: "muted" }, card.answer?.answer || "已保存"))));
    const focused = query.get("question");
    if (focused) document.getElementById("question-" + focused)?.scrollIntoView({ block: "nearest" });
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
      showExample ? h("div", { class: "grid cols-2" },
        textPreview(context.reference_artifact_id, "原答案 / TeX", true),
        context.candidate_artifact_id ? textPreview(context.candidate_artifact_id, "模型产物", true)
          : h("p", { class: "muted" }, "模型没有生成内容。")) : null,
      showExample ? textPreview(context.source_artifact_id, "查看原输入", false) : null,
      context.generation_id && (context.pdf_artifact_id || context.candidate_artifact_id) ? h("a", {
        href: "#/workbench?generation=" + encodeURIComponent(context.generation_id) + "&question=" + encodeURIComponent(card.id),
      }, "打开产物并标注") : null,
      context.kind === "material_review" && context.source_artifact_id ? h("div", { class: "row" },
        h("a", { href: artifactUrl(context.source_artifact_id), target: "_blank", rel: "noopener" }, "原始材料"),
        h("a", { href: "#/materials" }, "补充配对文件")) : null,
      input, h("div", { class: "row" }, submit, ok, status));
  }

  root.refresh = refresh;
  window.addEventListener("gf:teardown", () => { detached = true; }, { once: true });
  const cached = cachedProjectData(projectId, "questions");
  if (cached) showCards(cached);
  refresh();
  return root;
}
