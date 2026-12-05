from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from soc_graphrag.api.health import router
from soc_graphrag.api.source_registry import router as source_registry_router
from soc_graphrag.bootstrap import open_infrastructure
from soc_graphrag.core.config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        with open_infrastructure(settings if settings is not None else Settings()) as infrastructure:
            application.state.infrastructure = infrastructure
            yield

    application = FastAPI(title="SOC GraphRAG", lifespan=lifespan)
    application.include_router(router)
    application.include_router(source_registry_router)
    return application


app = create_app()


def run() -> None:
    settings = Settings()
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
    )
