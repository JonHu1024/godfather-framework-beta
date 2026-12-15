import { h } from "../ui.js";

export function render() {
  return h("div", { class: "stack-lg", "data-testid": "view-guide" },
    h("div", { class: "page-head" }, h("h1", {}, "使用说明")),
    h("section", { class: "card stack" },
      h("h2", {}, "从材料到训练"),
      h("ol", {},
        h("li", {}, "在「材料」导入带答案的语料。转换文档时，同一目录下的同名 Markdown 与 TeX 会自动配对，也可以手动关联。"),
        h("li", {}, "在「训练」准备 Qwen2.5-1.5B，或自选本地训练目录。先试跑 3 步，检查显存和有效样本数。"),
        h("li", {}, "长文可按对应标题训练，每次输入一个 Markdown 章节、生成一个 TeX 片段。没有对应标题或要生成整篇文档时请取消勾选。"),
        h("li", {}, "默认由外部 Agent 审核。展开本轮的「交给 Agent 审核」，复制任务给能访问本机的 Agent。它标出的疑点会进入「待决策」。"),
        h("li", {}, "对照原答案和模型产物，标注缺陷。批注不会改写训练答案。更换配对 TeX 或补充修正后的语料，再开始下一轮。")),
      h("p", { class: "muted" }, "训练完成后点「导出到 Ollama」生成新版本。准备好 Ollama 原始模型 qwen2.5:1.5b 并留有开发集后，可与原始学生对比。")),
    h("section", { class: "card stack" },
      h("h2", {}, "批注产物"),
      h("p", {}, "选择一份生成产物，左侧对照原稿，右侧在 PDF 框选或在生成 TeX 选中缺陷片段，再填写说明。"),
      h("a", { href: "#/workbench" }, "打开批注工作台")),
    h("section", { class: "card stack" },
      h("h2", {}, "高级工具"),
      h("p", {}, "转换规则记录项目偏好。训练数据版本用于核对某次训练使用的材料和划分，并支持手动冻结。模型与评测用于导出适配器和独立评测。"),
      h("div", { class: "row" }, h("a", { href: "#/models" }, "设置教师模型"),
        h("a", { href: "#/training" }, "模型与评测"),
        h("a", { href: "#/datasets" }, "训练数据版本"))));
}
