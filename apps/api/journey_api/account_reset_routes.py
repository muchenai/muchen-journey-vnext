"""Find a learner login and start a fresh learning record for it."""
from collections import defaultdict
import re
from secrets import compare_digest
import time
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from journey_api.account_reset_progress import apply_progress_reset, normalize_selected_sections, progress_plan
from journey_api.auth import Actor, get_actor
from journey_api.config import get_settings
from journey_api.db import get_db
from journey_api.errors import ApiError
from journey_api.idempotency import canonical_hash, find_replay, store_result
from journey_api.identity import add_audit, credential_hash
from journey_api.learner_phone import read_verified_phone
from journey_api.models import ExternalIdentity, Role, RoleAssignment, User, UserStatus
from journey_api.review_admin_access import account_reset_permissions
from journey_api.review_admin_routes import cached_directory_profiles, envelope


router = APIRouter(prefix="/api/v1/review-admin/account-reset/accounts")
RESET_COMMAND = "review_admin.account_reset"
PHONE_PROVIDERS = {"PHONE", "PHONE_PASSWORD", "NICKNAME_PHONE"}
PREVIEW_LIFETIME_SECONDS = 600


class ResetConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmedAccountId: UUID
    previewToken: str = Field(pattern=r"^[0-9]{1,12}\.[0-9a-f]{64}$")
    sections: list[str] | None = None


def eligible_accounts(session, actor, *, lock_actor=False):
    rights = account_reset_permissions(session, actor, lock=lock_actor)
    if not (rights["canResetOwnAccount"] or rights["canResetOtherAccounts"]):
        raise ApiError(403, "FORBIDDEN", "当前管理账号无权重置学习数据。")
    query = select(User).join(RoleAssignment, RoleAssignment.user_id == User.id).where(
        User.organization_id == actor.organization_id, User.status == UserStatus.ACTIVE,
        RoleAssignment.organization_id == actor.organization_id, RoleAssignment.role == Role.LEARNER,
    )
    if not rights["canResetOtherAccounts"]:
        query = query.where(User.id == actor.id)
    return query


def target_account(session, actor, account_id, *, lock=False):
    query = eligible_accounts(session, actor, lock_actor=lock).where(User.id == account_id)
    if lock:
        # Staff mutations already hold the operator's own row. Avoid waiting in a
        # cycle if two administrators independently select each other.
        query = query.with_for_update(of=User, nowait=True)
    try:
        user = session.scalar(query)
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            raise ApiError(409, "ACCOUNT_BUSY", "该账号正在更新，请稍后重新预览。") from exc
        raise
    if user is None:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", "未找到当前权限范围内的有效学员账号。")
    return user


def account_identities(session, actor, ids):
    grouped = defaultdict(list)
    if ids:
        query = select(ExternalIdentity).where(
            ExternalIdentity.organization_id == actor.organization_id, ExternalIdentity.user_id.in_(ids),
            ExternalIdentity.revoked_at.is_(None), ExternalIdentity.provider.in_(PHONE_PROVIDERS | {"FEISHU"}),
        ).order_by(ExternalIdentity.provider, ExternalIdentity.id)
        for identity in session.scalars(query):
            grouped[identity.user_id].append(identity)
    return grouped


def account_view(user, identities, actor, profile):
    labels = set()
    for identity in identities:
        if identity.provider == "FEISHU":
            labels.add("飞书账号")
        else:
            phone = read_verified_phone(identity)
            labels.add(f"手机号 · 尾号 {phone[-4:]}" if phone else "手机号")
    if any(label.startswith("手机号 · ") for label in labels):
        labels.discard("手机号")
    department = "、".join(profile.get("department_paths") or profile.get("departments") or [])
    if department:
        labels.add(department)
    if employee_no := profile.get("employee_no"):
        labels.add(f"工号尾号 {employee_no[-4:]}")
    return {
        "id": str(user.id), "name": re.sub(r"(?<!\d)1[3-9]\d{5}(\d{4})(?!\d)", r"*******\1", user.display_name),
        "accountCode": user.id.hex[:8].upper(), "identities": sorted(labels), "isSelf": user.id == actor.id,
    }


