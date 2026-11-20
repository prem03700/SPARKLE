from fastapi import APIRouter, Depends, HTTPException, Query, Request

from sparkle.orchestration.contracts import TaskSubmission
from sparkle.orchestration.service import OrchestrationError, OrchestrationService

router = APIRouter(tags=["agent-orchestration"])


def get_orchestration_service(request: Request) -> OrchestrationService:
    service = getattr(request.app.state, "orchestration", None)
    if service is None:
        service = OrchestrationService()
        request.app.state.orchestration = service
    return service


@router.get("/agents")
def list_agents(service: OrchestrationService = Depends(get_orchestration_service)):
    return {"agents": service.registry.list()}


@router.get("/workflows")
def list_workflows(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    service: OrchestrationService = Depends(get_orchestration_service),
):
    """List durable workflows, newest update first, with bounded pagination."""
    return {
        "items": service.list_workflows(limit=limit, offset=offset),
        "limit": limit,
        "offset": offset,
    }


@router.post("/workflows", status_code=202)
def submit_workflow(
    request: TaskSubmission,
    service: OrchestrationService = Depends(get_orchestration_service),
):
    try:
        return service.submit(request)
    except OrchestrationError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/workflows/{workflow_id}/run")
async def run_workflow(
    workflow_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
):
    try:
        return await service.run(workflow_id)
    except KeyError:
        raise HTTPException(404, "workflow not found")
    except OrchestrationError as exc:
        raise HTTPException(409, str(exc))


@router.get("/workflows/{workflow_id}")
def get_workflow(
    workflow_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
):
    result = service.get(workflow_id)
    if not result:
        raise HTTPException(404, "workflow not found")
    return result


@router.post("/workflows/{workflow_id}/cancel")
def cancel_workflow(
    workflow_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
):
    result = service.get(workflow_id)
    if not result:
        raise HTTPException(404, "workflow not found")
    return service.cancel(workflow_id)
