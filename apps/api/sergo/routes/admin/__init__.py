"""Admin surface: joins the per-resource modules into one router, the only thing `app.py` sees."""

from fastapi import APIRouter

from . import (
    ai_models,
    audit,
    folders,
    indexes,
    keys,
    model_estimates,
    model_providers,
    notices,
    opensearch,
    presets,
    processors,
    search_models,
    settings,
    users,
)

router = APIRouter()

router.include_router(audit.router)
router.include_router(users.router)
router.include_router(keys.router)
router.include_router(notices.router)
router.include_router(folders.router)
router.include_router(indexes.router)
router.include_router(opensearch.router)
router.include_router(processors.router)
router.include_router(presets.router)
router.include_router(ai_models.router)
router.include_router(model_providers.router)
router.include_router(model_estimates.router)
router.include_router(search_models.router)
router.include_router(settings.router)
