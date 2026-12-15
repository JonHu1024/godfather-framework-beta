"""学生权重、外部 Agent 领取、反馈与人工分流。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from godfather import datasets
from godfather.training import rounds, student
from tests.conftest import drain_jobs


@pytest.mark.parametrize("host,trust_env", [
    ("127.0.0.1", False), ("localhost", False), ("[::1]", False), ("localhost.example.org", True),
])
def test_ollama_proxy_routing(monkeypatch, host, trust_env):
    from godfather.providers.ollama import OllamaProvider
    from godfather.training.evaluate import _call_ollama, list_ollama_models
    from godfather.training.sections import SECTION_SYSTEM

    url = f"http://{host}:11434"
    requests = []

    def request(endpoint, **kwargs):
        requests.append(kwargs)
        return httpx.Response(
            200, request=httpx.Request("GET", endpoint),
            json={"models": [{"name": student.STUDENT}], "message": {"content": "ok"}},
        )

    monkeypatch.setattr(httpx, "get", request)
    monkeypatch.setattr(httpx, "post", request)
    assert OllamaProvider(url).list_models() == [student.STUDENT]
    assert list_ollama_models(url) == [student.STUDENT]
    assert _call_ollama(url, student.STUDENT, "# A", system=SECTION_SYSTEM, unload=True)[0] == "ok"
    assert requests[-1]["json"]["keep_alive"] == 0
    assert all(kwargs["trust_env"] is trust_env for kwargs in requests)
    assert requests[-1]["json"]["messages"] == [
        {"role": "system", "content": SECTION_SYSTEM}, {"role": "user", "content": "# A"},
    ]


def test_student_install_checks_content_and_preserves_old_files(settings, monkeypatch):
    content = b"weights"
    monkeypatch.setattr(student, "FILES", {"model.safetensors": (7, hashlib.sha256(content).hexdigest())})
    client = httpx.Client
    calls = []

    def download(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=b"invalid" if len(calls) == 1 else content)

    monkeypatch.setattr(student.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(download), **kw))
    folder = student.directory(settings)
    folder.mkdir(parents=True)
    target = folder / "model.safetensors"
    target.write_bytes(b"old")
    assert not student.ready(settings)
    with pytest.raises(ValueError, match="校验失败"):
        student.install(settings)
    assert target.read_bytes() == b"old" and not list(folder.glob("*.part"))
    assert student.install(settings)["student"] == student.STUDENT
    assert student.ready(settings) and target.read_bytes() == content
    student.install(settings)
    assert len(calls) == 2 and student.REVISION in calls[0]


def test_agent_round_and_lease_recovery(client, ctx, monkeypatch):
    project = client.post("/api/projects", json={"name": "agent", "taskpack": "general_sft"}).json()["id"]
    prefix = f"/api/projects/{project}"
    assert client.post(prefix + "/rounds", json={}).status_code == 422
    monkeypatch.setattr(student, "FILES", {"config.json": (2, ""), "model.safetensors": (1, "")})

    def prepare(settings, progress):
        base = student.directory(settings)
        base.mkdir(parents=True)
        (base / "config.json").write_text("{}")
        (base / "model.safetensors").write_bytes(b"1")
        progress(3, 3, "ready")
        return {"student": student.STUDENT}

    monkeypatch.setattr(student, "install", prepare)
    url = prefix + "/rounds/prepare-student"
    job = client.post(url).json()
    assert client.post(url).json()["job_id"] == job["job_id"]
    drain_jobs(ctx)
    assert client.get(prefix + "/rounds/overview").json()["student"]["ready"]
    monkeypatch.setattr(datasets, "_group_split", lambda *_args: "train")
    assert client.post(prefix + "/datasets/labeled", files={
        "file": ("data.jsonl", b'{"instruction":"convert","output":"example"}')
    }).is_success

    def train(context, job, *, project_id, config, run_id):
        assert Path(config.base_model) == student.directory(ctx.settings)
        assert config.extra["review_samples"] == 5
        output = Path(config.output_dir)
        output.mkdir(parents=True)
        examples = [
            {"id": "first", "input": "compute", "prediction": "13", "reference": "12"},
            {"id": "second", "input": "translate", "prediction": "hi", "reference": "hello"},
            {"id": "same", "input": "copy", "prediction": "same", "reference": "same"},
        ]
        (output / "review_predictions.jsonl").write_text("\n".join(map(json.dumps, examples)))
        ctx.db.update("training_runs", run_id, {"status": "succeeded", "checkpoint_path": str(output)})
        return {"status": "succeeded", "run_id": run_id}

    monkeypatch.setattr(rounds, "run_training", train)
    monkeypatch.setattr(ctx.teacher, "call", lambda *a, **k: pytest.fail("学生不应充当教师"))
    submitted = client.post(prefix + "/rounds", json={"mode": "smoke"}).json()
    run_id = submitted["run_id"]
    drain_jobs(ctx)
    assert ctx.queue.get(submitted["job_id"])["status"] == "succeeded"
    assert client.post(prefix + f"/rounds/{run_id}/feedback").status_code == 409
    assert not client.get(prefix + "/questions").json()
    url = prefix + "/agent-reviews"
    assert client.get(url).json()["pending"] == 2
    assert not client.post(url + "/claim", json={"run_id": "wrong"}).json()["items"]
    tasks = client.post(url + "/claim", json={"run_id": run_id}).json()["items"]
    assert not client.post(url + "/claim", json={}).json()["items"]
    assert client.get(url).json()["claimed"] == 2
    first, second = sorted(tasks, key=lambda item: item["example_id"])
    assert first["hint"] and first["prediction"] == "13"
    post = url + "/" + first["id"] + "/submit"
    result = {"token": first["token"], "verdict": "needs_human", "reason": "数值错误"}
    assert client.post(post.replace(project, "other"), json=result).status_code == 404
    assert client.post(post, json={**result, "token": "wrong"}).status_code == 409
    ctx.db.update("agent_reviews", first["id"], {"lease_until": 0})
    assert client.post(post, json=result).status_code == 409
    new, = client.post(url + "/claim", json={}).json()["items"]
    assert client.post(post, json=result).status_code == 409
    result["token"] = new["token"]
    response = client.post(post, json=result).json()
    assert response["question_id"] and client.post(post, json=result).json() == response
    assert client.post(post, json={**result, "verdict": "pass"}).status_code == 409
    assert client.post(url + "/" + second["id"] + "/submit", json={
        "token": second["token"], "verdict": "minor", "reason": "同义表达",
    }).is_success
    card, = client.get(prefix + "/questions").json()
    assert card["context"]["reason"] == "数值错误"
    row, = client.get(prefix + "/rounds/overview").json()["rounds"]
    assert row["agent"] == {"total": 2, "pending": 0, "claimed": 0, "passed": 1, "needs_review": 1}
    assert row["result"]["feedback"]["reference_matches"] == 1
    assert not client.post(url + "/claim", json={}).json()["items"]


def test_resume_skips_completed_ranges_and_checks_integrity(tmp_path, monkeypatch):
    data = b"123456789"
    expected = hashlib.sha256(data).hexdigest()
    dest = tmp_path / "model.safetensors"
    monkeypatch.setattr(student, "CHUNK", 4)
    dest.with_suffix(".part").write_bytes(b"1234")
    dest.with_suffix(".ranges").write_text("0\n")
    requests = []

    def download(request):
        start, end = map(int, request.headers["Range"].split("=")[1].split("-"))
        requests.append(start)
        return httpx.Response(206, content=data[start:end + 1],
                              headers={"Content-Range": f"bytes {start}-{end}/{len(data)}"})

    progress = []
    with httpx.Client(transport=httpx.MockTransport(download)) as client:
        student._download_weights(client, dest, len(data), expected, progress.append)
        assert dest.read_bytes() == data and sorted(requests) == [4, 8] and progress[-1] == len(data)
        with pytest.raises(ValueError, match="SHA-256"):
            student._download_weights(client, dest, len(data), "0" * 64, progress.append)
        assert dest.read_bytes() == data and list(tmp_path.iterdir()) == [dest]
