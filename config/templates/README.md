# LaTeX 模板覆盖目录

如果你不想动核心代码，只想微调生成出来的 `.tex` 文档头（导言区）或封面标题样式，直接把**与内置模板同名**的 `.tex` 文件放到这个目录即可生效。

## 支持覆盖哪些内置模板？

所有内置模板定义在 `src/godfather/taskpacks/latex/templates.py` 的 `DEFAULT_TEMPLATES` 中，目前有 4 个可用名称：

| 文件名（放到当前目录） | 对应内置键名 | 说明 |
| --- | --- | --- |
| `preamble_zh_ctex.tex` | `preamble_zh_ctex` | 默认中文学术模板（`ctexart`，已含 `calc`、`longtable`、`booktabs`、`caption` 等） |
| `preamble_plain.tex` | `preamble_plain` | 通用英文/无 `ctex` 模板（`article`） |
| `preamble_en_academic.tex` | `preamble_en_academic` | 英文学术模板（内置默认映射到 `preamble_plain`，放同名文件可独立覆盖） |
| `title.tex` | `title` | `\begin{document}` 后的标题区块片段 |

*(注意：模板内部仍会使用 `__FONTSET__`、`__CJK_FONTS__`、`__TITLE__`、`__SUBTITLE__` 等占位符；如果自己写覆盖文件，保留对应占位符或直接写死自己本机字体均可。)*

## 生效规则

- 目录位置由配置项 `storage.templates_dir` 指定，默认为 `./config/templates`。
- 相对路径统一按**项目根目录**解析，无论你在哪个目录下执行启动命令都能找到。
- 覆盖只影响导言区和标题块，不影响正文分块转换与安全校验逻辑。
