"""Deliver and reconcile exchanges through the configured company ledger application."""
import hmac
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from journey_api.config import get_settings
from journey_api.directory_cache_models import DirectoryMember
from journey_api.errors import ApiError
from journey_api.feishu_directory import contact_status_allows_access, get_directory, get_mall_gateway
from journey_api.identity import credential_hash


@dataclass(frozen=True)
class ExchangeRecord:
    record_id: str
    status: Literal["pending", "credited", "failed"]
    receipt: str | None
    credited_at: datetime | None


@dataclass
class NativeReadback:
    """Last write issued for this locked order during one bounded reconciliation."""
    stage: Literal["created", "posted", "acknowledged"] | None = None


FIELD_NAMES = ("兑换单号", "兑换员工", "消耗经验", "兑换积分", "兑换时间", "到账状态", "到账时间", "入账凭证")
OPEN_ID = re.compile(r"ou_[A-Za-z0-9_-]{1,170}")
UNION_ID = re.compile(r"on_[A-Za-z0-9_-]{1,170}")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Explicit permission, schema and input rejections from the single-record create API.
# Timeouts, repeated-request errors, internal errors and UUID conflicts are ambiguous.
CREATE_REJECTED_CODES = {1254000, 1254001, 1254003, 1254004, 1254009, 1254015, 1254037,
                         1254040, 1254041, 1254044, 1254045, 1254060, 1254061, 1254062,
                         1254064, 1254066, 1254302, 1254304, 1254306, 99991400, 99991672, 99991676}


def _mapping_unavailable() -> ApiError:
    return ApiError(409, "MALL_EXCHANGE_MEMBER_UNAVAILABLE",
                    "无法核对积分机器人中的飞书员工，请联系管理员检查应用归属和通讯录可见范围。")


def _exchange_contact(gateway, id_type: str, identifier: str) -> dict:
    # Callers validate the prefix and URL-safe alphabet before constructing this path.
    try:
        data = gateway.app_data(f"/contact/v3/users/{identifier}", {"user_id_type": id_type})
    except ApiError as exc:
        raise ApiError(503, "MALL_EXCHANGE_MEMBER_LOOKUP_UNAVAILABLE",
                       "飞书暂时无法核对兑换员工，请检查两个应用的通讯录权限和员工可见范围。",
                       retryable=exc.retryable, details=exc.details) from None
    user = data.get("user") if isinstance(data, dict) else None
    if (not isinstance(user, dict) or user.get(id_type) != identifier
            or not contact_status_allows_access(user, require_activation=False)):
        raise _mapping_unavailable()
    return user


def _writer_open_id(settings, login_open_id: str) -> str:
    if not settings.feishu_mall_app_id or settings.feishu_mall_app_id == settings.feishu_app_id:
        return login_open_id
    # Union IDs are shared by internal apps of the same developer organization.
    # Verify both sides with their own tenant token before reserving XP.
    login_user = _exchange_contact(get_directory(), "open_id", login_open_id)
    union_id = login_user.get("union_id")
    if not isinstance(union_id, str) or not UNION_ID.fullmatch(union_id):
        raise _mapping_unavailable()
    writer_user = _exchange_contact(get_mall_gateway(settings), "union_id", union_id)
    writer_open_id = writer_user.get("open_id")
    if login_user.get("user_id") and writer_user.get("user_id") and login_user["user_id"] != writer_user["user_id"]:
        raise _mapping_unavailable()
    if (not isinstance(writer_open_id, str) or not OPEN_ID.fullmatch(writer_open_id)
            or writer_open_id == login_open_id):
        raise _mapping_unavailable()
    return writer_open_id


def resolve_exchange_open_id(session: Session, organization_id: UUID, subject: str) -> str:
    """Return the ledger writer's Open ID for the authenticated OAuth subject."""
    settings = get_settings()
    if organization_id == settings.feishu_learner_organization_id and re.fullmatch(r"[a-f0-9]{64}", subject or ""):
        open_ids = session.scalars(select(DirectoryMember.open_id).where(
            DirectoryMember.organization_id == organization_id,
            DirectoryMember.app_id == settings.feishu_app_id,
        ))
        purpose = f"external:FEISHU:{settings.feishu_app_id}"
        for open_id in open_ids:
            digest = credential_hash(settings.identity_subject_secret, purpose, open_id)
            if hmac.compare_digest(digest, subject) and OPEN_ID.fullmatch(open_id):
                return _writer_open_id(settings, open_id)
    raise ApiError(409, "MALL_EXCHANGE_MEMBER_UNAVAILABLE",
                   "无法核对当前飞书员工，请联系管理员同步公司通讯录后再兑换。")


def _conflict():
    return ApiError(409, "MALL_EXCHANGE_RECORD_CONFLICT", "飞书兑换记录待核对，请联系积分管理员。")


def _text(value) -> str:
    # Search returns rich text runs. Create may return a plain string.
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(part, dict) and part.get("type") == "text"
                                       and isinstance(part.get("text"), str) for part in value):
        return "".join(part["text"] for part in value)
    raise _conflict()


