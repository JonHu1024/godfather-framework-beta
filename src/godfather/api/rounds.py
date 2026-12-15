"""工作区的材料到训练入口。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..context import AppContext
from ..datasets import count_accepted_examples
from ..training import student
from ..training.base import TrainingConfig
from ..util import new_id
from .agent_reviews import summary
from .deps import get_ctx

router = APIRouter(prefix="/api/projects/{project_id}/rounds", tags=["rounds"])


class RoundCreate(BaseModel):
    base_model: str = Field(default=student.STUDENT, min_length=1)
    reviewer: Literal["agent", "provider"] | None = None
    mode: Literal["smoke", "train"] = "train"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    load_in_4bit: bool = True
    review: bool = True
    paired_sections: bool = False
    max_seq_length: int = Field(default=2048, ge=128, le=32768)


@router.post("")
def start_round(project_id: str, payload: RoundCreate, ctx: AppContext = Depends(get_ctx)) -> dict:
    project = ctx.project(project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    spec = ctx.taskpacks.get_optional(project["taskpack"])
    if not spec or not callable(spec.run_generation):
        raise HTTPException(422, "当前项目不支持从材料开始训练")
    if not payload.base_model.strip():
        raise HTTPException(422, "请填写基座模型目录")
    managed = payload.base_model.strip() == student.STUDENT
    if managed and not student.ready(ctx.settings):
        raise HTTPException(422, "请先准备 Qwen2.5-1.5B 训练权重")
    base = student.directory(ctx.settings) if managed else Path(payload.base_model.strip()).expanduser().resolve()
    if not (base / "config.json").is_file() or not any(base.glob("*.safetensors")):
        raise HTTPException(422, "基座目录应包含 config.json 和 safetensors 权重")
    if payload.load_in_4bit and payload.device == "cpu":
        raise HTTPException(422, "CPU 训练需要关闭 4bit")
    if payload.paired_sections and project["taskpack"] != "markdown_to_latex":
        raise HTTPException(422, "按标题训练只适用于 Markdown → LaTeX 项目")
    config = TrainingConfig(
        base_model=str(base), device=payload.device, load_in_4bit=payload.load_in_4bit,
        max_seq_length=payload.max_seq_length,
        max_steps=3 if payload.mode == "smoke" else -1,
        gradient_accumulation_steps=1 if payload.mode == "smoke" else 16,
        max_train_samples=8 if payload.mode == "smoke" else -1,
        logging_steps=1 if payload.mode == "smoke" else 5,
        extra={"review_samples": 5 if payload.review else 0, "paired_sections": payload.paired_sections},
    )
    with ctx.db.transaction():
        if ctx.db.scalar(
            "SELECT 1 FROM jobs WHERE project_id=? AND type='training.round' "
            "AND status IN ('queued','running','paused_budget','paused_resource','waiting_user')", (project_id,)
        ):
            raise HTTPException(409, "这个项目已有一轮训练，请等待完成或取消")
        run_id = new_id("run")
        job = ctx.queue.submit(
            "training.round", {
                "project_id": project_id, "run_id": run_id, "config": config.to_dict(),
                "reviewer": payload.reviewer or ("agent" if managed else "provider"),
                "student": student.STUDENT if managed else "",
                "provider": ctx.settings.providers.default_teacher_provider, "review": payload.review, "mode": payload.mode,
            }, project_id=project_id, max_attempts=1,
        )
    return {"job_id": job["id"], "run_id": run_id, "status": job["status"]}


@router.post("/prepare-student")
def prepare_student(project_id: str, ctx: AppContext = Depends(get_ctx)) -> dict:
    if not ctx.project(project_id):
        raise HTTPException(404, "项目不存在")
    with ctx.db.transaction():
        job = ctx.db.query_one(
            "SELECT id,project_id,status FROM jobs WHERE type='student.prepare' AND status IN ('queued','running')"
        )
        if job and job["project_id"] != project_id:
            raise HTTPException(409, "其他项目正在准备共享训练权重，请稍后刷新")
        if not job:
            job = ctx.queue.submit("student.prepare", {}, project_id=project_id, max_attempts=1)
    return {"job_id": job["id"], "status": job["status"]}


@router.get("")
def list_rounds(project_id: str, ctx: AppContext = Depends(get_ctx)) -> list[dict]:
    return _recent_rounds(ctx, project_id)


def _recent_rounds(ctx: AppContext, project_id: str, *, compact: bool = False) -> list[dict]:
    # 工作区轮询只拉摘要，展开材料时再读取该任务的完整结果。
    results = (
        "json_remove(result_json, '$.materials') AS result_json, "
        "json_array_length(result_json, '$.materials') AS material_count"
        if compact else "result_json"
    )
    rows = ctx.db.query_all(
        "SELECT id, type, status, stage, progress_done, progress_total, error, created_at, "
        f"{results}, "
        "json_extract(payload_json,'$.config.device') AS device, "
        "json_extract(payload_json,'$.config.max_seq_length') AS max_seq_length, "
        "json_extract(payload_json,'$.config.extra.paired_sections') AS paired_sections, "
        "json_extract(payload_json,'$.review') AS review, "
        "json_extract(payload_json,'$.reviewer') AS reviewer, json_extract(payload_json,'$.student') AS student, "
        "json_extract(payload_json,'$.run_id') AS run_id, json_extract(payload_json,'$.mode') AS mode, "
        "json_extract(payload_json,'$.config.base_model') AS base_model FROM jobs "
        "WHERE project_id=? AND type IN ('training.round','training.feedback') "
        "ORDER BY (status IN ('queued','running','paused_budget','paused_resource','waiting_user')) DESC, "
        "created_at DESC, rowid DESC LIMIT 12",
        (project_id,),
    )
    for row in rows:
        row["result"] = json.loads(row.pop("result_json") or "{}")
        if row["reviewer"] == "agent" and row["review"]:
            row["agent"] = summary(ctx, project_id, row["run_id"])
            feedback = row["result"].get("feedback")
            if feedback and "agent_pending" in feedback:
                stats = row["agent"]
                feedback.update(agent_pending=stats["pending"], needs_review=stats["needs_review"],
                                passed=stats["passed"] + feedback.get("reference_matches", 0))
                if not stats["pending"]:
                    feedback["status"] = "partial" if feedback.get("unavailable") else "complete"
        if row["type"] == "training.round" and row["result"].get("training", {}).get("status") == "succeeded":
            row["export"] = ctx.db.query_one(
                "SELECT status,error,json_extract(result_json,'$.name') AS name FROM jobs WHERE project_id=? "
                "AND type='training.export' AND json_extract(payload_json,'$.run_id')=? ORDER BY rowid DESC LIMIT 1",
                (project_id, row["run_id"]),
            )
    return rows


@router.get("/overview")
def round_overview(project_id: str, ctx: AppContext = Depends(get_ctx)) -> dict:
    if not ctx.project(project_id):
        raise HTTPException(404, "项目不存在")
    materials = ctx.db.query_one(
        "SELECT count(*) AS sources, count(t.tex_artifact_id) AS paired FROM source_documents s "
        "LEFT JOIN material_targets t ON t.source_id=s.id WHERE s.project_id=? AND s.status!='removed'",
        (project_id,),
    )
    if not materials["sources"]:
        materials["accepted"] = count_accepted_examples(ctx.db, project_id)
    download = ctx.db.query_one(
        "SELECT status,progress_done,progress_total,error FROM jobs WHERE type='student.prepare' AND project_id=? "
        "ORDER BY rowid DESC LIMIT 1", (project_id,),
    )
    return {"materials": materials, "rounds": _recent_rounds(ctx, project_id, compact=True),
            "student": {"name": student.STUDENT, "ready": student.ready(ctx.settings), "download": download}}


@router.post("/{run_id}/feedback")
def retry_feedback(project_id: str, run_id: str, ctx: AppContext = Depends(get_ctx)) -> dict:
    with ctx.db.transaction():
        stored = ctx.db.query_one(
            "SELECT checkpoint_path FROM training_runs WHERE project_id=? AND id=? AND status='succeeded'",
            (project_id, run_id),
        )
        if not stored or not (Path(stored["checkpoint_path"]) / "review_predictions.jsonl").is_file():
            raise HTTPException(404, "没有可审核的训练结果")
        if ctx.db.scalar(
            "SELECT 1 FROM jobs WHERE project_id=? AND type='training.round' AND "
            "json_extract(payload_json,'$.run_id')=? AND json_extract(payload_json,'$.reviewer')='agent'",
            (project_id, run_id),
        ):
            raise HTTPException(409, "本轮由 Agent 审核，请从 agent-reviews 领取任务")
        if ctx.db.scalar(
            "SELECT 1 FROM jobs WHERE project_id=? AND type IN ('training.feedback','training.round') "
            "AND json_extract(payload_json,'$.run_id')=? AND status IN ('queued','running')", (project_id, run_id),
        ):
            raise HTTPException(409, "审核已在执行")
        job = ctx.queue.submit(
            "training.feedback", {"project_id": project_id, "run_id": run_id,
                                  "provider": ctx.settings.providers.default_teacher_provider},
            project_id=project_id, max_attempts=1,
        )
    return {"job_id": job["id"], "status": job["status"]}


@router.post("/{job_id}/cancel")
def cancel_round(project_id: str, job_id: str, ctx: AppContext = Depends(get_ctx)) -> dict:
    from .training import cancel_run

    job = ctx.queue.get(job_id)
    if not job or job["project_id"] != project_id or job["type"] not in {"training.round", "training.feedback"}:
        raise HTTPException(404, "训练任务不存在")
    run_id = json.loads(job["payload_json"])["run_id"]
    run = ctx.db.query_one("SELECT status FROM training_runs WHERE id=?", (run_id,))
    if run and run["status"] in {"queued", "running", "paused"}:
        cancel_run(run_id, ctx)
        cancelled = True
    else:
        cancelled = ctx.queue.cancel(job_id)
    if not cancelled:
        raise HTTPException(409, "训练任务已结束")
    return {"cancelled": job_id}
