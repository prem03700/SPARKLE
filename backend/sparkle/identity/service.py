"""Identity application service. Writes are explicit and versioned; agents cannot call it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import desc, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sparkle.common.clock import now_iso, parse_iso
from sparkle.identity.contracts import (
    ConsentDecision,
    ConsentPurpose,
    ConsentStatus,
    ConsentWrite,
    PreferenceWrite,
    ProfileCreate,
    ProfilePatch,
)
from sparkle.identity.models import IdentityConsent, IdentityPreference, IdentityProfile

LOCAL_USER_ID = "local"
MAX_PREFERENCE_BYTES = 8192


class IdentityConflict(Exception):
    pass


class IdentityNotFound(Exception):
    pass


class IdentityValidation(Exception):
    pass


class IdentityService:
    def get_profile(self, db: Session) -> IdentityProfile:
        row = db.get(IdentityProfile, LOCAL_USER_ID)
        if row is None:
            raise IdentityNotFound("profile_not_initialized")
        return row

    def create_profile(self, db: Session, payload: ProfileCreate) -> IdentityProfile:
        if db.get(IdentityProfile, LOCAL_USER_ID) is not None:
            raise IdentityConflict("profile_already_exists")
        stamp = now_iso()
        row = IdentityProfile(
            user_id=LOCAL_USER_ID,
            display_name=payload.display_name,
            preferred_name=payload.preferred_name,
            locale=payload.locale,
            timezone=payload.timezone,
            version=1,
            created_at=stamp,
            updated_at=stamp,
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise IdentityConflict("profile_already_exists") from exc
        db.refresh(row)
        return row

    def patch_profile(self, db: Session, payload: ProfilePatch) -> IdentityProfile:
        self.get_profile(db)
        values = {
            field: getattr(payload, field)
            for field in ("display_name", "preferred_name", "locale", "timezone")
            if field in payload.model_fields_set
        }
        values["version"] = payload.expected_version + 1
        values["updated_at"] = now_iso()
        result = db.execute(
            update(IdentityProfile)
            .where(
                IdentityProfile.user_id == LOCAL_USER_ID,
                IdentityProfile.version == payload.expected_version,
            )
            .values(**values)
        )
        if result.rowcount != 1:
            db.rollback()
            raise IdentityConflict("profile_version_conflict")
        db.commit()
        return self.get_profile(db)

    def list_preferences(self, db: Session) -> list[tuple[IdentityPreference, object]]:
        self.get_profile(db)
        rows = db.scalars(
            select(IdentityPreference)
            .where(IdentityPreference.user_id == LOCAL_USER_ID)
            .order_by(IdentityPreference.key)
        ).all()
        return [(row, json.loads(row.value_json)) for row in rows]

    def set_preference(self, db: Session, payload: PreferenceWrite) -> IdentityPreference:
        self.get_profile(db)
        try:
            value_json = json.dumps(
                payload.value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
        except (TypeError, ValueError) as exc:
            raise IdentityValidation("preference_value_must_be_json") from exc
        if len(value_json.encode("utf-8")) > MAX_PREFERENCE_BYTES:
            raise IdentityValidation("preference_value_too_large")

        stamp = now_iso()
        row = db.scalar(
            select(IdentityPreference).where(
                IdentityPreference.user_id == LOCAL_USER_ID,
                IdentityPreference.key == payload.key,
            )
        )
        if row is None:
            row = IdentityPreference(
                preference_id=str(uuid4()),
                user_id=LOCAL_USER_ID,
                key=payload.key,
                value_json=value_json,
                sensitivity=payload.sensitivity.value,
                source="explicit_user",
                confirmed_at=stamp,
                created_at=stamp,
                updated_at=stamp,
            )
            db.add(row)
        else:
            row.value_json = value_json
            row.sensitivity = payload.sensitivity.value
            row.confirmed_at = stamp
            row.updated_at = stamp
        db.commit()
        db.refresh(row)
        return row

    def delete_preference(self, db: Session, key: str) -> None:
        row = db.scalar(
            select(IdentityPreference).where(
                IdentityPreference.user_id == LOCAL_USER_ID,
                IdentityPreference.key == key,
            )
        )
        if row is None:
            raise IdentityNotFound("preference_not_found")
        db.delete(row)
        db.commit()

    def record_consent(self, db: Session, payload: ConsentWrite) -> IdentityConsent:
        self.get_profile(db)
        if payload.expires_at is not None:
            try:
                expiry = parse_iso(payload.expires_at)
            except ValueError as exc:
                raise IdentityValidation("expires_at_must_be_timezone_aware_iso8601") from exc
            if expiry <= datetime.now(UTC):
                raise IdentityValidation("consent_expiry_must_be_in_the_future")
        row = IdentityConsent(
            consent_id=str(uuid4()),
            user_id=LOCAL_USER_ID,
            purpose=payload.purpose.value,
            scope=payload.scope,
            decision=payload.decision.value,
            policy_version=payload.policy_version,
            recorded_at=now_iso(),
            expires_at=payload.expires_at,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def list_consents(self, db: Session) -> list[IdentityConsent]:
        self.get_profile(db)
        return list(
            db.scalars(
                select(IdentityConsent)
                .where(IdentityConsent.user_id == LOCAL_USER_ID)
                .order_by(IdentityConsent.recorded_at.desc())
            ).all()
        )

    def consent_status(
        self, db: Session, purpose: ConsentPurpose, scope: str
    ) -> ConsentStatus:
        self.get_profile(db)
        row = db.scalar(
            select(IdentityConsent)
            .where(
                IdentityConsent.user_id == LOCAL_USER_ID,
                IdentityConsent.purpose == purpose.value,
                IdentityConsent.scope == scope,
            )
            .order_by(desc(IdentityConsent.recorded_at))
            .limit(1)
        )
        allowed = bool(
            row
            and row.decision == ConsentDecision.GRANTED.value
            and (row.expires_at is None or parse_iso(row.expires_at) > datetime.now(UTC))
        )
        return ConsentStatus(
            purpose=purpose,
            scope=scope,
            allowed=allowed,
            decision=ConsentDecision(row.decision) if row else None,
            expires_at=row.expires_at if row else None,
        )


identity_service = IdentityService()
