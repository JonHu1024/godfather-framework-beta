"""项目内的 Agent 教师队列。只在持有有效租约时提供样本和接受判定。"""
from __future__ import annotations

import json
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..context import AppContext
from ..training.rounds import review_card
from ..util import now_iso, sha256_text
from .deps import get_ctx

router = APIRouter(prefix="/api/projects/{project_id}/agent-reviews", tags=["agent-reviews"])


class Claim(BaseModel):
    run_id: str = ""
    limit: int = Field(default=5, ge=1, le=20)


class Decision(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    verdict: Literal["pass", "minor", "needs_human"]
    reason: str = Field(min_length=1, max_length=2000)


def summary(ctx: AppContext, project_id: str, run_id: str = "") -> dict:
    return ctx.db.query_one(
        "SELECT count(*) AS total, count(*) FILTER(WHERE verdict='') AS pending, "
        "count(*) FILTER(WHERE verdict='' AND lease_until>?) AS claimed, "
        "count(*) FILTER(WHERE verdict IN ('pass','minor')) AS passed, "
        "count(*) FILTER(WHERE verdict='needs_human') AS needs_review "
        "FROM agent_reviews WHERE project_id=? AND (?='' OR run_id=?)",
        (int(time.time()), project_id, run_id, run_id),
    )


@router.get("")
def status(project_id: str, run_id: str = "", ctx: AppContext = Depends(get_ctx)) -> dict:
    if not ctx.project(project_id):
        raise HTTPException(404, "项目不存在")
    return summary(ctx, project_id, run_id)


@router.post("/claim")
def claim(project_id: str, payload: Claim, ctx: AppContext = Depends(get_ctx)) -> dict:
    if not ctx.project(project_id):
        raise HTTPException(404, "项目不存在")
    items = []
    with ctx.db.transaction():
        now = int(time.time())
        until = now + 900
        rows = ctx.db.query_all(
            "SELECT id,run_id,example_id,sample_json,hint FROM agent_reviews "
            "WHERE project_id=? AND verdict='' AND lease_until<=? AND (?='' OR run_id=?) "
            "ORDER BY created_at,id LIMIT ?", (project_id, now, payload.run_id, payload.run_id, payload.limit),
        )
        for row in rows:
            token = secrets.token_urlsafe(32)
            ctx.db.update("agent_reviews", row["id"], {"lease_hash": sha256_text(token), "lease_until": until})
            sample = json.loads(row.pop("sample_json"))
            items.append({**row, **sample, "token": token, "lease_until": until})
    return {"items": items}


@router.post("/{review_id}/submit")
def submit(project_id: str, review_id: str, payload: Decision, ctx: AppContext = Depends(get_ctx)) -> dict:
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(422, "请说明判定依据")
    with ctx.db.transaction():
        row = ctx.db.query_one(
            "SELECT * FROM agent_reviews WHERE project_id=? AND id=?", (project_id, review_id),
        )
        if not row:
            raise HTTPException(404, "审核项不存在")
        if not secrets.compare_digest(row["lease_hash"], sha256_text(payload.token)):
            raise HTTPException(409, "领取凭证无效，请重新领取")
        if row["verdict"]:
            if row["verdict"] != payload.verdict or row["reason"] != reason:
                raise HTTPException(409, "本项已审核")
            return {"verdict": row["verdict"], "question_id": row["question_id"]}
        if row["lease_until"] <= int(time.time()):
            raise HTTPException(409, "领取凭证已过期，请重新领取")
        question_id = None
        if payload.verdict == "needs_human":
            question_id = review_card(ctx, project_id, row["run_id"], row["example_id"],
                                      json.loads(row["sample_json"]), reason)
        ctx.db.update("agent_reviews", review_id, {
            "verdict": payload.verdict, "reason": reason, "decided_at": now_iso(), "question_id": question_id,
        })
    return {"verdict": payload.verdict, "question_id": question_id}
