import { api, artifactUrl, cachedProjectData } from "../api.js";
import { importFiles, importState } from "../imports.js";
import { clear, confirmDialog, empty, h, pill, showError, toast } from "../ui.js";

const normalizePath = (value) => (value || "").replaceAll("\\", "/");
const leaf = (value) => normalizePath(value).split("/").pop();
const MATERIAL_GROUPS = { sources: "source", references: "reference", attachments: "attachment", labeled_uploads: "labeled" };

function fileLink(id, title) {
  return id ? h("a", { href: artifactUrl(id), target: "_blank", rel: "noopener" }, title) : null;
}

function tree(items, getPath, renderItem, openFolders, prefix = "") {
  const folders = new Map();
  const files = [];
  for (const item of items) {
    const path = getPath(item).split("/").filter(Boolean);
    if (path.length <= 1) files.push(item);
    else {
      const folder = path.shift();
      if (!folders.has(folder)) folders.set(folder, []);
      folders.get(folder).push({ item, path: path.join("/") });
    }
  }
  return h("ul", { class: "material-tree" },
    [...folders].map(([name, entries]) => {
      const key = prefix + "/" + name;
      return h("li", {}, h("details", { open: openFolders.has(key), dataset: { treeKey: key } },
        h("summary", {}, name), tree(entries, (entry) => entry.path, (entry) => renderItem(entry.item), openFolders, key)));
    }), files.map((item) => h("li", {}, renderItem(item))));
}

