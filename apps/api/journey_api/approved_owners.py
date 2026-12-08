"""Idempotent corporate owner bootstrap for verified Feishu identities."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import uuid
from typing import Any

from sqlalchemy import select

from journey_api.db import SessionLocal
from journey_api.directory_cache_models import DirectoryMember
from journey_api.identity import add_audit, credential_hash
from journey_api.models import ExternalIdentity, Organization, Role, RoleAssignment, User, UserStatus
from journey_api.review_admin_models import ReviewAdminAccess

CORPORATE_FEISHU_APP_ID = "cli_aaef896604b85bb4"
CORPORATE_ORGANIZATION_ID = uuid.UUID("10000000-0000-4000-8000-000000000001")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApprovedOwnerSpec:
    name: str
    employee_no: str
    open_id_suffix: str
    open_id_length: int = 35


APPROVED_CORPORATE_OWNERS: tuple[ApprovedOwnerSpec, ...] = (
    ApprovedOwnerSpec(name="李鑫波", employee_no="MCE00002305", open_id_suffix="e10822a0"),
    ApprovedOwnerSpec(name="李忠旭", employee_no="MCE00001352", open_id_suffix="0aded7c0"),
)


def is_approved_corporate_runtime(settings: Any) -> bool:
    return (
        getattr(settings, "app_env", None) in {"production", "local"}
        and not getattr(settings, "allow_fixture_identity", True)
        and bool(getattr(settings, "feishu_oauth_enabled", False))
        and getattr(settings, "feishu_app_id", None) == CORPORATE_FEISHU_APP_ID
        and getattr(settings, "feishu_learner_organization_id", None) == CORPORATE_ORGANIZATION_ID
    )


def _valid_owner_open_id(open_id: str, spec: ApprovedOwnerSpec) -> bool:
    return (
        isinstance(open_id, str)
        and open_id.startswith("ou_")
        and len(open_id) == spec.open_id_length
        and open_id.endswith(spec.open_id_suffix)
    )


def _feishu_subject(settings: Any, open_id: str) -> str:
    return credential_hash(
        settings.identity_subject_secret,
        f"external:FEISHU:{settings.feishu_app_id}",
        open_id,
    )


def ensure_approved_owner_access(
    session: Any,
    settings: Any,
    spec: ApprovedOwnerSpec,
    open_id: str,
    *,
    employee_no: str | None = None,
    request_id: str | None = None,
) -> ExternalIdentity | None:
    if not is_approved_corporate_runtime(settings):
        return None
    if not _valid_owner_open_id(open_id, spec):
        return None
    if employee_no is not None and employee_no.strip() != spec.employee_no:
        return None

    org_id = CORPORATE_ORGANIZATION_ID
    if session.scalar(select(Organization.id).where(Organization.id == org_id).with_for_update()) is None:
        return None

    subject = _feishu_subject(settings, open_id)
    identity = session.scalar(
        select(ExternalIdentity)
        .where(
            ExternalIdentity.provider == "FEISHU",
            ExternalIdentity.subject == subject,
        )
        .with_for_update()
    )
    identity_added = False
    if identity is not None:
        if identity.organization_id != org_id or identity.revoked_at is not None:
            return identity
        user = session.scalar(
            select(User)
            .where(User.id == identity.user_id, User.organization_id == org_id)
            .with_for_update()
        )
        if (
            user is None
            or user.status != UserStatus.ACTIVE
            or user.id in set(getattr(settings, "reviewer_excluded_user_ids", ()))
        ):
            return identity
    else:
        user = User(
            id=uuid.uuid4(),
            organization_id=org_id,
            display_name=spec.name,
            status=UserStatus.ACTIVE,
        )
        session.add(user)
        session.flush()
        identity = ExternalIdentity(
            id=uuid.uuid4(),
            organization_id=org_id,
            user_id=user.id,
            provider="FEISHU",
            subject=subject,
            revision=1,
        )
        session.add(identity)
        session.flush()
        identity_added = True

    row = session.scalar(
        select(ReviewAdminAccess)
        .where(
            ReviewAdminAccess.user_id == user.id,
            ReviewAdminAccess.organization_id == org_id,
        )
        .with_for_update()
    )
    if row is not None and row.revoked_at is not None:
        return identity

    has_reviewer = session.scalar(
        select(RoleAssignment.id).where(
            RoleAssignment.user_id == user.id,
            RoleAssignment.organization_id == org_id,
            RoleAssignment.role == Role.REVIEWER,
        )
    )
    reviewer_added = False
    if has_reviewer is None:
        session.add(
            RoleAssignment(
                id=uuid.uuid4(),
                organization_id=org_id,
                user_id=user.id,
                role=Role.REVIEWER,
            )
        )
        reviewer_added = True

    access_changed = False
    if row is None:
        existing_grantor = session.scalar(
            select(ReviewAdminAccess.user_id)
            .where(
                ReviewAdminAccess.organization_id == org_id,
                ReviewAdminAccess.can_grant_super_admin.is_(True),
                ReviewAdminAccess.revoked_at.is_(None),
            )
            .limit(1)
        )
        session.add(
            ReviewAdminAccess(
                user_id=user.id,
                organization_id=org_id,
                access_role="super_admin",
                can_grant_super_admin=True,
                level="高级",
                domain="产品开发",
                granted_by=existing_grantor or user.id,
                revision=1,
            )
        )
        access_changed = True
    elif row.access_role != "super_admin" or not row.can_grant_super_admin or row.level != "高级":
        row.access_role = "super_admin"
        row.can_grant_super_admin = True
        row.level = "高级"
        row.domain = row.domain or "产品开发"
        row.revision += 1
        access_changed = True

    if identity_added or reviewer_added or access_changed:
        add_audit(
            session,
            request_id=request_id or f"approved-owner-bootstrap-{uuid.uuid4().hex}",
            organization_id=org_id,
            actor_id=None,
            action="review_admin.approved_owner_bootstrap",
            resource_type="review_admin",
            resource_id=user.id,
            result="SUCCESS",
            details={
                "employee_no": spec.employee_no,
                "open_id_suffix": spec.open_id_suffix,
                "can_grant_super_admin": True,
                "reviewer_role_added": reviewer_added,
                "identity_link_added": identity_added,
                "release": getattr(settings, "app_release", ""),
            },
        )
    return identity


def ensure_approved_owner_on_oauth(
    session: Any,
    settings: Any,
    identity: ExternalIdentity | None,
    *,
    open_id: str,
    name: str,
    request_id: str,
) -> ExternalIdentity | None:
    if not is_approved_corporate_runtime(settings):
        return identity
    spec = next(
        (
            candidate
            for candidate in APPROVED_CORPORATE_OWNERS
            if candidate.name == name and _valid_owner_open_id(open_id, candidate)
        ),
        None,
    )
    if spec is None:
        return identity
    cached = session.get(
        DirectoryMember,
        (CORPORATE_ORGANIZATION_ID, CORPORATE_FEISHU_APP_ID, open_id),
    )
    if cached is not None:
        cached_emp = (cached.profile.get("employee_no") or "").strip()
        if cached_emp and cached_emp != spec.employee_no:
            return identity
    resolved = ensure_approved_owner_access(
        session,
        settings,
        spec,
        open_id,
        request_id=request_id,
    )
    return resolved if resolved is not None else identity


def _reconcile_in_session(session: Any, settings: Any) -> int:
    org_id = CORPORATE_ORGANIZATION_ID
    members = session.scalars(
        select(DirectoryMember).where(
            DirectoryMember.organization_id == org_id,
            DirectoryMember.app_id == CORPORATE_FEISHU_APP_ID,
        )
    ).all()
    if not members:
        return 0
    by_emp: dict[str, list[DirectoryMember]] = {}
    for member in members:
        emp = (member.profile.get("employee_no") or "").strip()
        if emp:
            by_emp.setdefault(emp, []).append(member)
    upgraded = 0
    for spec in APPROVED_CORPORATE_OWNERS:
        matches = by_emp.get(spec.employee_no, [])
        if len(matches) != 1:
            continue
        candidate = matches[0]
        if (candidate.profile.get("name") or "").strip() != spec.name:
            continue
        if not _valid_owner_open_id(candidate.open_id, spec):
            continue
        before_row = session.scalar(
            select(ReviewAdminAccess)
            .join(
                ExternalIdentity,
                (ExternalIdentity.user_id == ReviewAdminAccess.user_id)
                & (ExternalIdentity.organization_id == ReviewAdminAccess.organization_id),
            )
            .where(
                ExternalIdentity.provider == "FEISHU",
                ExternalIdentity.subject == _feishu_subject(settings, candidate.open_id),
                ReviewAdminAccess.organization_id == org_id,
            )
        )
        already_owner = bool(
            before_row is not None
            and before_row.revoked_at is None
            and before_row.access_role == "super_admin"
            and before_row.can_grant_super_admin
            and before_row.level == "高级"
        )
        identity = ensure_approved_owner_access(
            session,
            settings,
            spec,
            candidate.open_id,
            employee_no=spec.employee_no,
        )
        if identity is not None and not already_owner:
            after_row = session.get(ReviewAdminAccess, identity.user_id)
            if after_row is not None and after_row.revoked_at is None and after_row.can_grant_super_admin:
                upgraded += 1
    return upgraded


def reconcile_approved_owners_from_cache(settings: Any, *, session: Any | None = None) -> int:
    if not is_approved_corporate_runtime(settings):
        return 0
    if session is not None:
        return _reconcile_in_session(session, settings)
    try:
        with SessionLocal.begin() as managed_session:
            return _reconcile_in_session(managed_session, settings)
    except Exception:
        logger.warning("approved_owners.reconcile_skipped")
        return 0
