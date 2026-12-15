"""一次材料准备、微调与教师审核。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .. import datasets
from ..context import AppContext
from ..jobs import JobContext, JobPaused, PermanentJobError
from ..providers.base import ProviderRequest
from ..taskpacks.latex.pipeline import _record_training_example, load_blocks, parse_json_object
from ..util import canonical_json, new_id, now_iso, sha256_text
from .base import TrainingConfig
from .review import REVIEW_PROMPT, matches_reference, review_issue
from .runner import run_training, start_run


class MaterialJob(JobContext):
    def progress(self, done=None, total=None, stage="", message="") -> None:
        # 材料内部可有多个处理步骤，外层进度仍按份计数。
        self.emit_event(stage=stage, done=done, total=total, message=message)


def _stop_if_cancelled(ctx: AppContext, job: JobContext) -> None:
    if (ctx.queue.get(job.job_id) or {}).get("status") == "cancelled":
        raise PermanentJobError("已取消")


def _question(ctx: AppContext, job: JobContext, title: str, key: str, context: dict) -> str:
    review_scope = context.get("run_id") or job.job_id
    return _create_card(ctx, job.project_id, review_scope, title, key, context)


def _create_card(ctx, project_id, review_scope, title, key, context):
    card_id = "q-" + sha256_text(f"{review_scope}:{key}")[-24:]
    ctx.db.execute(
        "INSERT OR IGNORE INTO question_cards(id, project_id, job_id, question, context_json, created_at) "
        "VALUES(?,?,NULL,?,?,?)",
        (card_id, project_id, title, canonical_json(context), now_iso()),
    )
    return card_id


def review_card(ctx, project_id, run_id, example_id, sample, reason):
    artifacts = {
        key: ctx.store.put_bytes(project_id, "round_review", value.encode("utf-8"), media_type="text/plain")["id"]
        for key, value in sample.items() if value
    }
    return _create_card(ctx, project_id, run_id, "请标注模型输出中的缺陷", str(example_id), {
        "kind": "training_review", "run_id": run_id, "reason": reason[:2000],
        "source_artifact_id": artifacts.get("input"), "reference_artifact_id": artifacts.get("reference"),
        "candidate_artifact_id": artifacts.get("prediction"), "example_id": example_id,
    })


def _prepare_pair(ctx: AppContext, job: JobContext, source: dict, policy_version: str) -> None:
    """通过现有样本登记器保存原 Markdown 与明确配对的 TeX。"""
    document_id, target_id = source["document_id"], source["tex_artifact_id"]
    generation_id = "gen-" + sha256_text(f"{document_id}:{target_id}")[-24:]
    blocks, _, _ = load_blocks(ctx, document_id)
    target_text = ctx.store.read_text(target_id, encoding="utf-8-sig")
    if not blocks or not target_text.strip():
        raise ValueError("Markdown 或对应 TeX 为空")
    with ctx.db.transaction():
        if not ctx.db.scalar("SELECT 1 FROM generations WHERE id=?", (generation_id,)):
            now = now_iso()
            ctx.db.insert(
                "generations",
                {"id": generation_id, "project_id": job.project_id, "document_id": document_id,
                 "mode": "paired_import", "status": "succeeded", "tex_artifact_id": target_id,
                 "created_at": now, "updated_at": now},
            )
        example_id = _record_training_example(
            ctx, project_id=job.project_id, document_id=document_id, generation_id=generation_id,
            blocks=blocks, teacher_stats={}, mode="paired_import", policy_version=policy_version,
            label_origin="manual_import",
        )
        ctx.db.execute(
            "UPDATE training_examples SET status='accepted', teacher_json=json_set(teacher_json, '$.paired_artifact_id', ?),"
            " updated_at=? WHERE project_id=? AND source_group_id=? AND id=? "
            "AND status IN ('candidate','superseded')",
            (target_id, now_iso(), job.project_id, source["id"], example_id),
        )


def _candidate_counts(ctx: AppContext, project_id: str, source: dict, status: str) -> int:
    document_id = source["document_id"]
    return int(ctx.db.scalar(
        "SELECT count(*) FROM training_examples WHERE project_id=? AND status=? "
        "AND (source_group_id IN (?,?) OR substr(source_group_id,1,length(?)+1)=?||':')",
        (project_id, status, source["id"], document_id, document_id, document_id),
    ) or 0)


def _prepare_material(ctx: AppContext, job: JobContext, task_type: str, spec, source: dict) -> dict:
    project_id = job.project_id
    document_id = source["document_id"]
    row = {"source_id": source["id"], "name": source["filename"], "document_id": document_id}
    if source["tex_artifact_id"] and task_type == "markdown_to_latex":
        _prepare_pair(ctx, job, source, ctx.policy_for(project_id).version)
    elif not _candidate_counts(ctx, project_id, source, "accepted"):
        try:
            material_job = MaterialJob(job.db, job.store, job.settings, job.job)
            generated = spec.run_generation(ctx, material_job, project_id=project_id, document_id=document_id, mode="rule_only")
        except PermanentJobError as exc:
            generated = exc.result or {"verdict": "fail", "compile_error": str(exc)}
        stats = generated.get("stats") or {}
        if generated.get("verdict") != "pass" or (task_type == "markdown_to_latex" and not generated.get("compile_ok")):
            detail = generated.get("compile_error") or (
                "缺少带答案的条目" if task_type == "general_sft" else "自动转换需要核对，建议上传对应 TeX"
            )
            card_id = _question(ctx, job, f"请检查材料 {source['filename']}", source["id"], {
                "kind": "material_review", "source_id": source["id"], "source_artifact_id": source["artifact_id"],
                "candidate_artifact_id": generated.get("tex_artifact_id"), "pdf_artifact_id": generated.get("pdf_artifact_id"),
                "generation_id": generated.get("generation_id"),
                "reason": detail, "document_id": document_id,
            })
            return {**row, "status": "needs_review", "detail": detail, "question_id": card_id}
        # 只接纳本次通过验证的样本。旧草稿即使来自同一个文档也不能跟着通过。
        example_ids = generated.get("example_ids")
        if example_ids is not None:
            ctx.db.execute(
                "UPDATE training_examples SET status='accepted', updated_at=? WHERE project_id=? AND status='candidate' "
                "AND id IN (SELECT value FROM json_each(?))",
                (now_iso(), project_id, canonical_json(example_ids)),
            )
        elif task_type not in {"general_sft", "markdown_to_latex"}:
            # 兼容尚未返回 example_ids 的第三方任务包。
            ctx.db.execute(
                "UPDATE training_examples SET status='accepted', updated_at=? WHERE project_id=? AND status='candidate' "
                "AND (source_group_id IN (?,?) OR substr(source_group_id,1,length(?)+1)=?||':')",
                (now_iso(), project_id, source["id"], document_id, document_id, document_id),
            )
        if stats.get("failed"):
            job.emit_event(stage="prepare", level="warning", message=f"{source['filename']} 有样本未生成")
    count = _candidate_counts(ctx, project_id, source, "accepted")
    return {**row, "status": "ready" if count else "needs_review", "samples": count}


def review_predictions(ctx: AppContext, job: JobContext, run_id: str, provider: str) -> dict:
    project_id = job.project_id
    run = ctx.db.query_one(
        "SELECT checkpoint_path FROM training_runs WHERE id=? AND project_id=? AND status='succeeded'",
        (run_id, project_id),
    )
    if not run:
        raise PermanentJobError("可审核的训练结果不存在")
    path = Path(run["checkpoint_path"]) / "review_predictions.jsonl"
    if not path.is_file():
        return {"status": "unavailable", "detail": "没有生成审核用预测，查看训练日志"}
    predictions = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    if not predictions:
        return {"status": "unavailable", "detail": "没有保留完整输入的审核样本。请增大最大序列长度或拆分材料。"}
    counts = {"passed": 0, "needs_review": 0, "unavailable": 0, "reference_matches": 0}
    last_error = ""
    agent = job.payload.get("reviewer") == "agent"
    if agent:
        counts["agent_pending"] = 0
    for index, item in enumerate(predictions, 1):
        _stop_if_cancelled(ctx, job)
        job.progress(index - 1, len(predictions), "teacher_review", f"教师审核 {index}/{len(predictions)}")
        if item.get("error"):
            counts["unavailable"] += 1
            last_error = item["error"]
            continue
        sample = {field: item[field] for field in ("input", "reference", "prediction")}
        if matches_reference(sample["input"], sample["reference"], sample["prediction"]):
            counts["passed"] += 1
            counts["reference_matches"] += 1
            continue
        issue = (
            "原文或产物过长，请人工核对完整内容" if sum(map(len, sample.values())) > 18000
            else review_issue(sample["reference"], sample["prediction"])
        )
        if agent:
            ctx.db.execute(
                "INSERT INTO agent_reviews(id,project_id,run_id,example_id,sample_json,hint,created_at) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(run_id,example_id) DO NOTHING",
                (new_id("review"), project_id, run_id, str(item["id"]), canonical_json(sample), issue, now_iso()),
            )
            counts["agent_pending"] += 1
            continue
        if issue:
            decision = {"verdict": "needs_human", "reason": issue}
        else:
            try:
                result = ctx.teacher.call(
                    project_id, provider, ProviderRequest(
                        prompt=json.dumps(sample, ensure_ascii=False), system=REVIEW_PROMPT,
                        temperature=0, max_tokens=512, json_mode=True,
                    ), run_id=run_id, prompt_version="round-review-3",
                    use_cache=job.job.get("type") != "training.feedback",
                )
                if not result.ok:
                    raise ValueError(result.error or "教师调用失败")
                decision = parse_json_object(result.content)
                # 小模型有时只返回判定词。明确要求人工复核时仍建卡，绝不凭裸文本自动放行。
                if result.content.strip() == "needs_human":
                    decision = {"verdict": "needs_human", "reason": "教师请求人工复核，请对照参考答案检查产物。"}
                if decision.get("verdict") not in ("pass", "minor", "needs_human"):
                    raise ValueError("教师未返回可用审核结论")
            except (KeyError, ValueError, RuntimeError) as exc:
                counts["unavailable"] += 1
                last_error = str(exc)
                continue
        if decision["verdict"] in {"pass", "minor"}:
            counts["passed"] += 1
            continue
        review_card(ctx, project_id, run_id, item["id"], sample, str(decision.get("reason") or ""))
        counts["needs_review"] += 1
    job.progress(len(predictions), len(predictions), "teacher_review", "审核抽样结束")
    status = "partial" if counts["unavailable"] else "complete"
    return {"status": "pending" if counts.get("agent_pending") else status, "detail": last_error, **counts}


def _finish_round(ctx: AppContext, job: JobContext, result: dict, config: TrainingConfig | None) -> dict:
    payload = job.payload
    run_id = payload["run_id"]
    try:
        if config is not None:
            job.progress(0, 0, "train", "启动模型训练")
            result["training"] = run_training(ctx, job, project_id=job.project_id, config=config, run_id=run_id)
            ctx.db.update("jobs", job.job_id, {"result_json": canonical_json(result)})
        _stop_if_cancelled(ctx, job)
        if payload["review"]:
            result["feedback"] = review_predictions(ctx, job, run_id, payload["provider"])
        return result
    except JobPaused:
        raise
    except Exception as exc:
        # 预检或后续审核失败也保留材料明细和已成功的训练结果。
        raise PermanentJobError(str(exc), result=result) from exc


def execute_round(ctx: AppContext, job: JobContext) -> dict:
    payload = job.payload
    project_id, run_id = payload["project_id"], payload["run_id"]
    project = ctx.project(project_id)
    if not project:
        raise PermanentJobError("项目不存在")
    existing = ctx.db.query_one(
        "SELECT status, params_json, metrics_json FROM training_runs WHERE id=? AND project_id=?", (run_id, project_id)
    )
    if existing:
        result = json.loads(job.job.get("result_json") or "{}")
        if existing["status"] == "succeeded":
            result.setdefault("training", {
                "run_id": run_id, "status": "succeeded", "metrics": json.loads(existing["metrics_json"] or "{}"),
            })
            return _finish_round(ctx, job, result, None)
        return _finish_round(ctx, job, result, TrainingConfig.from_dict(json.loads(existing["params_json"])))
    task_type = project["taskpack"]
    spec = ctx.taskpacks.get_optional(task_type)
    if not spec or not callable(spec.run_generation):
        raise PermanentJobError("当前项目不支持从材料开始训练")
    sources = ctx.db.query_all(
        "SELECT s.id, s.filename, s.artifact_id, t.tex_artifact_id, d.id AS document_id "
        "FROM source_documents s LEFT JOIN material_targets t ON t.source_id=s.id "
        "JOIN documents d ON d.id=(SELECT id FROM documents WHERE source_document_id=s.id "
        "ORDER BY updated_at DESC, id DESC LIMIT 1) WHERE s.project_id=? AND s.status!='removed' "
        "ORDER BY s.created_at,s.id",
        (project_id,),
    )
    result = {"materials": [], "run_id": run_id}
    last_update = 0.0
    for index, source in enumerate(sources, 1):
        _stop_if_cancelled(ctx, job)
        job.progress(index - 1, len(sources), "prepare", f"整理 {source['filename']}")
        try:
            outcome = _prepare_material(ctx, job, task_type, spec, source)
        except (OSError, ValueError) as exc:
            outcome = {"source_id": source["id"], "name": source["filename"], "status": "needs_review", "detail": str(exc)}
        result["materials"].append(outcome)
        # 避免每份材料都重新序列化并写入整个列表。轮询仍能看到进度与最新一批结果。
        if index == len(sources) or time.monotonic() - last_update >= 0.5:
            last_update = time.monotonic()
            ctx.db.update("jobs", job.job_id, {"result_json": canonical_json(result)})
    job.progress(len(sources), len(sources), "prepare", "材料整理完成")
    _stop_if_cancelled(ctx, job)
    prior = datasets.list_snapshots(ctx.db, project_id)
    seed = (prior[0]["manifest"].get("seed") if prior else None) or "godfather-1"
    ratios = prior[0]["manifest"].get("ratios") if prior else None
    preview = datasets.preview_snapshot_split(ctx.db, project_id, seed=seed, ratios=ratios)
    if not prior and preview["total_examples"] and not preview["counts"]["train"]:
        for attempt in range(2, 8):
            seed = f"godfather-{attempt}"
            preview = datasets.preview_snapshot_split(ctx.db, project_id, seed=seed)
            if preview["counts"]["train"]:
                break
    if not preview["counts"]["train"]:
        message = (
            "现有材料都分到了开发集或留出集。可追加不同来源的训练材料，已保留原有切分。"
            if preview["total_examples"]
            else "没有可用于训练的样本。请补充 Markdown 对应的 TeX 或带答案的语料；也可以在待决策查看具体材料。"
        )
        raise PermanentJobError(
            message,
            result=result,
        )
    snapshot = datasets.build_snapshot(ctx.db, project_id, seed=seed, ratios=ratios, export_dir=ctx.settings.exports_dir)
    result["counts"] = snapshot.counts
    result["snapshot_id"] = snapshot.id
    config = TrainingConfig.from_dict(payload["config"])
    config.dataset_snapshot_id = snapshot.id
    ctx.db.update("jobs", job.job_id, {"result_json": canonical_json(result)})
    start_run(ctx, project_id, config, run_id=run_id)
    return _finish_round(ctx, job, result, config)