def _verify_record(record, expected, previous_id) -> ExchangeRecord:
    if not isinstance(record, dict) or not isinstance(record.get("fields"), dict):
        raise _conflict()
    fields = record["fields"]
    record_id = record.get("record_id")
    if (not isinstance(record_id, str) or not re.fullmatch(r"rec[A-Za-z0-9]{1,100}", record_id)
            or (previous_id is not None and record_id != previous_id)
            or _text(fields.get("兑换单号")) != expected["兑换单号"]):
        raise _conflict()
    people = fields.get("兑换员工")
    if (not isinstance(people, list) or len(people) != 1 or not isinstance(people[0], dict)
            or people[0].get("id") != expected["兑换员工"][0]["id"]):
        raise _conflict()
    for name in ("消耗经验", "兑换积分", "兑换时间"):
        if type(fields.get(name)) not in (int, float) or fields[name] != expected[name]:
            raise _conflict()

    status = fields.get("到账状态")
    raw_receipt = fields.get("入账凭证")
    receipt = None if raw_receipt is None else (_text(raw_receipt).strip() or None)
    paid_ms = fields.get("到账时间")
    if status == "待入账":
        return ExchangeRecord(record_id, "pending", None, None)
    if status == "入账失败" and paid_ms is None and receipt is None:
        return ExchangeRecord(record_id, "failed", None, None)
    if status == "已入账" and type(paid_ms) is int and paid_ms > 0 and receipt:
        try:
            paid_at = EPOCH + timedelta(milliseconds=paid_ms)
        except OverflowError:
            raise _conflict() from None
        return ExchangeRecord(record_id, "credited", receipt, paid_at)
    raise _conflict()


def sync_exchange_record(*, exchange_id: UUID, open_id: str, points: int, spent_xp: int,
                         created_at: datetime, before_create: Callable[[], bool],
                         record_id: str | None = None, readback: NativeReadback | None = None) -> ExchangeRecord:
    """Consume a durable create permit before sending. All subsequent ambiguous attempts are read-only."""
    settings = get_settings()
    if not settings.feishu_mall_exchange_enabled:
        raise ApiError(503, "MALL_EXCHANGE_SYNC_DISABLED", "飞书积分同步尚未启用。")
    if (exchange_id.version != 4 or not OPEN_ID.fullmatch(open_id)
            or any(type(n) is not int or not 0 < n <= 2**53 - 1 for n in (spent_xp, points))):
        raise _conflict()
    if created_at.tzinfo is None:  # SQLite drops the timezone of UTC server timestamps.
        created_at = created_at.replace(tzinfo=UTC)
    milliseconds = (created_at - EPOCH) // timedelta(milliseconds=1)
    fields = {"兑换单号": str(exchange_id), "兑换员工": [{"id": open_id}],
              "消耗经验": spent_xp, "兑换积分": points, "兑换时间": milliseconds, "到账状态": "待入账"}
    path = f"/bitable/v1/apps/{settings.feishu_mall_base_token}/tables/{settings.feishu_mall_table_id}/records"
    gateway = get_mall_gateway(settings)
    summary_id = getattr(settings, "feishu_mall_summary_table_id", "")
    search_fields = FIELD_NAMES
    if summary_id:
        from journey_api import feishu_points_ledger
        search_fields += feishu_points_ledger.POSTING_FIELDS
    creating = False
    try:
        matches = gateway.app_data(path + "/search", {"user_id_type": "open_id", "page_size": 2}, body={
            "field_names": list(search_fields),
            "filter": {"conjunction": "and", "conditions": [
                {"field_name": "兑换单号", "operator": "is", "value": [str(exchange_id)]}]},
        })
        if not isinstance(matches, dict) or matches.get("has_more") is not False:
            raise _conflict()
        items = matches.get("items")
        if items is None and type(matches.get("total")) is int and matches["total"] == 0:
            items = []
        if (not isinstance(items, list) or len(items) > 1
                or ("total" in matches and matches["total"] != len(items))):
            raise _conflict()
        if items:
            record = items[0]
        elif record_id is not None:
            # A previously observed row was deleted, hidden or changed. Never recreate it.
            raise _conflict()
        else:
            if not before_create():
                raise ApiError(503, "MALL_EXCHANGE_AWAITING_RECORD", "兑换单已发起，正在等待积分表返回记录。",
                               retryable=True)
            creating = True
            response = gateway.app_data(path, {"user_id_type": "open_id", "client_token": str(exchange_id)},
                                        body={"fields": fields}, retry_transport=False)
            record = response.get("record") if isinstance(response, dict) else None
    except ApiError as exc:
        if exc.code in {"MALL_EXCHANGE_RECORD_CONFLICT", "MALL_EXCHANGE_AWAITING_RECORD"}:
            raise
        if creating and (exc.details.get("provider_code") in CREATE_REJECTED_CODES or
                         (exc.code == "DIRECTORY_BUSY" and exc.details.get("http_status") == 429)):
            raise ApiError(503, "MALL_EXCHANGE_CREATE_REJECTED", "飞书拒绝新增兑换记录，请检查表格配置或写入权限。",
                           details=exc.details, retryable=True) from None
        # Timeouts, idempotency conflicts and access errors cannot establish settlement.
        raise ApiError(503, "MALL_EXCHANGE_SYNC_UNAVAILABLE", "暂时无法核对飞书积分表，系统将重试。",
                       retryable=True, details=exc.details) from None
    result = _verify_record(record, fields, record_id)
    if summary_id:
        if creating:
            # A create response cannot prove there is exactly one order with this UUID.
            if result.status != "pending":
                raise _conflict()
            if readback is not None:
                readback.stage = "created"
        else:
            return feishu_points_ledger.settle_verified_order(settings, gateway, record, fields, result, readback)
    return result