export function render(state) {
  const projectId = state.currentProjectId;
  const root = h("div", { class: "stack-lg", "data-testid": "view-materials" });
  if (!projectId) {
    root.append(h("h1", {}, "材料"), empty("请先创建项目。"));
    return root;
  }
  const taskpack = state.projects.find((p) => p.id === projectId)?.taskpack;
  const isLatex = taskpack === "markdown_to_latex";
  const uploadLog = h("div", { class: "stack", "data-testid": "mat-upload-log", "aria-live": "polite" });
  const list = h("div", { class: "stack-lg" });
  const mode = h("select", { "data-testid": "mat-kind-select" },
    h("option", { value: "auto" }, "训练材料"),
    isLatex ? h("option", { value: "reference" }, "参考样例") : null);
  const batchSelections = new Set();
  const selectedForDeletion = new Set();
  const selectAll = h("input", { type: "checkbox", "aria-label": "全选材料" });
  const selectionCount = h("span", { class: "muted", role: "status" });
  const batchDelete = h("button", { type: "button", class: "btn danger sm" }, "批量删除");
  const deleteToolbar = h("div", { class: "row hidden", "data-testid": "material-delete-toolbar" },
    h("label", { class: "row" }, selectAll, "全选"), batchDelete, selectionCount);
  let deleting = false;
  let items = cachedProjectData(projectId, "material-tree");
  let version = 0;
  let detached = false;
  let updateTimer;
  let batchMessage = "";

  async function refresh() {
    const token = ++version;
    try {
      const next = await api.materialTree(projectId);
      if (token !== version || detached || JSON.stringify(items) === JSON.stringify(next) && list.hasChildNodes()) return;
      items = next;
      redrawTree();
    } catch (error) {
      if (!detached && token === version) showError(error);
    }
  }

  function syncDeleteControls() {
    const checkboxes = list.querySelectorAll("input[data-delete-id]");
    const total = checkboxes.length;
    const count = selectedForDeletion.size;
    deleteToolbar.classList.toggle("hidden", total === 0);
    selectAll.disabled = deleting || total === 0;
    selectAll.checked = total > 0 && count === total;
    selectAll.indeterminate = count > 0 && count < total;
    batchDelete.disabled = deleting || count === 0;
    selectionCount.textContent = "已选 " + count + " 项";
    for (const checkbox of checkboxes) {
      checkbox.checked = selectedForDeletion.has(checkbox.dataset.deleteId);
      checkbox.disabled = deleting;
    }
    for (const button of list.querySelectorAll(".material-delete")) button.disabled = deleting;
  }

  function deleteCheckbox(item, name) {
    const control = h("input", { type: "checkbox", class: "material-select",
      "aria-label": "选择 " + name, dataset: { deleteId: item.id } });
    control.onchange = () => {
      if (control.checked) selectedForDeletion.add(item.id);
      else selectedForDeletion.delete(item.id);
      syncDeleteControls();
    };
    return control;
  }

  function deleteButton(kind, item, name) {
    return h("button", { type: "button", class: "btn ghost sm material-delete",
      "aria-label": "删除 " + name, onClick: () => deleteMaterials([{ kind, id: item.id }], name) }, "删除");
  }

  async function deleteMaterials(targets, name) {
    if (deleting || !targets.length) return;
    deleting = true;
    syncDeleteControls();
    try {
      const summary = name ? "「" + name + "」" : "选中的 " + targets.length + " 项材料";
      if (!await confirmDialog("删除" + summary + "？已冻结的训练数据仍可追溯。")) return;
      if (name) await api.removeMaterial(projectId, targets[0].kind, targets[0].id);
      else await api.removeMaterials(projectId, targets);
      const deleted = new Set(targets.map((target) => target.id));
      for (const id of deleted) selectedForDeletion.delete(id);
      items = Object.fromEntries(Object.entries(items).map(([group, entries]) =>
        [group, entries.filter((entry) => !deleted.has(entry.id))]));
      if (!detached) redrawTree();
      await refresh();
      toast(name ? "已删除 " + name : "已删除 " + targets.length + " 项材料", "ok");
    } catch (error) {
      showError(error);
      await refresh();
    } finally {
      deleting = false;
      if (!detached) syncDeleteControls();
    }
  }

  selectAll.onchange = () => {
    selectedForDeletion.clear();
    if (selectAll.checked) {
      for (const checkbox of list.querySelectorAll("input[data-delete-id]")) {
        selectedForDeletion.add(checkbox.dataset.deleteId);
      }
    }
    syncDeleteControls();
  };

  batchDelete.onclick = () => {
    const targets = Object.entries(MATERIAL_GROUPS).flatMap(([group, kind]) =>
      (items[group] || []).filter((entry) => selectedForDeletion.has(entry.id)).map(({ id }) => ({ kind, id })));
    deleteMaterials(targets);
  };

  function uploadControl(label, { folder = false, source = null, reference = null } = {}) {
    const input = h("input", {
      type: "file", hidden: true, multiple: !source,
      webkitdirectory: folder, accept: source ? ".tex" : reference ? ".md,.markdown,.tex,.pdf" : null,
      "data-testid": !folder && !source && !reference ? "mat-file-input" : null,
    });
    input.onchange = () => {
      const files = Array.from(input.files);
      input.value = "";
      upload(files, { source, reference }).catch(showError);
    };
    return [input, h("button", { type: "button", class: source || reference ? "btn sm" : "btn", onClick: () => input.click() }, label)];
  }

  function upload(files, { source = null, reference = null } = {}) {
    const asReference = reference || mode.value === "reference" && !source;
    return importFiles(projectId, files, { isLatex, asReference, source, reference });
  }

  function showImport() {
    const batch = importState(projectId);
    if (!batch) return;
    mode.disabled = batch.active;
    for (const button of dropzone.querySelectorAll("button")) button.disabled = batch.active;
    const summary = batch.active
      ? "正在导入 " + batch.done + " / " + batch.total + " · " + batch.name
      : "已导入 " + batch.added + " / " + batch.total + " 个文件"
        + (batch.reused ? "，其中 " + batch.reused + " 份未变，已复用" : "");
    clear(uploadLog).append(h("div", { class: "import-progress" },
      h("strong", {}, summary),
      batch.active ? h("progress", { value: batch.done, max: batch.total, "aria-label": "导入进度" }) : null));
    if (batch.issues.length) uploadLog.append(h("details", { class: "import-issues", open: !batch.active },
      h("summary", {}, "请检查 " + batch.issues.length + " 项"),
      h("ul", {}, batch.issues.map((issue) => h("li", {}, issue)))));
  }

  function onImport(event) {
    if (event.detail.projectId !== projectId) return;
    showImport();
    if (!importState(projectId).active) refresh();
  }

  function redrawTree() {
    const open = new Set([...list.querySelectorAll("details[open]")].map((node) => node.dataset.treeKey));
    const sources = [...items.sources, ...(items.labeled_uploads || [])];
    const sourceTree = tree(sources, (source) => normalizePath(source.filename), (source) =>
      h("div", { class: "material-row", "data-material-id": source.id },
        deleteCheckbox(source, source.filename),
        h("details", { open: open.has(source.id), dataset: { treeKey: source.id } },
          h("summary", {}, leaf(source.filename), source.target_tex_id ? pill("已配对", "ok") : null),
          h("div", { class: "stack material-children" },
            fileLink(source.artifact_id, "原始文件"),
            fileLink(source.target_tex_id, "配对的参考 TeX"),
            fileLink(source.tex_artifact_id, isLatex ? "生成 TeX" : "问答预览"),
            fileLink(source.pdf_artifact_id, "生成 PDF"),
            source.generation_id && (source.pdf_artifact_id || source.tex_artifact_id)
              ? h("a", { href: "#/workbench?generation=" + encodeURIComponent(source.generation_id) }, "标注产物") : null,
            isLatex && source.document_id ? h("div", { class: "row" },
              uploadControl(source.target_tex_id ? "更换 TeX" : "关联 TeX", { source })) : null)),
        deleteButton(source.kind || "source", source, source.filename)), open, "sources");
    const refTree = tree(items.references, (sample) => normalizePath(sample.title || "未命名"), (sample) =>
      h("div", { class: "material-row", "data-material-id": sample.id },
        deleteCheckbox(sample, sample.title || "参考样例"),
        h("details", { open: open.has(sample.id), dataset: { treeKey: sample.id } },
          h("summary", {}, leaf(sample.title) || "未命名"),
          h("div", { class: "stack material-children" },
            fileLink(sample.md_artifact_id, "参考 Markdown"),
            fileLink(sample.tex_artifact_id, "参考 TeX"),
            fileLink(sample.pdf_artifact_id, "参考 PDF"),
            h("div", { class: "row" }, uploadControl("补充参考文件", { reference: sample })))),
        deleteButton("reference", sample, sample.title || "参考样例")), open, "references");
    clear(list).append(
      h("section", { class: "card stack" }, h("h2", {}, "训练材料 · " + sources.length),
        sources.length ? sourceTree : empty("还没有训练材料。"),
        isLatex && items.sources.length ? makeBatch(open.has("batch")) : null),
      (isLatex || items.references.length) ? h("section", { class: "card stack" }, h("h2", {}, "参考样例 · " + items.references.length),
        items.references.length ? refTree : empty("可添加给教师参考的 Markdown / TeX / PDF。")) : null,
      items.attachments.length ? h("section", { class: "card stack" },
        h("h2", {}, "附件"), h("ul", { class: "material-tree" }, items.attachments.map((item) =>
          h("li", { class: "material-row" }, deleteCheckbox(item, item.filename || "附件"), fileLink(item.id, item.filename || "附件"),
            deleteButton("attachment", item, item.filename || "附件"))))) : null);
    const availableIds = new Set([...list.querySelectorAll("input[data-delete-id]")].map((input) => input.dataset.deleteId));
    for (const id of selectedForDeletion) {
      if (!availableIds.has(id)) selectedForDeletion.delete(id);
    }
    syncDeleteControls();
  }

  function makeBatch(open) {
    const options = items.sources.filter((item) => item.document_id);
    const checkboxes = options.map((item) => {
      const input = h("input", { type: "checkbox", checked: batchSelections.has(item.document_id) });
      input.onchange = () => {
        if (input.checked) batchSelections.add(item.document_id);
        else batchSelections.delete(item.document_id);
      };
      return [input, item];
    });
    const status = h("span", { class: "muted", role: "status" }, batchMessage);
    const submit = h("button", { type: "button", class: "btn sm", onClick: async () => {
      const documentIds = checkboxes.filter(([input]) => input.checked).map(([, item]) => item.document_id);
      if (!documentIds.length) { status.textContent = batchMessage = "请选择至少一份材料。"; return; }
      submit.disabled = true;
      try {
        const result = await api.startGenerationBatch(projectId, { document_ids: documentIds, mode: "rule_only" });
        status.textContent = batchMessage = "已提交 " + result.jobs.length + " 份材料。";
        window.dispatchEvent(new CustomEvent("gf:counts"));
      } catch (error) {
        status.textContent = batchMessage = error.message;
      } finally { submit.disabled = false; }
    } }, "生成所选预览");
    return h("details", { open, dataset: { treeKey: "batch" } }, h("summary", {}, "批量生成预览"),
      h("div", { class: "stack" },
        h("button", { type: "button", class: "btn sm", onClick: () => {
          for (const [input, item] of checkboxes) { input.checked = true; batchSelections.add(item.document_id); }
        } }, "全选"),
        checkboxes.map(([input, item]) => h("label", { class: "row" }, input, item.filename)),
        h("div", { class: "row" }, submit, status)));
  }

  const dropzone = h("section", { class: "material-dropzone stack", "data-testid": "mat-dropzone" },
    h("div", { class: "row-between" },
      h("div", { class: "row" }, h("h2", {}, "拖入文件或选择文件夹"),
        isLatex ? h("label", { class: "row" }, "导入到", mode) : null),
      h("div", { class: "row" }, uploadControl("选择文件"), uploadControl("导入文件夹", { folder: true }))),
    h("p", { class: "muted" }, isLatex
      ? "同一目录下的同名 Markdown 和 TeX 会自动配对。参考样例只供对照，不直接参加训练。"
      : "支持带答案的 JSONL、JSON、CSV、TSV 和 Markdown。其他格式将作为附件保存。"),
    !isLatex ? h("details", {}, h("summary", {}, "查看 JSONL 示例"),
      h("pre", {}, '{"instruction":"将早上好翻译成英文","output":"Good morning."}')) : null,
    uploadLog);
  dropzone.ondragover = (event) => { event.preventDefault(); dropzone.classList.add("is-dragging"); };
  dropzone.ondragleave = () => dropzone.classList.remove("is-dragging");
  dropzone.ondrop = (event) => {
    event.preventDefault();
    dropzone.classList.remove("is-dragging");
    upload(Array.from(event.dataTransfer.files)).catch(showError);
  };

  root.append(h("div", { class: "page-head" }, h("h1", {}, "材料"),
    h("a", { class: "btn primary", href: "#/dashboard" }, "前往训练")), dropzone, deleteToolbar, list);
  root.refresh = refresh;
  function onEvent(event) {
    if (event.detail?.project_id !== projectId || !["succeeded", "failed", "validate"].includes(event.detail.stage)) return;
    clearTimeout(updateTimer);
    updateTimer = setTimeout(refresh, 350);
  }
  showImport();
  window.addEventListener("gf:import", onImport);
  window.addEventListener("gf:event", onEvent);
  window.addEventListener("gf:teardown", () => {
    detached = true;
    clearTimeout(updateTimer);
    window.removeEventListener("gf:import", onImport);
    window.removeEventListener("gf:event", onEvent);
  }, { once: true });
  if (items) redrawTree();
  refresh();
  return root;
}