def preview_token(expires, actor, user, identities, account, plan):
    snapshot = canonical_hash({
        "operator": str(actor.id), "organization": str(actor.organization_id), "account": str(user.id),
        "display": account, "progress": plan.fingerprint,
        "bindings": [(str(identity.id), identity.revision) for identity in identities],
    })
    signature = credential_hash(get_settings().session_secret, "learning-reset-preview-v1", f"{expires}:{snapshot}")
    return f"{expires}.{signature}"


@router.get("")
def search_accounts(request: Request, q: str = Query(min_length=1, max_length=120),
                    offset: int = Query(default=0, ge=0),
                    actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    query = eligible_accounts(session, actor)
    name = q.strip()
    if not name:
        raise ApiError(422, "INVALID_NAME", "请输入学员姓名或手机号账号的昵称。")
    users = session.scalars(query.where(User.display_name.icontains(name, autoescape=True))
                           .order_by(User.display_name, User.id).offset(offset).limit(51)).all()
    page = users[:50]
    ids = [user.id for user in page]
    identities = account_identities(session, actor, ids)
    profiles = cached_directory_profiles(session, actor, ids)
    return envelope(request, {
        "items": [account_view(user, identities[user.id], actor, profiles.get(user.id, {})) for user in page],
        "hasMore": len(users) > 50,
    })


@router.get("/{account_id}/preview")
def preview_reset(account_id: UUID, request: Request,
                  actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    user = target_account(session, actor, account_id)
    identities = account_identities(session, actor, [user.id])[user.id]
    profile = cached_directory_profiles(session, actor, [user.id]).get(user.id, {})
    account = account_view(user, identities, actor, profile)
    plan = progress_plan(session, actor.organization_id, user.id)
    token = preview_token(int(time.time()) + PREVIEW_LIFETIME_SECONDS, actor, user, identities, account, plan)
    return envelope(request, {"account": account, "sections": plan.sections, "previewToken": token})


@router.post("/{account_id}/reset")
def reset_account(account_id: UUID, command: ResetConfirmation, request: Request,
                  idempotency_key: str = Header(alias="Idempotency-Key"),
                  actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    user = target_account(session, actor, account_id, lock=True)
    if command.confirmedAccountId != user.id:
        raise ApiError(409, "ACCOUNT_MISMATCH", "所选账号和确认的账号不一致，请重新选择。")
    payload = command.model_dump(mode="json")
    replay = find_replay(session, actor_id=actor.id, command=RESET_COMMAND, key=idempotency_key, payload=payload)
    if replay is not None:
        return envelope(request, replay)
    expires = int(command.previewToken.split(".", 1)[0])
    if expires <= int(time.time()):
        raise ApiError(409, "PREVIEW_EXPIRED", "预览已过期，请重新查看后确认。")
    identities = account_identities(session, actor, [user.id])[user.id]
    profile = cached_directory_profiles(session, actor, [user.id]).get(user.id, {})
    account = account_view(user, identities, actor, profile)
    plan = progress_plan(session, actor.organization_id, user.id, lock=True)
    if not compare_digest(command.previewToken, preview_token(expires, actor, user, identities, account, plan)):
        raise ApiError(409, "PREVIEW_CHANGED", "账号或学习数据已变化，请重新预览后确认。")
    selected_keys = normalize_selected_sections(command.sections, plan)
    selected_sections = [item for item in plan.sections if item["key"] in set(selected_keys)]
    new_record_id = apply_progress_reset(session, actor.organization_id, user.id, plan, selected_keys=selected_keys)
    result = {"reset": True, "accountId": str(user.id), "sections": selected_sections}
    add_audit(session, request_id=request.state.request_id, actor_id=actor.id, organization_id=actor.organization_id,
              action=RESET_COMMAND, resource_type="learner_account", resource_id=user.id, result="SUCCESS",
              details={"new_record_id": str(new_record_id), "sections": selected_sections, "selected_keys": selected_keys})
    store_result(session, actor_id=actor.id, command=RESET_COMMAND, key=idempotency_key, payload=payload, response=result)
    session.commit()
    return envelope(request, result)
