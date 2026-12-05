"""Post a verified exchange to its employee's official Feishu points summary."""
import re
from datetime import UTC, datetime, timedelta
import math
from uuid import UUID

from journey_api.feishu_mall_exchange import EPOCH, FIELD_NAMES, OPEN_ID, _conflict, _text, _verify_record
from journey_api.novice_economy import XP_PER_MALL_POINT


ACCOUNT = "Journey 入账账户"
POSTED = "Journey 已记账积分"
POSTING_FIELDS = (ACCOUNT, POSTED)
EMPLOYEE = "人员"
ACCOUNT_ID = "Journey 账户行号"
COMPONENT = "Journey 兑换积分"
EARNED = "累计获得的积分"
AVAILABLE = "可用积分"
RECORD_ID = re.compile(r"rec[A-Za-z0-9]{1,100}")


def _table(settings, table_id):
    return f"/bitable/v1/apps/{settings.feishu_mall_base_token}/tables/{table_id}"


def _items(gateway, path, params, *, body=None):
    """Fail closed on partial pages, including a changed total during pagination."""
    params = dict(params)
    tokens = set()
    expected_total = None
    count = 0
    while True:
        page = gateway.app_data(path, params, body=body)
        if not isinstance(page, dict) or type(page.get("has_more")) is not bool:
            raise _conflict()
        if "total" in page:
            total = page["total"]
            if type(total) is not int or total < 0 or (expected_total is not None and expected_total != total):
                raise _conflict()
            expected_total = total
        items = page.get("items")
        if items is None and expected_total == 0 and not page["has_more"]:
            items = []
        if not isinstance(items, list):
            raise _conflict()
        for item in items:
            if not isinstance(item, dict):
                raise _conflict()
            yield item
        count += len(items)
        if not page["has_more"]:
            if expected_total is not None and expected_total != count:
                raise _conflict()
            return
        token = page.get("page_token")
        if not items or not isinstance(token, str) or not token or token in tokens:
            raise _conflict()
        tokens.add(token)
        params["page_token"] = token


def _fields(gateway, path):
    result = {}
    for item in _items(gateway, path + "/fields", {"page_size": 100}):
        name = item.get("field_name")
        if not name or name in result or not re.fullmatch(r"fld[A-Za-z0-9]+", item.get("field_id", "")):
            raise _conflict()
        result[name] = item
    return result


def _expression(field):
    value = (field.get("property") or {}).get("formula_expression")
    if field.get("type") != 20 or not isinstance(value, str):
        raise _conflict()
    return re.sub(r"\s+", "", value)


def _positive_addend(expression, reference):
    """Accept one whole additive term, including inside a parenthesized subtotal."""
    if expression.count(reference) != 1:
        return False
    # Quoted Feishu literals can contain operator or parenthesis characters.
    expression = re.sub(r'''"(?:\\.|""|[^"\\])*"|'(?:\\.|''|[^'\\])*' ''',
                        "literal", expression, flags=re.VERBOSE)
    while expression != reference:
        depth = 0
        cut = 0
        sign = "+"
        containing = None
        enclosing = expression.startswith("(")
        for index, character in enumerate(expression):
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth < 0:
                    return False
                if depth == 0 and index < len(expression) - 1:
                    enclosing = False
            elif depth == 0 and character in "+-":
                term = expression[cut:index]
                if reference in term:
                    containing = (sign, term)
                cut, sign = index + 1, character
        if depth:
            return False
        if cut:
            if reference in expression[cut:]:
                containing = (sign, expression[cut:])
            if containing is None or containing[0] != "+":
                return False
            expression = containing[1]
        elif enclosing and expression.endswith(")"):
            expression = expression[1:-1]
        else:
            return False
    return True


