"""Conservative section alignment for already paired Markdown and LaTeX documents."""
from __future__ import annotations

import re
from collections import Counter
from itertools import pairwise

SECTION_SYSTEM = (
    "逐行将 Markdown 转为 LaTeX 正文片段。标题转成对应的章节命令，只有标题就只输出标题命令。"
    "保留原文、公式和列表。禁止续写、解题或解释。直接输出 LaTeX，不加代码围栏、导言区或 document 环境。"
)
_HEADING = re.compile(r" {0,3}#{1,6}[ \t]+(.+?)\s*$")
_FENCE = re.compile(r" {0,3}(\x60{3,}|~{3,})")
_COMMAND = re.compile(r"[ \t]*\\(?:part|chapter|(?:sub){0,2}section|(?:sub)?paragraph)\*?(?:\[.*?\])?[ \t]*\{")
_ENV = re.compile(r"\\(begin|end)\{([^{}]+)\}")
_LITERAL = {"verbatim", "verbatim*", "lstlisting", "minted", "Verbatim", "comment"}


def _sections(text: str, *, latex: bool) -> list[tuple[str, str]]:
    sections: list[tuple[str, list[str]]] = []
    fence = ""
    literal = ""
    for line in text.splitlines():
        if latex:
            if literal:
                if r"\end{" + literal + "}" in line:
                    literal = ""
            elif line.strip().startswith(r"\end{document}"):
                break
            elif command := _COMMAND.match(line):
                # An unparsed heading still marks a boundary. Do not attach it to its predecessor.
                match = re.match(r"([^{}]*)\}", line[command.end():])
                title = re.sub(r"\\([&_#$%])", r"\1", match[1]) if match else ""
                sections.append((title, []))
            elif begin := re.match(r"\s*\\begin\{([^{}]+)\}", line):
                if begin[1] in _LITERAL:
                    literal = begin[1]
        elif fence:
            marker = line.strip()
            if len(marker) >= len(fence) and marker.strip(fence[0]) == "":
                fence = ""
        elif start := _FENCE.match(line):
            fence = start[1]
        elif heading := _HEADING.match(line):
            sections.append((re.sub(r"[ \t]+#+$", "", heading[1]), []))
        if sections:
            sections[-1][1].append(line)
    return [(" ".join(title.split()), "\n".join(lines).strip()) for title, lines in sections]


def _balanced(tex: str) -> bool:
    stack = []
    for line in tex.splitlines():
        for kind, name in _ENV.findall(re.split(r"(?<!\\)%", line, maxsplit=1)[0]):
            if name == "document":
                return False
            if kind == "begin":
                stack.append(name)
            elif not stack or stack.pop() != name:
                return False
    return not stack


def section_examples(records: list[dict]) -> tuple[list[dict], dict]:
    """Keep original split and source group. Never pair by position alone."""
    result = []
    unmatched = unused = 0
    for record in records:
        if record.get("task_type") != "markdown_to_latex":
            raise ValueError("按标题训练只适用于 Markdown → LaTeX 项目")
        md = _sections(record["input_payload"].get("markdown") or "", latex=False)
        tex = _sections(record["target_payload"].get("tex") or "", latex=True)
        left, right = Counter(t for t, _ in md), Counter(t for t, _ in tex)
        index = {t: j for j, (t, _) in enumerate(tex) if t and left[t] == right[t] == 1}
        pairs = [(i, index[t]) for i, (t, _) in enumerate(md) if t in index]
        before = len(result)
        # Reordered documents and ambiguous ends are unsafe even with matching titles.
        if pairs == sorted(pairs, key=lambda pair: pair[1]):
            for (i, j), following in pairwise([*pairs, (len(md), len(tex))]):
                if following != (i + 1, j + 1) or not _balanced(tex[j][1]):
                    continue
                result.append({
                    **record, "id": f"{record['id']}-section-{i + 1}",
                    "input_payload": {"markdown": md[i][1]}, "target_payload": {"tex": tex[j][1]},
                    "paired_section": True,
                })
        matched = len(result) - before
        unmatched += len(md) - matched
        unused += not matched
    return result, {"aligned_sections": len(result), "unmatched_md_sections": unmatched, "unaligned_documents": unused}
