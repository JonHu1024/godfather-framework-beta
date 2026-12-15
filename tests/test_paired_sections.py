"""Verify that chapter training cannot invent correspondences or cut the source short."""
from __future__ import annotations

import json

import pytest

from godfather.training import datasets
from godfather.training.scripts.train_local import prepare_samples
from godfather.training.sections import SECTION_SYSTEM, section_examples


def doc(md, tex, split="train"):
    return {
        "id": split, "task_type": "markdown_to_latex", "source_group_id": split + "-group",
        "split": split, "input_payload": {"markdown": md}, "target_payload": {"tex": tex},
    }


def test_section_split_after_snapshot(monkeypatch, tmp_path):
    original = doc(
        "# A & B\n~~~\n# Code\n~~~\n## Result\nMath.",
        "\\documentclass{article}\n\\begin{document}\n\\section{A \\& B}\n"
        "\\begin{verbatim}\n\\section{Code}\n\\end{verbatim}\n"
        "\\subsection*{Result}\\label{x}\nMath.\n\\end{document}",
    )
    records = [original, doc("# Dev", r"\section{Dev}", "dev"), doc("# Private", r"\section{Private}", "holdout")]
    monkeypatch.setattr(datasets, "load_snapshot_examples", lambda *_: records)
    dataset = datasets.prepare_dataset(None, "test", tmp_path, paired_sections=True)
    assert dataset.manifest["aligned_sections"] == 2
    assert dataset.manifest["source_groups"] == ["train-group"]
    first, second = map(json.loads, dataset.train_path.read_text(encoding="utf8").splitlines())
    assert first["messages"][0]["content"] == SECTION_SYSTEM
    assert first["messages"][1]["content"].endswith("~~~")
    assert first["messages"][2]["content"].startswith(r"\section{A \& B}")
    assert second["messages"][2]["content"] == "\\subsection*{Result}\\label{x}\nMath."
    assert json.loads(dataset.dev_path.read_text(encoding="utf8"))["source_group_id"] == "dev-group"
    assert original["input_payload"]["markdown"].startswith("# A")
    assert datasets.build_prompt(section_examples([original])[0][1]) == "## Result\nMath."


@pytest.mark.parametrize("source,target", [
    ("# A\n# A", "\\section{A}\n\\section{A}"),
    ("# A\n# B", "\\section{B}\n\\section{A}"),
    ("# A\n# B", "\\section{A}"),
    ("# A", "\\section{A}\n\\begin{enumerate}"),
    ("# A", "\\section{A}\n\\subsection{\\textbf{B}}"),
    ("# A", "\\section{Z}"),
])
def test_ambiguous_sections_are_excluded(source, target):
    result, stats = section_examples([doc(source, target)])
    assert not result
    assert stats["unaligned_documents"] == 1


def test_training_skips_too_long_inputs_before_smoke_limit():
    def tokenizer(text, **kwargs):
        return {"input_ids": [1] * len(text)}

    rows = section_examples([doc("# A\n" + "x" * 300 + "\n# B", "\\section{A}\n\\section{B}")])[0]
    messages = [datasets.example_to_messages(row) for row in rows]
    samples, reviews, stats = prepare_samples(tokenizer, messages, 200, 3, sections=True, limit=1)
    assert len(samples) == 1
    assert stats["oversized_sections"] == 1
    assert stats["truncated_samples"] == 0
    assert reviews[0][2] == "# B"