def verify_ledger_schema(settings, gateway):
    """Verify both company balance formulas and the exact source/account filter before posting."""
    summary_id = settings.feishu_mall_summary_table_id
    source_id = settings.feishu_mall_table_id
    source = _fields(gateway, _table(settings, source_id))
    summary = _fields(gateway, _table(settings, summary_id))
    if (source.get(ACCOUNT, {}).get("type") != 1 or source.get(POSTED, {}).get("type") != 2
            or summary.get(EMPLOYEE, {}).get("type") != 11
            or (summary[EMPLOYEE].get("property") or {}).get("multiple") is True
            or _expression(summary.get(ACCOUNT_ID, {})) != "RECORD_ID()"):
        raise _conflict()

    def field_ref(name):
        field = summary.get(name)
        if not field:
            raise _conflict()
        return f"bitable::$table[{summary_id}].$field[{field['field_id']}]"

    qualifier = f"bitable::$table[{source_id}]"
    source_key = source[ACCOUNT]["field_id"]
    amount_id = source[POSTED]["field_id"]
    component = f"{qualifier}.FILTER(CurrentValue.$column[{source_key}]={field_ref(ACCOUNT_ID)}).$column[{amount_id}]"
    if _expression(summary.get(COMPONENT, {})) != component + ".LISTCOMBINE().SUM()+0":
        raise _conflict()
    for name in (EARNED, AVAILABLE):
        field = summary.get(name, {})
        if not _positive_addend(_expression(field), field_ref(COMPONENT)):
            raise _conflict()


def _search(gateway, path, fields, field, operator, value, page_size):
    body = {"field_names": list(fields), "filter": {"conjunction": "and", "conditions": [
        {"field_name": field, "operator": operator, "value": [value]}]}}
    return _items(gateway, path + "/records/search", {"user_id_type": "open_id", "page_size": page_size}, body=body)


def _single(records):
    first = next(records, None)
    if first is None or next(records, None) is not None:
        raise _conflict()
    return first


def _formula_value(value):
    if isinstance(value, dict):
        if value.get("type") not in (1, 2) or not isinstance(value.get("value"), list) or len(value["value"]) != 1:
            raise _conflict()
        value = value["value"][0]
        if isinstance(value, dict) and value.get("type") == "text":
            value = value.get("text")
    return value


def _number(value):
    if isinstance(value, dict) and value.get("type") != 2:
        raise _conflict()
    value = _formula_value(value)
    if type(value) not in (int, float) or not math.isfinite(value):
        raise _conflict()
    return value


def _is_person(value, open_id):
    return isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict) and value[0].get("id") == open_id


def find_employee_summary(settings, gateway, open_id):
    if not isinstance(open_id, str) or not OPEN_ID.fullmatch(open_id):
        raise _conflict()
    path = _table(settings, settings.feishu_mall_summary_table_id)
    names = (EMPLOYEE, ACCOUNT_ID, COMPONENT, EARNED, AVAILABLE)
    row = _single(_search(gateway, path, names, EMPLOYEE, "contains", open_id, 2))
    fields = row.get("fields")
    record_id = row.get("record_id")
    if (not isinstance(fields, dict) or not isinstance(record_id, str) or not RECORD_ID.fullmatch(record_id)
            or not _is_person(fields.get(EMPLOYEE), open_id)
            or _formula_value(fields.get(ACCOUNT_ID)) != record_id):
        raise _conflict()
    for name in (COMPONENT, EARNED, AVAILABLE):
        _number(fields.get(name))
    return row


def _blank_text(value):
    return "" if value is None else _text(value)


def _posting(fields, account_id, points):
    account = _blank_text(fields.get(ACCOUNT))
    amount = fields.get(POSTED)
    paid = fields.get("到账时间")
    receipt = _blank_text(fields.get("入账凭证"))
    if not account and amount is None and paid is None and not receipt:
        return False
    if (account != account_id or type(amount) not in (int, float) or amount != points
            or type(paid) is not int or paid <= 0 or paid < fields["兑换时间"]
            or fields["到账状态"] == "入账失败" or (fields["到账状态"] == "待入账" and receipt)):
        raise _conflict()
    return True


