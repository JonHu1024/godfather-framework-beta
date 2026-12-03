import { h } from "../ui.js";

export function render() {
  return h("div", { class: "stack-lg", "data-testid": "view-guide" },
    h("div", { class: "page-head" }, h("h1", {}, "使用说明")),
    h("section", { class: "card stack" },
      h("h2", {}, "从材料到训练"),
      h("ol", {},
        h("li", {}, "在材料导入文件。Markdown 与同目录同名的 TeX 会配对，也可以在 Markdown 节点手动关联。"),
        h("li", {}, "在训练填写本机基座模型目录。可以先试跑 3 步，再开始正式训练。"),
        h("li", {}, "查看材料处理状态和整体训练进度。教师审核会抽样检查模型输出，复杂案例会出现在待决策。"),
        h("li", {}, "打开原答案与模型产物，标注缺陷。追加材料后可再开始一轮。")),
      h("p", { class: "muted" }, "通用微调需要带答案的样本。Markdown → LaTeX 可以提供配对 TeX，或使用通过检查的自动转换。")),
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
