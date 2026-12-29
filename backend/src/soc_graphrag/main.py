from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.concurrency import contextmanager_in_threadpool, run_in_threadpool

from soc_graphrag.api.acquisition import router as acquisition_router
from soc_graphrag.api.acquisition_runtime import AcquisitionRuntime
from soc_graphrag.api.auth import install_auth
from soc_graphrag.api.dashboard import router as dashboard_router
from soc_graphrag.api.graphrag import router as graphrag_router
from soc_graphrag.api.health import router
from soc_graphrag.api.pipeline import router as pipeline_router
from soc_graphrag.api.source_registry import router as source_registry_router
from soc_graphrag.bootstrap import open_infrastructure
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka import KafkaAdmin
from soc_graphrag.infrastructure.kafka.coordinator import (
    ProducerCoordinator,
    ShutdownIncomplete,
)
from soc_graphrag.modules.acquisition.service import AcquisitionService
from soc_graphrag.modules.auth.repository import AuthRepository
from soc_graphrag.modules.auth.service import AuthService
from soc_graphrag.modules.source_registry.service import SourceRegistryService


def _close_acquisition(coordinator: ProducerCoordinator) -> None:
    try:
        coordinator.close()
    except ShutdownIncomplete as exc:
        health = exc.health
        raise RuntimeError(
            f"Acquisition shutdown incomplete (queued={health.queued}, pending={health.pending}, "
            f"owner_alive={health.thread_alive})"
        ) from None
    except Exception:
        raise RuntimeError("Acquisition shutdown failed") from None


def create_app(
    settings: Settings | None = None, *,
    coordinator_factory: Callable[[Settings], ProducerCoordinator] = ProducerCoordinator,
    kafka_admin_factory: Callable[[Settings], KafkaAdmin] = KafkaAdmin,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        config = settings if settings is not None else await run_in_threadpool(Settings)
        async with contextmanager_in_threadpool(open_infrastructure(config)) as infrastructure:
            application.state.infrastructure = infrastructure
            application.state.auth_service = AuthService(AuthRepository(infrastructure.sqlite), config)
            application.state.dashboard_settings = config

            def prepare() -> tuple[ProducerCoordinator, KafkaAdmin, AcquisitionService]:
                coordinator = coordinator_factory(config)
                registry = SourceRegistryService(infrastructure.sqlite)
                return coordinator, kafka_admin_factory(config), AcquisitionService(config, registry, coordinator)

            try:
                coordinator, admin, service = await run_in_threadpool(prepare)
                acquisition = AcquisitionRuntime(config, service, coordinator, admin)
            except Exception:
                raise RuntimeError("Acquisition startup failed") from None
            try:
                await run_in_threadpool(coordinator.start)
            except Exception:
                try:
                    await run_in_threadpool(_close_acquisition, coordinator)
                except RuntimeError as exc:
                    raise RuntimeError(f"Acquisition startup failed. {exc}") from None
                raise RuntimeError("Acquisition startup failed") from None

            application.state.acquisition = acquisition
            try:
                yield
            finally:
                acquisition.close_admission()
                await run_in_threadpool(_close_acquisition, coordinator)

    application = FastAPI(title="SOC GraphRAG", lifespan=lifespan)
    application.state.graphrag_settings = settings
    install_auth(application, lambda request: request.app.state.auth_service, workspace=True)
    application.include_router(router)
    application.include_router(source_registry_router)
    application.include_router(dashboard_router)
    application.include_router(pipeline_router)
    application.include_router(graphrag_router)
    application.include_router(acquisition_router)
    return application


app = create_app()


def run() -> None:
    settings = Settings()
    if settings.api_host not in ("127.0.0.1", "::1", "localhost"):
        raise RuntimeError("The development API must bind to localhost")
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
        proxy_headers=False,
    )
