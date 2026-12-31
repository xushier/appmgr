"""API 路由汇总。"""

from __future__ import annotations

from fastapi import APIRouter

from . import apps, artifacts, auth, jobs_api, misc, settings_api, shares, sources, uploads, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(apps.router)
api_router.include_router(artifacts.router)
api_router.include_router(uploads.router)
api_router.include_router(sources.router)
api_router.include_router(jobs_api.router)
api_router.include_router(settings_api.router)
api_router.include_router(users.router)
api_router.include_router(shares.router)
api_router.include_router(misc.router)

__all__ = ["api_router"]