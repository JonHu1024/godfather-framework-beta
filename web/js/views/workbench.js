import { api, artifactUrl, cachedProjectData } from "../api.js";
import { empty, fmtTime, h, toast } from "../ui.js";

function fileLink(id, title) {
  return id ? h("a", { href: artifactUrl(id), target: "_blank", rel: "noopener" }, title) : null;
}

export function render(state) {
  const projectId = state.currentProjectId;
  const query = new URLSearchParams(location.hash.split("?")[1]);
  const generationId = query.get("generation");
  const questionId = query.get("question");
  const root = h("div", { class: "stack-lg", "data-testid": "view-workbench" },
    h("div", { class: "page-head" }, h("h1", {}, "批注工作台"),
      h("div", { class: "row" }, h("a", { class: "btn", href: "#/materials" }, "材料"),
        h("a", { class: "btn", href: "#/inbox" }, "待决策"))));
  if (!projectId) {
    root.append(empty("请先创建或选择项目。"));
    return root;
  }

  const isLatex = state.projects.find((project) => project.id === projectId)?.taskpack === "markdown_to_latex";
  const picker = h("select");
  const pickerStatus = h("p", { class: "muted", role: "status" });
  const host = h("div");
  const selection = h("section", { class: "card stack" },
    h("label", { class: "stack" }, "选择产物", picker), pickerStatus);
  root.append(selection, host);
  let detached = false;
  let teardownPreview;

  function showChoices(rows) {
    const displayRows = rows.map((row) => h("option", { value: row.id },
      (row.filename || row.title || "未命名") + " · " + (row.pdf_artifact_id ? "PDF" : "文本") + " · " + fmtTime(row.created_at)));
    if (generationId && !rows.some((row) => row.id === generationId)) {
      displayRows.unshift(h("option", { value: generationId }, "当前产物"));
    }
    picker.replaceChildren(h("option", { value: "" }, "选择一份产物"), ...displayRows);
    picker.value = generationId || "";
    pickerStatus.textContent = !rows.length && !generationId
      ? (isLatex ? "可在材料页批量生成预览，再选择一份产物标注。" : "训练整理语料后，可在这里查看问答预览。")
        + "教师分流的案例请在「待决策」查看。" : "";
    pickerStatus.hidden = !pickerStatus.textContent;
  }

  async function refresh() {
    try {
      const rows = await api.reviewItems(projectId);
      if (!detached) showChoices(rows);
    } catch (error) {
      if (!detached) {
        pickerStatus.textContent = error.message;
        pickerStatus.hidden = false;
      }
    }
  }

  showChoices(cachedProjectData(projectId, "review-items") || []);
  picker.onchange = () => {
    location.hash = picker.value ? "#/workbench?generation=" + encodeURIComponent(picker.value) : "#/workbench";
  };
  if (generationId) teardownPreview = annotate(host, projectId, generationId, questionId, isLatex);
  root.refresh = refresh;
  window.addEventListener("gf:teardown", () => {
    detached = true;
    teardownPreview?.();
  }, { once: true });
  refresh();
  return root;
}

