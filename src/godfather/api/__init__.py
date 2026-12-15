"""API 路由包。"""
from fastapi import APIRouter

from . import agent_reviews, cordis_admin, events, pipeline, projects, rounds, training

api_router = APIRouter()
api_router.include_router(cordis_admin.router)
api_router.include_router(projects.router)
api_router.include_router(pipeline.router)
api_router.include_router(events.router)
api_router.include_router(training.router)
api_router.include_router(rounds.router)
api_router.include_router(agent_reviews.router)

__all__ = ["api_router"]
