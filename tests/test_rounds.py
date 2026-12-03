"""回归测试覆盖材料树、整轮训练和教师人工分流。"""
from __future__ import annotations

import json
from pathlib import Path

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


def test_paired_material_round_and_removal(client, project, ctx, tmp_path, monkeypatch):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.json").write_text("{}", encoding="utf-8")
    (base / "model.safetensors").touch()
    imported = material(client, project, "markdown", "course/a.md", b"# Topic\n\nExample material.")
    source_id = imported["source_document_id"]
    original_tex = "\\documentclass{article}\n\\begin{document}Reference\\end{document}"
    target = material(client, project, "target_tex", "course/a.tex", original_tex.encode(), source_id=source_id)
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
            {"id": "simple", "input": "format", "reference": original_tex, "prediction": "good"},
            {"id": raw["id"], "input": "# Topic", "reference": original_tex, "prediction": "complex"},
        ]
        (output_dir / "review_predictions.jsonl").write_text(
            "\n".join(json.dumps(result) for result in results), encoding="utf-8",
        )
        context.db.update("training_runs", run_id, {"status": "succeeded", "checkpoint_path": str(output_dir)})
        return {"run_id": run_id, "status": "succeeded"}

    def teacher(_project, _provider, request, **_options):
        item = json.loads(request.prompt)
        verdict = "minor" if item["prediction"] == "good" else "needs_human"
        return ProviderResult(ok=True, content=json.dumps({"verdict": verdict, "reason": "检查公式"}))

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
    assert result["feedback"]["passed"] == 1 and result["feedback"]["needs_review"] == 1
    question, = client.get(f"/api/projects/{project}/questions").json()
    artifact_id = question["context"]["reference_artifact_id"]
    assert client.get(f"/api/artifacts/{artifact_id}/content").text == original_tex
    invalid = client.post(f"/api/questions/{question['id']}/answer", json={"answer": ""})
    assert invalid.status_code == 422
    valid = client.post(f"/api/questions/{question['id']}/answer", json={"answer": "公式缺失", "decision": "defect"})
    assert valid.status_code == 200

    assert client.delete(f"/api/projects/{project}/materials/source/{source_id}").status_code == 404
    assert client.get(f"/api/projects/{project}/material-tree").json()["sources"] == []
    assert datasets.collect_examples(ctx.db, project) == []
    snapshot = datasets.get_snapshot(ctx.db, result["snapshot_id"])
    assert Path(snapshot["jsonl_path"]).is_file()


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
