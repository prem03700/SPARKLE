from typing import Any

from fastapi import APIRouter, Depends, Request

from sparkle.intelligence.contracts import ModelCategory, ModelInfo
from sparkle.intelligence.gateway import IntelligenceGateway

router = APIRouter(prefix="/intelligence", tags=["intelligence"])


def get_gateway(request: Request) -> IntelligenceGateway:
    gateway = getattr(request.app.state, "intelligence", None)
    if gateway is None:
        gateway = IntelligenceGateway()
        request.app.state.intelligence = gateway
    return gateway


@router.get("/models", operation_id="listModels", response_model=list[ModelInfo])
async def list_models(
    category: ModelCategory | None = None,
    gateway: IntelligenceGateway = Depends(get_gateway),
) -> list[ModelInfo]:
    await gateway.refresh_models()
    return gateway.list_models(category)


@router.get("/health", operation_id="getIntelligenceHealth")
async def intelligence_health(
    gateway: IntelligenceGateway = Depends(get_gateway),
) -> dict[str, Any]:
    return await gateway.health()
