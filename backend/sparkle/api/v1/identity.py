"""User-controlled profile, preference and consent endpoints."""

import json

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from sparkle.db.session import get_db
from sparkle.identity.contracts import (
    ConsentPurpose,
    ConsentRead,
    ConsentStatus,
    ConsentWrite,
    PreferenceRead,
    PreferenceWrite,
    ProfileCreate,
    ProfilePatch,
    ProfileRead,
)
from sparkle.identity.models import IdentityPreference
from sparkle.identity.service import (
    IdentityConflict,
    IdentityNotFound,
    IdentityService,
    IdentityValidation,
    identity_service,
)

router = APIRouter(prefix="/identity", tags=["identity"])


def get_identity_service() -> IdentityService:
    return identity_service


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, IdentityNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, IdentityConflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, IdentityValidation):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=500, detail="identity_operation_failed")


def _profile(row: object) -> ProfileRead:
    return ProfileRead.model_validate(row, from_attributes=True)


@router.get("/profile", response_model=ProfileRead)
def get_profile(
    db: Session = Depends(get_db), service: IdentityService = Depends(get_identity_service)
) -> ProfileRead:
    try:
        return _profile(service.get_profile(db))
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.post("/profile", response_model=ProfileRead, status_code=status.HTTP_201_CREATED)
def create_profile(
    payload: ProfileCreate,
    db: Session = Depends(get_db),
    service: IdentityService = Depends(get_identity_service),
) -> ProfileRead:
    try:
        return _profile(service.create_profile(db, payload))
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.patch("/profile", response_model=ProfileRead)
def patch_profile(
    payload: ProfilePatch,
    db: Session = Depends(get_db),
    service: IdentityService = Depends(get_identity_service),
) -> ProfileRead:
    try:
        return _profile(service.patch_profile(db, payload))
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.get("/preferences", response_model=list[PreferenceRead])
def list_preferences(
    db: Session = Depends(get_db), service: IdentityService = Depends(get_identity_service)
) -> list[PreferenceRead]:
    try:
        return [
            PreferenceRead(
                preference_id=row.preference_id,
                key=row.key,
                value=value,
                sensitivity=row.sensitivity,
                source=row.source,
                confirmed_at=row.confirmed_at,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row, value in service.list_preferences(db)
        ]
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.post("/preferences", response_model=PreferenceRead, status_code=status.HTTP_201_CREATED)
def set_preference(
    payload: PreferenceWrite,
    db: Session = Depends(get_db),
    service: IdentityService = Depends(get_identity_service),
) -> PreferenceRead:
    try:
        row: IdentityPreference = service.set_preference(db, payload)
        return PreferenceRead(
            preference_id=row.preference_id,
            key=row.key,
            value=json.loads(row.value_json),
            sensitivity=row.sensitivity,
            source=row.source,
            confirmed_at=row.confirmed_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.delete("/preferences/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_preference(
    key: str,
    db: Session = Depends(get_db),
    service: IdentityService = Depends(get_identity_service),
) -> None:
    try:
        service.delete_preference(db, key)
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.get("/consents", response_model=list[ConsentRead])
def list_consents(
    db: Session = Depends(get_db), service: IdentityService = Depends(get_identity_service)
) -> list[ConsentRead]:
    try:
        return [ConsentRead.model_validate(row, from_attributes=True) for row in service.list_consents(db)]
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.get("/consents/status", response_model=ConsentStatus)
def get_consent_status(
    purpose: ConsentPurpose,
    scope: str = Query(min_length=1, max_length=120),
    db: Session = Depends(get_db),
    service: IdentityService = Depends(get_identity_service),
) -> ConsentStatus:
    try:
        return service.consent_status(db, purpose, scope)
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc


@router.post("/consents", response_model=ConsentRead, status_code=status.HTTP_201_CREATED)
def record_consent(
    payload: ConsentWrite,
    db: Session = Depends(get_db),
    service: IdentityService = Depends(get_identity_service),
) -> ConsentRead:
    try:
        row = service.record_consent(db, payload)
        return ConsentRead.model_validate(row, from_attributes=True)
    except (IdentityNotFound, IdentityConflict, IdentityValidation) as exc:
        raise _translate(exc) from exc
