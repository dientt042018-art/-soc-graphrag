"""Loopback investigation endpoints mounted only by the approved Explorer process."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from soc_graphrag.modules.auth.models import AuthError
from soc_graphrag.modules.investigation_graph.models import Create, Import, Revision, Save
from soc_graphrag.modules.investigation_graph.repository import Conflict, Invalid, Missing


def investigation_router(service, query_lock):
    router = APIRouter(prefix="/api/explorer/investigations")

    def invoke(function, *args):
        try:
            return function(*args)
        except AuthError:
            raise
        except Missing:
            raise HTTPException(404, "Investigation unavailable") from None
        except Conflict:
            raise HTTPException(409, "Investigation revision or mutation conflict") from None
        except Invalid:
            raise HTTPException(422, "Invalid or unverified investigation change") from None
        except Exception:
            raise HTTPException(503, "Investigation temporarily unavailable") from None

    @router.get("")
    def list_graphs(offset: int = Query(default=0, ge=0, le=100_000)):
        return invoke(service.repo.list, offset)

    @router.post("")
    def create(body: Create):
        return {"id": body.id, "revision": invoke(service.repo.create, str(body.id), body.title)}

    @router.get("/{graph_id}")
    def get(graph_id: UUID):
        row = invoke(service.repo.get, str(graph_id))
        row.pop("document")
        return row

    @router.get("/{graph_id}/resolve")
    def resolve(graph_id: UUID):
        with query_lock:
            return invoke(service.resolve, str(graph_id))

    @router.post("/{graph_id}/import")
    def import_evidence(graph_id: UUID, body: Import):
        with query_lock:
            return invoke(service.import_evidence, str(graph_id), body)

    @router.patch("/{graph_id}")
    def save(graph_id: UUID, body: Save):
        with query_lock:
            return {"revision": invoke(service.save, str(graph_id), body)}

    @router.post("/{graph_id}/delete")
    def delete(graph_id: UUID, body: Revision):
        invoke(service.repo.delete, str(graph_id), body.expected_revision)
        return {"deleted": True}

    return router