function annotate(host, projectId, generationId, questionId, isLatex) {
  const format = isLatex ? "TeX" : "文本";
  let generation;
  let pdf;
  let layer;
  let box;
  let quote = "";
  let detached = false;
  let viewVersion = 0;
  let viewMode = "";
  let annotations = [];
  let saving = false;
  const title = h("h2", {}, "原稿与产物");
  const originalTitle = h("h3", {}, "原稿");
  const referenceText = h("pre", { class: "artifact-preview" });
  const originalLinks = h("div", { class: "row" });
  const output = h("div", { class: "review-preview" });
  const outputLinks = h("div", { class: "row" });
  const outputSwitch = h("div", { class: "row" });
  const status = h("p", { role: "status", class: "muted" });
  const locationHint = h("span", { class: "muted" }, "可直接填写整份产物的缺陷。");
  const comment = h("textarea", { "aria-label": "缺陷说明", placeholder: "描述你看到的缺陷", maxlength: 5700 });
  const history = h("div", { class: "stack" });
  const save = h("button", { type: "button", class: "btn primary", disabled: true }, "保存缺陷");
  host.append(h("section", { class: "card stack" }, title,
    h("div", { class: "review-columns" },
      h("div", { class: "stack review-pane" }, originalTitle, originalLinks, referenceText),
      h("div", { class: "stack review-pane" }, h("h3", {}, "生成产物"), outputLinks, outputSwitch, output)),
    h("section", { class: "stack" }, h("h3", {}, "缺陷批注"), locationHint, comment,
      h("div", { class: "row" }, save, status), history)));

  async function fetchAnnotations() {
    const next = (await api.annotations(projectId, generation.document_id))
      .filter((entry) => [generation.pdf_artifact_id, generation.tex_artifact_id].includes(entry.artifact_id));
    if (detached) return;
    annotations = next;
    updateAnnotations();
  }

  function updateAnnotations() {
    layer?.setAnnotations(annotations.filter((entry) => entry.artifact_id === generation.pdf_artifact_id));
    history.replaceChildren(...annotations.map((item) => h("div", { class: "subcard" },
      item.bbox?.length ? "第 " + (item.page_index + 1) + " 页 · " : "", item.comment)));
  }

  async function showOutput(mode) {
    const version = ++viewVersion;
    viewMode = mode;
    box = null;
    quote = "";
    save.disabled = saving;
    pdf?.destroy();
    layer = null;
    pdf = null;
    output.replaceChildren();
    for (const button of outputSwitch.children) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
    }
    const active = () => !detached && version === viewVersion;
    try {
      if (mode === "tex") {
        const code = h("pre", { class: "artifact-preview" });
        output.append(code);
        locationHint.textContent = "可选中有问题的" + format + "片段，再填写缺陷。";
        code.textContent = await api.artifactText(generation.tex_artifact_id);
        code.onpointerup = () => {
          const selected = window.getSelection();
          if (!selected || !code.contains(selected.anchorNode) || !code.contains(selected.focusNode)) return;
          quote = String(selected).trim().slice(0, 250);
          locationHint.textContent = quote ? "已选" + format + "片段" : "可直接填写整份产物的缺陷。";
        };
        return;
      }
      locationHint.textContent = "可在 PDF 上框选位置，再填写缺陷。";
      const pdfHost = h("div", { class: "pdf-stage review-pdf" });
      output.append(pdfHost);
      const [{ PdfView }, { AnnotationLayer }] = await Promise.all([import("../pdfview.js"), import("../annotate.js")]);
      if (!active()) return;
      const view = new PdfView(pdfHost);
      pdf = view;
      layer = new AnnotationLayer(view, { onSelect: (position) => {
        box = position;
        locationHint.textContent = "已选第 " + (position.pageIndex + 1) + " 页";
        comment.focus();
      } });
      await view.load(artifactUrl(generation.pdf_artifact_id));
      if (!active()) { view.destroy(); return; }
      updateAnnotations();
    } catch (error) {
      if (active()) {
        output.append(h("p", { class: "notice warn" }, mode === "pdf" ? "PDF 预览失败，可打开生成 PDF 文件。" : error.message));
      }
    }
  }

  async function load() {
    generation = await api.generationReview(generationId);
    if (detached) return;
    if (generation.project_id !== projectId) throw new Error("请切换到产物所在项目");
    title.textContent = generation.title || title.textContent;
    const target = generation.reference_artifact_id;
    const source = generation.source_artifact_id;
    const original = target || source;
    originalTitle.textContent = target ? "原 TeX" : "原始材料";
    const showOriginal = (id, label) => {
      originalTitle.textContent = label;
      referenceText.textContent = "";
      api.artifactText(id).then((text) => {
        if (!detached && originalTitle.textContent === label) referenceText.textContent = text;
      }).catch((error) => {
        if (!detached && originalTitle.textContent === label) referenceText.textContent = error.message;
      });
    };
    if (target && source) {
      originalLinks.append(h("button", { class: "btn sm", type: "button", onClick: () => showOriginal(source, "原始材料") }, "看原始材料"),
        h("button", { class: "btn sm", type: "button", onClick: () => showOriginal(target, "原 TeX") }, "看原 TeX"));
    }
    originalLinks.append(fileLink(target, "打开原 TeX"), fileLink(source, "打开原文件"));
    if (original) showOriginal(original, originalTitle.textContent);
    else referenceText.textContent = "此产物没有关联的原文件。";
    outputLinks.append(fileLink(generation.tex_artifact_id, isLatex ? "打开生成 TeX" : "打开问答预览"), fileLink(generation.pdf_artifact_id, "打开生成 PDF"));
    if (!generation.pdf_artifact_id && !generation.tex_artifact_id) {
      output.append(empty("没有可标注的产物。"));
      return;
    }
    if (generation.pdf_artifact_id && generation.tex_artifact_id) {
      for (const [mode, label] of [["pdf", "看 PDF"], ["tex", "看生成 TeX"]]) {
        outputSwitch.append(h("button", { class: "btn sm", type: "button", dataset: { mode }, onClick: () => showOutput(mode) }, label));
      }
    }
    fetchAnnotations().catch((error) => { if (!detached) status.textContent = error.message; });
    await showOutput(generation.pdf_artifact_id ? "pdf" : "tex");
  }

  save.onclick = async () => {
    if (saving) return;
    const text = comment.value.trim();
    if (!text) { status.textContent = "请填写缺陷说明。"; comment.focus(); return; }
    saving = true;
    save.disabled = true;
    try {
      const id = viewMode === "tex" ? generation.tex_artifact_id : generation.pdf_artifact_id;
      const revision = viewMode === "tex" ? generation.tex_revision : generation.pdf_revision;
      const saved = await api.createAnnotation(projectId, {
        artifact_id: id, artifact_revision: revision, document_id: generation.document_id,
        page_index: box?.pageIndex || 0, bbox: box?.bbox || [],
        comment: quote ? format + " 片段：" + quote + "\n" + text : text,
      });
      comment.value = "";
      box = null;
      quote = "";
      locationHint.textContent = "可以继续选位置并添加缺陷。";
      status.textContent = "缺陷已保存。";
      if (questionId) {
        await api.answerQuestion(questionId, { answer: text, decision: "defect", annotation_id: saved.id });
        window.dispatchEvent(new CustomEvent("gf:counts"));
      }
      await fetchAnnotations();
      toast("已保存批注", "ok");
    } catch (error) {
      status.textContent = error.message;
    } finally {
      saving = false;
      save.disabled = false;
    }
  };

  load().catch((error) => { if (!detached) status.textContent = error.message; });
  return () => {
    detached = true;
    pdf?.destroy();
  };
}
