"""Staff-authenticated course permissions and auditable training XP grants."""
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from journey_api.academy_routes import TAGS, require_staff_entry
from journey_api.account_learning_owner import lock_learning_round
from journey_api.auth import Actor, get_actor, inherited_learner_ids
from journey_api.config import get_settings
from journey_api.db import get_db
from journey_api.directory_cache import status as directory_sync_status, sync_once
from journey_api.directory_cache_models import DirectoryMember, DirectorySync
from journey_api.errors import ApiError
from journey_api.experience_permissions import (
    ISSUER_CHANGE,
    default_issuer_ids,
    eligible_issuer_ids,
    issuer_history,
    issuer_names,
    require_issuer,
    require_issuer_configurator,
    settings_for,
)
from journey_api.feishu_roster_import import read_feishu_cloud_roster
from journey_api.management_access import fail
from journey_api.management_access_models import (
    CourseManagementSettings,
    ExperienceRosterSnapshot,
    OfflineExperienceGrant,
)
from journey_api.models import ExternalIdentity, Role, RoleAssignment, User, UserStatus
from journey_api.review_admin_routes import (
    audit,
    cached_directory_profiles,
    directory_for,
    directory_subject,
    envelope,
)

router = APIRouter(prefix="/api/v1/ops", dependencies=[Depends(require_staff_entry)])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
EmployeeNo = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
OpenId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=180)]
MAX_SAFE_INTEGER = 2**53 - 1


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetIssuers(Command):
    action: Literal["configure"]
    revision: int = Field(ge=0, strict=True)
    issuers: list[uuid.UUID | None] = Field(min_length=2, max_length=2)


class MatchNames(Command):
    names: list[Name] | None = Field(default=None, min_length=1, max_length=1000)
    employeeNos: list[EmployeeNo] | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode="after")
    def require_lookup_keys(self):
        if not self.names and not self.employeeNos:
            raise ValueError("请提供需要核对的工号或姓名。")
        return self


class CloudDocImport(Command):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=2000)]