def _verify_projection(gateway, path, summary, expected, source_record, posted):
    account = summary["record_id"]
    open_id = expected["兑换员工"][0]["id"]
    order = expected["兑换单号"]
    rows = _search(gateway, path, (*FIELD_NAMES, *POSTING_FIELDS), ACCOUNT, "is", account, 100)
    seen_orders, seen_rows = set(), set()
    total = 0
    for row in rows:
        values = row.get("fields")
        if not isinstance(values, dict):
            raise _conflict()
        number = _text(values.get("兑换单号"))
        try:
            order_id = UUID(number)
        except ValueError:
            raise _conflict() from None
        rid = row.get("record_id")
        points = values.get("兑换积分")
        spent = values.get("消耗经验")
        if (order_id.version != 4 or str(order_id) != number or number in seen_orders
                or not isinstance(rid, str) or not RECORD_ID.fullmatch(rid) or rid in seen_rows
                or not _is_person(values.get("兑换员工"), open_id)
                or type(points) not in (int, float) or not 0 < points <= 2**53 - 1 or points != int(points)
                or type(spent) not in (int, float) or spent != points * XP_PER_MALL_POINT
                or type(values.get("兑换时间")) not in (int, float) or values["兑换时间"] <= 0
                or values.get("到账状态") not in ("已入账", "待入账") or not _posting(values, account, points)):
            raise _conflict()
        if number == order or rid == source_record["record_id"]:
            _verify_record(row, expected, source_record["record_id"])
            if values["到账时间"] != source_record["fields"].get("到账时间"):
                raise _conflict()
        seen_orders.add(number)
        seen_rows.add(rid)
        total += int(points)
    if ((order in seen_orders) != posted or (source_record["record_id"] in seen_rows) != posted
            or total != _number(summary["fields"].get(COMPONENT))):
        raise _conflict()


def settle_verified_order(settings, gateway, record, expected, result, readback=None):
    """Called for a unique UUID search result under the worker's delivery row lock."""
    rid = result.record_id
    fields = record["fields"]
    if expected["消耗经验"] != expected["兑换积分"] * XP_PER_MALL_POINT:
        raise _conflict()
    if result.status == "failed":
        if (_blank_text(fields.get(ACCOUNT)) or fields.get(POSTED) is not None
                or (readback is not None and readback.stage in ("posted", "acknowledged"))):
            raise _conflict()
        return result
    verify_ledger_schema(settings, gateway)
    summary = find_employee_summary(settings, gateway, expected["兑换员工"][0]["id"])
    posted = _posting(fields, summary["record_id"], expected["兑换积分"])
    source = _table(settings, settings.feishu_mall_table_id)
    _verify_projection(gateway, source, summary, expected, record, posted)
    receipt = f"feishu:{settings.feishu_mall_table_id}:{rid}"
    if result.status == "credited":
        if not posted or result.receipt != receipt:
            raise _conflict()
        return result
    if readback is not None and (readback.stage == "acknowledged" or (readback.stage == "posted" and not posted)):
        # A stale search or formula read may still describe the state before our
        # last successful write. Yield to the queue; never rewrite from that read.
        return result
    if posted:
        update = {"到账状态": "已入账", "入账凭证": receipt}
    else:
        paid_at = (datetime.now(UTC) - EPOCH) // timedelta(milliseconds=1)
        update = {ACCOUNT: summary["record_id"], POSTED: expected["兑换积分"], "到账时间": paid_at}
    gateway.app_data(source + "/records/" + rid, {"user_id_type": "open_id"}, method="PUT",
                     body={"fields": update}, retry_transport=False)
    if readback is not None:
        readback.stage = "acknowledged" if posted else "posted"
    # A write response is not a settlement receipt. The next reconciliation reads the
    # original by UUID, its full employee projection, and both recomputed balances.
    return result
