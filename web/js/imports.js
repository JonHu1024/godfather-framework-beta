// 导入属于项目。切换视图时继续处理这批文件，进度和失败原因可在材料页查看。
import { api } from "./api.js";

const imports = new Map();
const normalize = (path) => path.replaceAll("\\", "/");
const stem = (path) => normalize(path).replace(/\.[^./]+$/, "").toLowerCase();
const extension = (path) => path.split(".").pop().toLowerCase();
const FILE_TYPES = { md: "reference_md", markdown: "reference_md", tex: "reference_tex", pdf: "reference_pdf" };
const MARKDOWN = new Set(["md", "markdown", "txt"]);

export function importState(projectId) {
  return imports.get(projectId);
}

function publish(projectId) {
  window.dispatchEvent(new CustomEvent("gf:import", { detail: { projectId } }));
}

export async function importFiles(projectId, files, { isLatex, asReference, source, reference }) {
  if (!files.length) return;
  if (imports.get(projectId)?.active) throw new Error("当前项目正在导入，请等待这批文件完成。");
  const batch = { active: true, total: files.length, done: 0, added: 0, reused: 0, issues: [], name: "" };
  imports.set(projectId, batch);
  publish(projectId);
  try {
    const names = (file) => normalize(file.webkitRelativePath || file.name);
    // 使用最新材料树，防止按旧缓存把单独上传的 TeX 配给已删除或有歧义的文档。
    const items = isLatex ? await api.materialTree(projectId) : null;
    const pairs = new Map();
    const refs = new Map();
    const ordered = [...files].sort((a, b) => Number(extension(names(a)) === "tex") - Number(extension(names(b)) === "tex"));
    for (const file of ordered) {
      const name = names(file);
      const ext = extension(name);
      const key = stem(name);
      batch.name = name;
      publish(projectId);
      try {
        let kind;
        let sourceId = source?.id || "";
        let refId = reference?.id || "";
        if (asReference) {
          kind = FILE_TYPES[ext];
          if (!Object.hasOwn(FILE_TYPES, ext)) throw new Error("参考样例支持 Markdown、TeX 和 PDF");
          const same = items.references.filter((item) => stem(item.title + ".ref") === key);
          refId ||= refs.get(key) || (same.length === 1 ? same[0].id : "");
        } else if (isLatex && ext === "tex") {
          kind = "target_tex";
          const same = items.sources.filter((item) => stem(item.filename) === key);
          sourceId ||= pairs.has(key) ? pairs.get(key) : same.length === 1 ? same[0].id : "";
          if (!sourceId) throw new Error("无法唯一匹配，请在对应的 Markdown 下点「关联 TeX」。");
        } else if (isLatex && MARKDOWN.has(ext)) kind = "markdown";
        else if (!isLatex && ["jsonl", "json", "csv", "tsv", "md", "markdown", "txt"].includes(ext)) kind = "dataset";
        else kind = "asset";
        const form = new FormData();
        form.append("kind", kind);
        form.append("reuse_existing", "true");
        form.append("filename", name);
        form.append("file", file);
        if (sourceId) form.append("source_id", sourceId);
        if (refId) form.append("reference_id", refId);
        const result = await api.uploadMaterial(projectId, form);
        if (kind === "markdown") pairs.set(key, pairs.has(key) ? "" : result.source_document_id);
        if (result.reference_id) refs.set(key, result.reference_id);
        if (result.parse?.missing_answers) {
          batch.issues.push(name + " 有 " + result.parse.missing_answers + " 条缺少答案，自动训练时会跳过。");
        }
        if (result.reused) batch.reused++;
        batch.added++;
      } catch (error) {
        if (isLatex && MARKDOWN.has(ext)) pairs.set(key, "");
        batch.issues.push(name + " · " + error.message);
      }
      batch.done++;
    }
  } catch (error) {
    batch.issues.push(error.message);
  } finally {
    batch.active = false;
    publish(projectId);
  }
}