class GrantRow(Command):
    learnerId: uuid.UUID | None = None
    openId: OpenId | None = None
    employeeNo: EmployeeNo | None = None
    name: Name | None = None
    xp: int | None = Field(default=None, gt=0, le=MAX_SAFE_INTEGER, strict=True)
    points: int | None = Field(default=None, gt=0, le=MAX_SAFE_INTEGER // 10, strict=True)

    @model_validator(mode="after")
    def require_recipient_identifier(self):
        if self.learnerId is None and not self.openId and not self.employeeNo:
            raise ValueError("请选择有效的发放对象。")
        return self


class Grant(Command):
    action: Literal["grant"]
    mode: Literal["single", "list"]
    batch: Name
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
    rows: list[GrantRow] = Field(min_length=1, max_length=1000)
    snapshotId: uuid.UUID | None = None


@router.get("/experience/permissions")
def read_issuer_settings(request: Request, actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer_configurator(session, actor)
    state = settings_for(session, actor)
    slots = state.issuers if state else []
    revision = state.revision if state else 0
    ids = [uuid.UUID(value) for value in slots if value]
    default_ids = sorted(default_issuer_ids(session, actor.organization_id), key=str)
    lookup_ids = list({*ids, *default_ids})
    names = dict(session.execute(select(User.id, User.display_name).where(User.id.in_(lookup_ids),
        User.organization_id == actor.organization_id)).all()) if lookup_ids else {}
    profiles = cached_directory_profiles(session, actor, list(names))
    eligible = eligible_issuer_ids(session, actor.organization_id, ids)
    selected = []
    for pid in ids:
        profile = profiles.get(pid) or {}
        selected.append({"id": str(pid), "name": profile.get("name") or names.get(pid, "已失效成员"),
            "employeeNo": profile.get("employee_no") or "", "hasManagementAccess": pid in eligible})
    default_issuers = sorted(
        [
            {
                "id": str(pid),
                "name": (profiles.get(pid) or {}).get("name") or names.get(pid, "管理员"),
                "employeeNo": (profiles.get(pid) or {}).get("employee_no") or "",
            }
            for pid in default_ids
        ],
        key=lambda item: (item["name"], item["employeeNo"], item["id"]),
    )
    return envelope(request, {"revision": revision, "issuers": slots, "selected": selected,
                              "defaultIssuers": default_issuers,
                              "history": issuer_history(session, actor.organization_id, revision)})


@router.get("/experience/permissions/search")
def search_issuer_candidates(request: Request, q: str=Query(min_length=1,max_length=60),
                            actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer_configurator(session, actor)
    if not q.strip():
        fail("请输入成员姓名或工号。")
    result = directory_for(actor).search(q.strip())
    subjects = {p["open_id"]: directory_subject(p["open_id"]) for p in result["items"]}
    bound = dict(session.execute(select(ExternalIdentity.subject, ExternalIdentity.user_id).where(
        ExternalIdentity.provider == "FEISHU", ExternalIdentity.organization_id == actor.organization_id,
        ExternalIdentity.revoked_at.is_(None), ExternalIdentity.subject.in_(subjects.values()))).all()) if subjects else {}
    eligible = eligible_issuer_ids(session, actor.organization_id, list(bound.values()))
    items = []
    for profile in result["items"]:
        open_id = profile["open_id"]
        pid = bound.get(subjects[open_id])
        items.append({"id": str(pid) if pid else None, "openId": open_id, "name": profile["name"],
            "employeeNo": profile.get("employee_no") or "", "hasManagementAccess": pid in eligible,
            "avatar": profile.get("avatar") or "", "jobTitle": profile.get("job_title") or "",
            "departments": profile.get("departments") or [], "departmentPaths": profile.get("department_paths") or []})
    return envelope(request, {**result, "items": items})


@router.post("/experience/permissions")
def configure_issuers(body: SetIssuers, request: Request, actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer_configurator(session, actor)
    row = settings_for(session, actor, lock=True)
    if (row.revision if row else 0) != body.revision:
        fail("配置已被更新，请重新打开后再保存。", 409)
    occupied = [pid for pid in body.issuers if pid is not None]
    if len(set(occupied)) != len(occupied):
        fail("请选择两位不同的发放管理员。")
    eligible = eligible_issuer_ids(session, actor.organization_id, occupied)
    for pid in occupied:
        if pid not in eligible:
            name = session.scalar(select(User.display_name).where(User.id == pid, User.organization_id == actor.organization_id))
            if name:
                fail(f"「{name}」尚未开通管理系统访问权限。请先在「成员认证」中为其开通权限")
            fail("所选成员已失效，请重新搜索选择。")
    before = list(row.issuers) if row and row.issuers else [None, None]
    after = [str(pid) if pid else None for pid in body.issuers]
    if before == after:
        return envelope(request, {"configured": True})
    names = issuer_names(session, actor.organization_id, {pid for pid in before + after if pid})
    names[str(actor.id)] = actor.display_name
    if row is None:
        row = CourseManagementSettings(organization_id=actor.organization_id, revision=0, assignments={}, tags=list(TAGS))
        session.add(row)
    row.issuers = after
    row.revision += 1
    audit(session, request, actor, ISSUER_CHANGE, actor.organization_id, {
        "revision": row.revision, "beforeIssuers": before, "issuers": after, "names": names,
    })
    session.commit()
    return envelope(request, {"configured": True})


def _is_feishu_org(actor: Actor) -> bool:
    settings = get_settings()
    return bool(settings.feishu_app_id and actor.organization_id == settings.feishu_learner_organization_id)


def _format_department(profile: dict[str, Any]) -> str:
    return "、".join(profile.get("department_paths") or profile.get("departments") or [])


def _directory_members_for_org(session: Session, actor: Actor, *, auto_sync: bool = False) -> list[dict[str, Any]]:
    settings = get_settings()
    if not _is_feishu_org(actor):
        return []
    state = session.get(DirectorySync, (actor.organization_id, settings.feishu_app_id))
    if (
        auto_sync
        and (state is None or not state.last_success or state.member_count == 0)
        and settings.app_env != "test"
        and settings.feishu_app_secret
    ):
        try:
            sync_once(directory_for(actor), force=True)
            session.expire_all()
        except Exception:
            pass
    state = session.get(DirectorySync, (actor.organization_id, settings.feishu_app_id))
    if state and state.error_code == "DIRECTORY_PERMISSION_REQUIRED":
        return []
    return list(session.scalars(select(DirectoryMember.profile).where(
        DirectoryMember.organization_id == actor.organization_id,
        DirectoryMember.app_id == settings.feishu_app_id,
    )))


def learner_directory(session: Session, actor: Actor, only=None, *, include_unbound_feishu: bool = False, auto_sync: bool = False):
    """Build the selectable recipient roster combining synced Feishu contacts and local learners."""
    feishu_profiles = _directory_members_for_org(session, actor, auto_sync=auto_sync) if (only is None and include_unbound_feishu) else []
    subject_to_profile = {directory_subject(p["open_id"]): p for p in feishu_profiles if p.get("open_id")}

    # Map active Feishu bindings in this organization to active users.
    feishu_bindings = session.execute(
        select(ExternalIdentity.subject, User.id)
        .join(User, User.id == ExternalIdentity.user_id)
        .where(
            ExternalIdentity.organization_id == actor.organization_id,
            ExternalIdentity.provider == "FEISHU",
            ExternalIdentity.revoked_at.is_(None),
            User.organization_id == actor.organization_id,
            User.status == UserStatus.ACTIVE,
        )
    ).all()
    subject_to_user = {subj: uid for subj, uid in feishu_bindings}
    feishu_user_ids = set(subject_to_user.values())

    people: list[dict[str, Any]] = []
    covered_user_ids: set[uuid.UUID] = set()

    for subj, profile in subject_to_profile.items():
        open_id = profile["open_id"]
        uid = subject_to_user.get(subj)
        if uid is not None:
            covered_user_ids.add(uid)
        emp_no = (profile.get("employee_no") or "").strip()
        people.append({
            "id": str(uid) if uid else None,
            "openId": open_id,
            "key": f"feishu:{open_id}",
            "name": profile.get("name") or "飞书成员",
            "employeeNo": emp_no,
            "department": _format_department(profile),
            "detail": emp_no,
            "jobTitle": profile.get("job_title") or "",
            "isFeishu": True,
        })

    query = select(User).join(RoleAssignment, RoleAssignment.user_id == User.id).where(
        User.organization_id == actor.organization_id,
        User.status == UserStatus.ACTIVE,
        RoleAssignment.organization_id == actor.organization_id,
        RoleAssignment.role == Role.LEARNER,
    )
    if only is not None:
        query = query.where(User.id.in_(only))
    users = session.scalars(query.order_by(User.display_name, User.id)).all()
    remaining_users = [u for u in users if u.id not in covered_user_ids]
    profiles = cached_directory_profiles(session, actor, [u.id for u in remaining_users])
    for user in remaining_users:
        profile = profiles.get(user.id) or {}
        emp_no = (profile.get("employee_no") or "").strip()
        open_id = profile.get("open_id") or None
        people.append({
            "id": str(user.id),
            "openId": open_id,
            "key": f"feishu:{open_id}" if open_id else f"user:{user.id}",
            "name": profile.get("name") or user.display_name,
            "employeeNo": emp_no,
            "department": _format_department(profile),
            "detail": emp_no,
            "jobTitle": profile.get("job_title") or "",
            "isFeishu": user.id in feishu_user_ids,
        })

    people.sort(key=lambda item: (item["name"], item["employeeNo"], item["key"]))
    return people


def _sync_bound_display_names(session: Session, actor: Actor) -> int:
    """Sync local display_name with the latest Feishu directory profile for bound active users."""
    profiles = _directory_members_for_org(session, actor, auto_sync=False)
    if not profiles:
        return 0
    subject_to_name = {
        directory_subject(p["open_id"]): p["name"]
        for p in profiles
        if p.get("open_id") and p.get("name")
    }
    rows = session.execute(
        select(ExternalIdentity.subject, User)
        .join(User, User.id == ExternalIdentity.user_id)
        .where(
            ExternalIdentity.organization_id == actor.organization_id,
            ExternalIdentity.provider == "FEISHU",
            ExternalIdentity.revoked_at.is_(None),
            User.organization_id == actor.organization_id,
            User.status == UserStatus.ACTIVE,
            ExternalIdentity.subject.in_(subject_to_name.keys()),
        )
    ).all()
    updated = 0
    for subj, user in rows:
        latest_name = subject_to_name.get(subj)
        if latest_name and user.display_name != latest_name:
            user.display_name = latest_name
            updated += 1
    return updated


def _directory_info(actor: Actor) -> dict[str, Any]:
    settings = get_settings()
    if not _is_feishu_org(actor):
        return {"enabled": False, "ready": False, "syncing": False, "member_count": 0, "last_updated_at": None}
    info = directory_sync_status(settings)
    return {"enabled": True, **info}


@router.get("/experience")
def read_experience(request: Request, actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer(session, actor)
    learners = learner_directory(session, actor, include_unbound_feishu=True, auto_sync=True)
    query = select(OfflineExperienceGrant).where(
        OfflineExperienceGrant.organization_id == actor.organization_id
    ).order_by(OfflineExperienceGrant.created_at.desc(), OfflineExperienceGrant.id.desc())
    view = {
        "current": {"id": str(actor.id), "name": actor.display_name},
        "canGrant": True,
        "directory": _directory_info(actor),
        "learners": learners,
        "grants": [
            {
                **{k: v for k, v in g.content.items() if k not in {"notified", "notificationReadAt"}},
                "id": str(g.id),
                "batch": g.batch,
                "reason": g.reason,
                "xp": g.xp,
                "points": g.points,
                "time": g.created_at.isoformat(),
            }
            for g in session.scalars(query)
        ],
    }
    return envelope(request, view)


@router.post("/experience/directory/sync")
def sync_experience_directory(request: Request, actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer(session, actor)
    directory = directory_for(actor)
    sync_once(directory, force=True)
    session.expire_all()
    updated = _sync_bound_display_names(session, actor)
    if updated:
        session.commit()
    return envelope(request, {
        "directory": _directory_info(actor),
        "updatedNames": updated,
        "learners": learner_directory(session, actor, include_unbound_feishu=True, auto_sync=False),
    })


@router.post("/experience/cloud-doc")
def import_experience_cloud_doc(body: CloudDocImport, request: Request,
                                actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer(session, actor)
    parsed = read_feishu_cloud_roster(body.url)
    return envelope(request, parsed)


@router.post("/experience/directory")
def match_directory(body: MatchNames, request: Request, actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer(session, actor, lock=True)
    people_all = learner_directory(session, actor, include_unbound_feishu=True, auto_sync=True)
    has_feishu = any(p.get("isFeishu") for p in people_all)
    source = "feishu" if has_feishu else "local"
    source_label = "飞书通讯录及已同步学员档案" if has_feishu else "本地学员及已绑定的飞书成员"

    recipients: dict[str, Any] = {}
    response_payload: dict[str, Any] = {"source": source, "sourceLabel": source_label}

    if body.employeeNos:
        unique_emps = list(dict.fromkeys(emp.strip() for emp in body.employeeNos if emp.strip()))
        by_emp: dict[str, list[dict[str, Any]]] = {}
        for person in people_all:
            emp = (person.get("employeeNo") or "").strip()
            if emp:
                by_emp.setdefault(emp.casefold(), []).append(person)
        emp_matches = []
        for raw_emp in unique_emps:
            norm = raw_emp.casefold()
            candidates = by_emp.get(norm, [])
            if len(candidates) == 1:
                chosen = candidates[0]
                recipients[f"emp:{norm}"] = {
                    "id": chosen["id"],
                    "openId": chosen["openId"],
                    "name": chosen["name"],
                    "employeeNo": chosen["employeeNo"],
                    "department": chosen["department"],
                }
            emp_matches.append({"employeeNo": raw_emp, "candidates": candidates})
        response_payload["employeeMatches"] = emp_matches

    if body.names:
        names = list(dict.fromkeys(body.names))
        groups = {name: [] for name in names}
        for person in people_all:
            if person["name"] in groups:
                groups[person["name"]].append(dict(person))
        for matched_people in groups.values():
            labels = [(p["department"], p["detail"]) for p in matched_people]
            for person, label in zip(matched_people, labels):
                if labels.count(label) > 1:
                    person["indistinguishable"] = True
                else:
                    if person["id"]:
                        recipients[person["id"]] = person["name"]
                    if person.get("openId"):
                        recipients[f"open:{person['openId']}"] = {
                            "id": person["id"],
                            "openId": person["openId"],
                            "name": person["name"],
                            "employeeNo": person.get("employeeNo") or "",
                            "department": person["department"],
                        }
        response_payload["matches"] = [{"name": name, "candidates": matched} for name, matched in groups.items()]

    now = datetime.now(UTC)
    session.execute(delete(ExperienceRosterSnapshot).where(ExperienceRosterSnapshot.expires_at <= now))
    snapshot = ExperienceRosterSnapshot(
        organization_id=actor.organization_id,
        actor_id=actor.id,
        recipients=recipients,
        expires_at=now + timedelta(minutes=30),
    )
    session.add(snapshot)
    session.flush()
    response_payload["snapshotId"] = str(snapshot.id)
    session.commit()
    return envelope(request, response_payload)


@router.post("/experience")
def change_experience(body: Grant, request: Request, actor: Actor=Depends(get_actor), session: Session=Depends(get_db)):
    require_issuer(session, actor, lock=True)
    result = issue_grants(session, actor, body)
    audit(session, request, actor, "experience.granted", actor.organization_id, result)
    session.commit()
    return envelope(request, result)


def _resolve_or_provision_feishu_member(session: Session, actor: Actor, open_id: str) -> tuple[uuid.UUID, dict[str, Any]]:
    settings = get_settings()
    if not _is_feishu_org(actor):
        fail("当前组织未绑定飞书通讯录，无法按飞书成员发放。", 403)
    cached_profile = session.scalar(select(DirectoryMember.profile).where(
        DirectoryMember.organization_id == actor.organization_id,
        DirectoryMember.app_id == settings.feishu_app_id,
        DirectoryMember.open_id == open_id,
    ))
    profile = cached_profile
    if not isinstance(profile, dict) or profile.get("open_id") != open_id:
        profile = directory_for(actor).get_user(open_id)
    subject = directory_subject(open_id)
    identity = session.scalar(select(ExternalIdentity).where(
        ExternalIdentity.organization_id == actor.organization_id,
        ExternalIdentity.provider == "FEISHU",
        ExternalIdentity.subject == subject,
    ).with_for_update())
    latest_name = (profile.get("name") or "").strip() or "飞书成员"
    if identity is not None:
        if identity.revoked_at is not None:
            fail(f"「{latest_name}」的飞书身份已撤销，无法发放。", 409)
        user = session.scalar(select(User).where(
            User.id == identity.user_id,
            User.organization_id == actor.organization_id,
        ).with_for_update())
        if user is None or user.status != UserStatus.ACTIVE:
            fail(f"「{latest_name}」的账号已停用，无法发放。", 409)
        if user.display_name != latest_name:
            user.display_name = latest_name
    else:
        user = User(
            id=uuid.uuid4(),
            organization_id=actor.organization_id,
            display_name=latest_name,
            status=UserStatus.ACTIVE,
        )
        session.add(user)
        session.flush()
        session.add(ExternalIdentity(
            id=uuid.uuid4(),
            organization_id=actor.organization_id,
            user_id=user.id,
            provider="FEISHU",
            subject=subject,
            revision=1,
        ))
    has_learner_role = session.scalar(select(RoleAssignment.id).where(
        RoleAssignment.organization_id == actor.organization_id,
        RoleAssignment.user_id == user.id,
        RoleAssignment.role == Role.LEARNER,
    ))
    if has_learner_role is None:
        session.add(RoleAssignment(
            id=uuid.uuid4(),
            organization_id=actor.organization_id,
            user_id=user.id,
            role=Role.LEARNER,
        ))
    session.flush()
    emp_no = (profile.get("employee_no") or "").strip()
    person = {
        "id": str(user.id),
        "openId": open_id,
        "name": latest_name,
        "employeeNo": emp_no,
        "department": _format_department(profile),
        "detail": emp_no,
    }
    return user.id, person


def issue_grants(session: Session, actor: Actor, body: Grant):
    if body.mode != "list" and (len(body.rows) != 1 or body.snapshotId):
        fail("单人发放仅可选择一位学员。")

    snapshot = None
    if body.mode == "list":
        snapshot = session.scalar(select(ExperienceRosterSnapshot).where(
            ExperienceRosterSnapshot.id == body.snapshotId,
            ExperienceRosterSnapshot.actor_id == actor.id,
            ExperienceRosterSnapshot.organization_id == actor.organization_id,
            ExperienceRosterSnapshot.expires_at > datetime.now(UTC),
        ))
        if not snapshot:
            fail("名单匹配已变更或过期，请重新核对。", 409)

    resolved_rows: list[tuple[GrantRow, uuid.UUID, dict[str, Any]]] = []
    local_lookup_ids = [r.learnerId for r in body.rows if r.learnerId is not None and not r.openId]
    local_recipients = (
        {p["id"]: p for p in learner_directory(session, actor, local_lookup_ids)}
        if local_lookup_ids
        else {}
    )

    for row in body.rows:
        if body.mode == "list":
            assert snapshot is not None
            if row.employeeNo:
                snap_entry = snapshot.recipients.get(f"emp:{row.employeeNo.strip().casefold()}")
                if not isinstance(snap_entry, dict):
                    fail(f"工号 {row.employeeNo} 不存在或未通过核对，请先核对名单。", 409)
                if row.openId and snap_entry.get("openId") != row.openId:
                    fail("名单匹配已变更或过期，请重新核对。", 409)
                if row.learnerId and snap_entry.get("id") and snap_entry.get("id") != str(row.learnerId):
                    fail("名单匹配已变更或过期，请重新核对。", 409)
                open_id = row.openId or snap_entry.get("openId")
                if open_id:
                    uid, person = _resolve_or_provision_feishu_member(session, actor, open_id)
                elif snap_entry.get("id"):
                    uid = uuid.UUID(snap_entry["id"])
                    person = local_recipients.get(str(uid)) or next(
                        (p for p in learner_directory(session, actor, [uid]) if p["id"] == str(uid)),
                        None,
                    )
                    if not person:
                        fail("部分学员已停用或不属于当前组织。", 409)
                else:
                    fail(f"工号 {row.employeeNo} 对应账号不可用。", 409)
                if person["employeeNo"].casefold() != row.employeeNo.strip().casefold():
                    fail("通讯录工号信息已变更，请重新核对名单。", 409)
                resolved_rows.append((row, uid, person))
                continue

            # Legacy name-based snapshot path (backward compatible with existing suite)
            if row.openId and not row.learnerId:
                snap_entry = snapshot.recipients.get(f"open:{row.openId}")
                if not isinstance(snap_entry, dict) or not row.name or snap_entry.get("name") != row.name:
                    fail("名单匹配已变更或过期，请重新核对。", 409)
                uid, person = _resolve_or_provision_feishu_member(session, actor, row.openId)
                if person["name"] != row.name:
                    fail("名单匹配已变更或过期，请重新核对。", 409)
                resolved_rows.append((row, uid, person))
                continue

            if row.learnerId is None:
                fail("名单匹配已变更或过期，请重新核对。", 409)
            person = local_recipients.get(str(row.learnerId))
            if not person:
                fail("部分学员已停用或不属于当前组织。", 409)
            if not row.name or snapshot.recipients.get(str(row.learnerId)) != row.name or person["name"] != row.name:
                fail("名单匹配已变更或过期，请重新核对。", 409)
            resolved_rows.append((row, row.learnerId, person))
        else:
            if row.openId:
                uid, person = _resolve_or_provision_feishu_member(session, actor, row.openId)
                resolved_rows.append((row, uid, person))
            elif row.learnerId is not None:
                person = local_recipients.get(str(row.learnerId))
                if not person:
                    fail("部分学员已停用或不属于当前组织。", 409)
                if person.get("name") and session.get(User, row.learnerId):
                    u = session.get(User, row.learnerId)
                    if u and u.display_name != person["name"]:
                        u.display_name = person["name"]
                resolved_rows.append((row, row.learnerId, person))
            else:
                fail("请选择有效的发放对象。")

    ids = [uid for _, uid, _ in resolved_rows]
    if len(set(ids)) != len(ids):
        fail("同一名单中不能重复发放给同一位学员。")

    # Staff requests already lock their own user row; the organization lock serializes
    # batches without locking another staff member who is also receiving XP.
    for principal_id in sorted(ids):
        lock_learning_round(session, principal_id, wait=False)
    owners = inherited_learner_ids(session, actor.organization_id, ids)
    previous = {
        g.user_id: g
        for g in session.scalars(select(OfflineExperienceGrant).where(
            OfflineExperienceGrant.organization_id == actor.organization_id,
            OfflineExperienceGrant.batch == body.batch,
            OfflineExperienceGrant.user_id.in_(set(ids) | set(owners.values())),
        ))
    }
    pending = []
    total = 0
    for row, uid, person in resolved_rows:
        if (row.xp is None) == (row.points is None) or (body.mode == "list" and row.points is None):
            fail("单人发放请选择一种单位，名单导入需填写线下积分。")
        xp = row.xp if row.xp is not None else row.points * 10
        total += xp
        if total > MAX_SAFE_INTEGER:
            fail("本批次经验合计超出可用范围。")
        record_id = owners.get(uid, uid)
        existing = previous.get(record_id) or previous.get(uid)
        if existing:
            if (existing.xp, existing.points, existing.reason) != (xp, row.points, body.reason):
                fail("该学员在此批次已有不同的金额或事由，请核对记录。", 409)
            continue
        pending.append(OfflineExperienceGrant(
            organization_id=actor.organization_id,
            user_id=record_id,
            issuer_id=actor.id,
            xp=xp,
            points=row.points,
            batch=body.batch,
            reason=body.reason,
            content={
                "name": person["name"],
                "employeeNo": person.get("employeeNo") or "",
                "department": person["department"],
                "by": actor.display_name,
                "notified": True,
            },
        ))
    session.add_all(pending)
    return {"added": len(pending), "skipped": len(resolved_rows) - len(pending)}
