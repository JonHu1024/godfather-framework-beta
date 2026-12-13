"""回归测试覆盖材料树、整轮训练和教师人工分流。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from godfather import datasets
from godfather.providers.base import ProviderResult
from godfather.training import rounds
from tests.conftest import drain_jobs


def material(client, project, kind, filename, content, **fields):
    response = client.post(
        f"/api/projects/{project}/materials",
        data={"kind": kind, "filename": filename, **fields},
        files={"file": (filename, content)},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("bare_verdict", [False, True])
def test_paired_material_round_and_removal(client, project, ctx, tmp_path, monkeypatch, bare_verdict):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.json").write_text("{}", encoding="utf-8")
    (base / "model.safetensors").touch()
    imported = material(client, project, "markdown", "course/a.md", b"# Topic\n\nExample material.")
    source_id = imported["source_document_id"]
    original_tex = "\\documentclass{article}\n\\begin{document}Reference\\end{document}"
    target = material(client, project, "target_tex", "course/a.tex", original_tex.encode(), source_id=source_id)
    overview = f"/api/projects/{project}/rounds/overview"
    assert client.get(overview).json()["materials"] == {"sources": 1, "paired": 1}
    ref = material(client, project, "reference_md", "course/example.md", b"# Example")
    material(client, project, "reference_tex", "course/example.tex", original_tex.encode(), reference_id=ref["reference_id"])
    tree = client.get(f"/api/projects/{project}/material-tree").json()
    assert tree["sources"][0]["filename"] == "course/a.md"
    assert tree["sources"][0]["target_tex_id"] == target["artifact"]["id"]
    assert tree["references"][0]["md_artifact_id"] and tree["references"][0]["tex_artifact_id"]
    assert client.delete(f"/api/projects/{project}/materials/reference/{ref['reference_id']}").status_code == 200
    assert client.get(f"/api/projects/{project}/material-tree").json()["references"] == []

    monkeypatch.setattr(datasets, "_group_split", lambda *_args: "train")

    def train(context, job, *, project_id, config, run_id):
        output_dir = Path(config.output_dir)
        output_dir.mkdir(parents=True)
        snapshot = datasets.get_snapshot(context.db, config.dataset_snapshot_id)
        raw = json.loads(Path(snapshot["jsonl_path"]).read_text(encoding="utf-8").splitlines()[0])
        assert raw["target_payload"]["tex"] == original_tex
        assert raw["input_payload"]["markdown"].startswith("# Topic")
        assert client.delete(f"/api/projects/{project}/materials/source/{source_id}").status_code == 200
        results = [
            {"id": "simple", "input": "format", "reference": "good.", "prediction": "good"},
            {"id": "same", "input": "same", "reference": original_tex, "prediction": original_tex},
            {"id": raw["id"], "input": "# Topic", "reference": original_tex, "prediction": original_tex.replace("Reference", "complex")},
        ]
        (output_dir / "review_predictions.jsonl").write_text(
            "\n".join(json.dumps(result) for result in results), encoding="utf-8",
        )
        context.db.update("training_runs", run_id, {"status": "succeeded", "checkpoint_path": str(output_dir)})
        return {"run_id": run_id, "status": "succeeded"}

    def teacher(_project, _provider, request, **_options):
        assert request.json_mode is True
        item = json.loads(request.prompt)
        assert item["reference"] != item["prediction"]
        if item["prediction"] == "good":
            return ProviderResult(ok=True, content=json.dumps({"verdict": "minor", "reason": "标点"}))
        if bare_verdict:
            return ProviderResult(ok=True, content="needs_human\n")
        return ProviderResult(ok=True, content=json.dumps({"verdict": "needs_human", "reason": "检查公式"}))

    monkeypatch.setattr(rounds, "run_training", train)
    monkeypatch.setattr(client.app.state.ctx.teacher, "call", teacher)
    request = {"base_model": str(base), "mode": "smoke"}
    response = client.post(f"/api/projects/{project}/rounds", json=request)
    assert response.status_code == 200, response.text
    assert client.post(f"/api/projects/{project}/rounds", json=request).status_code == 409

    assert drain_jobs(client.app.state.ctx) == 1
    job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
    assert job["status"] == "succeeded", job["error"]
    result = job["result"]
    assert result["materials"][0]["status"] == "ready"
    summary = client.get(overview).json()
    assert summary["materials"]["accepted"] == summary["materials"]["sources"] == 0
    latest, = summary["rounds"]
    assert latest["material_count"] == 1 and "materials" not in latest["result"]
    assert latest["device"] == "auto" and latest["review"] == 1
    assert client.get(f"/api/projects/{project}/rounds").json()[0]["result"]["materials"] == result["materials"]
    assert result["feedback"]["passed"] == 2 and result["feedback"]["needs_review"] == 1
    assert result["feedback"]["reference_matches"] == 1
    question, = client.get(f"/api/projects/{project}/questions").json()
    assert ("教师请求人工复核" if bare_verdict else "检查公式") in question["context"]["reason"]
    artifact_id = question["context"]["reference_artifact_id"]
    assert client.get(f"/api/artifacts/{artifact_id}/content").text == original_tex
    invalid = client.post(f"/api/questions/{question['id']}/answer", json={"answer": ""})
    assert invalid.status_code == 422
    valid = client.post(f"/api/questions/{question['id']}/answer", json={"answer": "公式缺失", "decision": "defect"})
    assert valid.status_code == 200

    assert client.delete(f"/api/projects/{project}/materials/source/{source_id}").status_code == 404
    assert client.get(f"/api/projects/{project}/material-tree").json()["sources"] == []
    assert datasets.collect_examples(ctx.db, project) == []
    assert client.get(f"/api/projects/{project}/rounds/overview").json()["materials"]["accepted"] == 0
    snapshot = datasets.get_snapshot(ctx.db, result["snapshot_id"])
    assert Path(snapshot["jsonl_path"]).is_file()


def test_reference_comparison_respects_output_constraints():
    from godfather.training.review import matches_reference

    assert matches_reference("行内公式", r"\( x^2 \)", "$x^2$")
    assert matches_reference("展示公式", r"\[x\]", "$$x$$")
    assert matches_reference("把 $x^2$ 转为行内公式", r"\(x^2\)", "$x^2$")
    assert matches_reference("写出不等式", "$x>3$", r"\( x > 3 \)")
    assert not matches_reference("行内公式", r"\(\text{a + b}\)", r"$\text{a+b}$")
    assert not matches_reference("行内公式", r"\(1 2\)", "$12$")
    assert not matches_reference("不要使用 $x$", r"\(x\)", "$x$")
    assert matches_reference("翻译 hello", "你好。", "你好！")
    assert not matches_reference("只输出原句", "你好。", "你好！")
    assert not matches_reference("use $ delimiters", "$x$", r"\(x\)")
    assert not matches_reference("use \\( delimiters", r"\(x\)", "$x$")
    assert not matches_reference("展示公式", r"\[x\]", "$x$")
    assert not matches_reference("行内公式", r"\(x+y\)", "$x-y$")
    assert not matches_reference("翻译", "", "")


def test_teacher_review_checks_contradictions_even_if_model_would_approve():
    from godfather.training.review import review_issue

    for expected, output in (
        ("10.50", "15.00"), ("-42", "42"), ("yes", "NO."), ("是", "否"),
        (r"\section{a}", r"\section{a"), (r"$x+y$", r"$x-y$"),
        (r"\begin{align}a\end{align}", r"\begin{align}a\end{table}"),
        ("a", "  "),
    ):
        assert review_issue(expected, output)
    assert not review_issue(r"\( x^2 \)", r"$x^2$")
    assert not review_issue(r"\{escaped", r"\{other")
    assert not review_issue("可以。", "可以！")


def test_round_only_accepts_current_generation(client, ctx, tmp_path, monkeypatch):
    project = client.post("/api/projects", json={"name": "课程", "taskpack": "general_sft"}).json()["id"]
    prefix = f"/api/projects/{project}"
    doc = material(client, project, "dataset", "course.jsonl", b'{"instruction":"Q","output":"correct"}')
    assert client.post(prefix + "/generations", json={"document_id": doc["document_id"], "mode": "rule_only"}).is_success
    drain_jobs(client.app.state.ctx)
    # 旧草稿和本次通过的答案来自同一来源。
    old, = datasets.collect_examples(ctx.db, project, statuses=("candidate",))
    ctx.db.update("training_examples", old["id"], {"target_payload_json": '{"text":"obsolete"}'})
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "model.safetensors").touch()
    monkeypatch.setattr(datasets, "_group_split", lambda *_args: "train")
    monkeypatch.setattr(rounds, "run_training", lambda *_args, **_kwargs: {"status": "succeeded"})
    resp = client.post(prefix + "/rounds", json={"base_model": str(tmp_path), "review": False})
    assert resp.status_code == 200
    drain_jobs(client.app.state.ctx)
    approved, = datasets.collect_examples(ctx.db, project)
    assert json.loads(approved["target_payload_json"]) == {"text": "correct"}
    assert datasets.collect_examples(ctx.db, project, statuses=("candidate",))[0]["id"] == old["id"]
    assert client.delete(prefix + "/materials/source/" + doc["source_document_id"]).is_success
    assert datasets.collect_examples(ctx.db, project) == []


def test_structured_import_reports_bad_rows_and_preserves_zero(client):
    from godfather.taskpacks.general_sft.pipeline import parse_sft_source_items

    project = client.post("/api/projects", json={"name": "课程", "taskpack": "general_sft"}).json()["id"]
    prefix = f"/api/projects/{project}"
    for filename, data, reason in (
        ("broken.jsonl", b'{"instruction":"Q","output":"A"}\n{bad', "第 2 行"),
        ("broken.csv", b'instruction,output\n"not closed', "表格格式"),
        ("empty.json", b"[]", "未找到"),
        ("invalid.jsonl", b"\xff", "UTF-8"),
        ("dupe.jsonl", b'{"id":"1","input":"Q"}\n{"id":"1","input":"X"}', "id 重复"),
    ):
        result = client.post(prefix + "/materials", data={"kind": "dataset"}, files={"file": (filename, data)})
        assert result.status_code == 422, result.text
        assert reason in result.json()["detail"]
    assert not client.get(prefix + "/material-tree").json()["sources"]
    parsed = parse_sft_source_items('\ufeff{"question":"Q","output":0}\n{"question":"X","answer":false}', "a.jsonl")
    assert [row["meta"]["target_hint"] for row in parsed] == ["0", "false"]
    pair, = parse_sft_source_items("问题\n\n### 回答\n答案", "a.md")
    assert pair["text"] == "问题" and pair["meta"]["target_hint"] == "答案"


def test_web_reimport_reuses_unchanged_sources_but_not_deleted_ones(client, project):
    first = material(client, project, "markdown", "a.md", b"# One", reuse_existing="true")
    same = material(client, project, "markdown", "a.md", b"# One", reuse_existing="true")
    assert same["reused"] and same["document_id"] == first["document_id"]
    other = material(client, project, "markdown", "sub/a.md", b"# One", reuse_existing="true")
    assert other["document_id"] != first["document_id"]
    assert client.delete(f"/api/projects/{project}/materials/source/{first['source_document_id']}").is_success
    fresh = material(client, project, "markdown", "a.md", b"# One", reuse_existing="true")
    assert fresh["document_id"] not in {first["document_id"], other["document_id"]}


def test_failed_round_keeps_file_details_and_explains_error(client, project, ctx, tmp_path, monkeypatch):
    source = material(client, project, "markdown", "lesson.md", b"# Lesson")
    material(client, project, "target_tex", "lesson.tex", b"Reference", source_id=source["source_document_id"])
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "model.safetensors").touch()
    monkeypatch.setattr(datasets, "_group_split", lambda *_args: "train")

    def fail(*args, **kwargs):
        raise RuntimeError("请增大最大序列长度")

    monkeypatch.setattr(rounds, "run_training", fail)
    response = client.post(f"/api/projects/{project}/rounds", json={"base_model": str(tmp_path)})
    drain_jobs(client.app.state.ctx)
    job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
    assert job["status"] == "failed" and "请增大最大序列长度" in job["error"]
    assert job["result"]["materials"][0]["samples"] == 1
    assert job["result"]["counts"]["train"] == 1
    assert ctx.db.scalar("SELECT COUNT(*) FROM question_cards WHERE project_id=?", (project,)) == 0


def test_batch_validation_is_atomic_and_jobs_are_unique(client, project, ctx):
    first = material(client, project, "markdown", "first.md", b"# First")
    second = material(client, project, "markdown", "second.md", b"# Second")
    endpoint = f"/api/projects/{project}/generations/batch"
    rejected = client.post(endpoint, json={"document_ids": [first["document_id"], "invalid"], "mode": "rule_only"})
    assert rejected.status_code == 404
    assert ctx.queue.list_jobs(project) == []
    payload = {"document_ids": [first["document_id"], second["document_id"], first["document_id"]], "mode": "rule_only"}
    submitted = client.post(endpoint, json=payload)
    assert submitted.status_code == 200
    assert len(submitted.json()["jobs"]) == 2
    retry = client.post(endpoint, json=payload)
    assert all(job["reused"] for job in retry.json()["jobs"])
    assert len(ctx.queue.list_jobs(project)) == 2


def test_removed_labeled_import_is_excluded_and_can_be_restored(client, ctx):
    project = client.post("/api/projects", json={"name": "Labels", "taskpack": "general_sft"}).json()["id"]
    path = f"/api/projects/{project}/datasets/labeled"
    files = {"file": ("data.jsonl", b'{"instruction":"Ask","output":"Answer"}')}
    imported = client.post(path, files=files).json()
    source = imported["artifact_id"]
    assert client.get(f"/api/projects/{project}/rounds/overview").json()["materials"]["accepted"] == 1
    tree = f"/api/projects/{project}/material-tree"
    assert client.get(tree).json()["labeled_uploads"][0]["id"] == source
    assert client.delete(f"/api/projects/{project}/materials/labeled/{source}").status_code == 200
    assert client.get(tree).json()["labeled_uploads"] == []
    assert datasets.collect_examples(ctx.db, project) == []
    assert client.post(path, files=files).json()["added"] == 0
    assert len(datasets.collect_examples(ctx.db, project)) == 1


def test_batch_delete_mixed_materials_is_atomic_and_project_scoped(client, project):
    source = material(client, project, "markdown", "lesson.md", b"# Material")
    reference = material(client, project, "reference_tex", "example.tex", b"Example")
    attachment = material(client, project, "asset", "chart.png", b"Chart")
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    foreign = material(client, other, "asset", "other.png", b"Other chart")
    endpoint = f"/api/projects/{project}/materials/batch-delete"
    tree = f"/api/projects/{project}/material-tree"
    targets = [
        {"kind": "source", "id": source["source_document_id"]},
        {"kind": "reference", "id": reference["reference_id"]},
        {"kind": "attachment", "id": attachment["artifact"]["id"]},
    ]
    original = client.get(tree).json()
    invalid = client.post(
        endpoint, json={"items": [*targets, {"kind": "attachment", "id": foreign["artifact"]["id"]}]},
    )
    assert invalid.status_code == 404
    assert client.get(tree).json() == original

    deleted = client.post(endpoint, json={"items": [*targets, targets[0]]})
    assert deleted.status_code == 200
    assert deleted.json()["removed_count"] == 3
    assert not any(client.get(tree).json().values())
    assert len(client.get(f"/api/projects/{other}/material-tree").json()["attachments"]) == 1
