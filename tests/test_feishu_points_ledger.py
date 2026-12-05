from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from journey_api import feishu_mall_exchange as exchange
from journey_api import feishu_points_ledger as ledger
from journey_api.errors import ApiError


class CompanyLedger:
    def __init__(self):
        self.settings = SimpleNamespace(feishu_mall_exchange_enabled=True, feishu_mall_base_token="base",
                                        feishu_mall_table_id="tblOrders", feishu_mall_summary_table_id="tblStaff")
        self.order_id = uuid4()
        self.exchange_time = datetime(2026, 1, 1, tzinfo=UTC)
        self.order = {"record_id": "recOrder", "fields": {
            "兑换单号": str(self.order_id), "兑换员工": [{"id": "ou_employee"}], "消耗经验": 200, "兑换积分": 20,
            "兑换时间": int(self.exchange_time.timestamp() * 1000), "到账状态": "待入账",
        }}
        self.intake = [self.order]
        self.staff = [{"record_id": "recStaff", "fields": {
            ledger.EMPLOYEE: [{"id": "ou_employee"}], ledger.ACCOUNT_ID: {"type": 1, "value": [
                {"type": "text", "text": "recStaff"}]},
        }}]
        self.writes = []
        self.lost_response = False
        self.summary_delay = False
        self.paginate = False
        self.schema = self.make_schema()

    @staticmethod
    def make_schema():
        names = ("原收益", "其他消费", ledger.EMPLOYEE, ledger.ACCOUNT_ID, ledger.COMPONENT, ledger.EARNED, ledger.AVAILABLE)
        summary = {n: {"field_name": n, "field_id": f"fld{i}", "type": 2} for i, n in enumerate(names)}
        summary[ledger.EMPLOYEE]["type"] = 11
        source = [{"field_name": ledger.ACCOUNT, "field_id": "fldAccount", "type": 1},
                  {"field_name": ledger.POSTED, "field_id": "fldPosted", "type": 2}]
        def ref(name):
            return f"bitable::$table[tblStaff].$field[{summary[name]['field_id']}]"
        def formula(name, expression):
            summary[name].update(type=20, property={"formula_expression": expression})
        formula(ledger.ACCOUNT_ID, "RECORD_ID()")
        formula(ledger.COMPONENT, "bitable::$table[tblOrders].FILTER(CurrentValue.$column[fldAccount] = "
                + ref(ledger.ACCOUNT_ID) + ").$column[fldPosted].LISTCOMBINE().SUM()+0")
        earned = ref("原收益") + "+" + ref(ledger.COMPONENT)
        formula(ledger.EARNED, earned)
        formula(ledger.AVAILABLE, "(" + earned + ")-" + ref("其他消费"))
        return {"tblOrders": source, "tblStaff": list(summary.values())}

    def app_data(self, path, params, *, body=None, method=None, retry_transport=True):
        table = path.split("/tables/")[1].split("/")[0]
        if path.endswith("/fields"):
            items = self.schema[table]
        elif method == "PUT":
            assert path.endswith("/records/recOrder") and not retry_transport
            self.writes.append(deepcopy(body["fields"]))
            self.order["fields"].update(deepcopy(body["fields"]))
            if self.lost_response:
                self.lost_response = False
                raise ApiError(503, "DIRECTORY_BUSY", "timeout")
            return {"record": deepcopy(self.order)}
        else:
            assert path.endswith("/records/search")
            condition, = body["filter"]["conditions"]
            key, = condition["value"]
            field = condition["field_name"]
            if table == "tblStaff":
                assert field == ledger.EMPLOYEE and key == "ou_employee"
                assert set(body["field_names"]) == {ledger.EMPLOYEE, ledger.ACCOUNT_ID, ledger.COMPONENT,
                                                    ledger.EARNED, ledger.AVAILABLE}
                items = deepcopy(self.staff)
                for row in items:
                    points = sum(r["fields"].get(ledger.POSTED, 0) for r in self.intake
                                 if r["fields"].get(ledger.ACCOUNT) == row["record_id"])
                    displayed = 0 if self.summary_delay else points
                    for name, value in ((ledger.COMPONENT, displayed), (ledger.EARNED, 529 + displayed),
                                        (ledger.AVAILABLE, 329 + displayed)):
                        row["fields"][name] = {"type": 2, "value": [value]}
            else:
                items = [r for r in self.intake if r["fields"].get(field) == key]
                if field == ledger.ACCOUNT and self.paginate and len(items) > 1:
                    more = "page_token" not in params
                    return {"items": deepcopy(items[:1] if more else items[1:]), "total": len(items),
                            "has_more": more, "page_token": "second"}
        return {"items": deepcopy(items), "total": len(items), "has_more": False}

    def reconcile(self, readback=None):
        return exchange.sync_exchange_record(exchange_id=self.order_id, open_id="ou_employee", points=20, spent_xp=200,
                                             created_at=self.exchange_time, record_id="recOrder",
                                             before_create=lambda: pytest.fail("must use the original record"),
                                             readback=readback)


@pytest.fixture
def company(monkeypatch):
    company = CompanyLedger()
    monkeypatch.setattr(exchange, "get_settings", lambda: company.settings)
    monkeypatch.setattr(exchange, "get_mall_gateway", lambda _: company)
    return company


def test_original_order_is_posted_once_and_reads_back_actual_receipt(company):
    company.lost_response = True
    with pytest.raises(ApiError):
        company.reconcile()
    first, = company.writes
    assert first == {ledger.ACCOUNT: "recStaff", ledger.POSTED: 20, "到账时间": first["到账时间"]}
    assert first["到账时间"] > company.order["fields"]["兑换时间"]
    company.summary_delay = True
    with pytest.raises(ApiError):
        company.reconcile()
    assert company.writes == [first]
    company.summary_delay = False
    company.lost_response = True
    with pytest.raises(ApiError):
        company.reconcile()
    result = company.reconcile()
    assert result.status == "credited" and result.receipt == "feishu:tblOrders:recOrder"
    assert int(result.credited_at.timestamp() * 1000) == first["到账时间"]
    assert company.reconcile() == result and len(company.writes) == 2


@pytest.mark.parametrize("fault", ["no_staff", "two_staff", "redirected_person", "redirected_id", "duplicate_order",
                                  "wrong_source_amount", "wrong_rollup", "wrong_earned", "wrong_available",
                                  "incomplete_post", "prior_payment", "preexisting_receipt", "failed_after_post"])
def test_conflict_never_posts_or_releases_experience(company, fault):
    fields = company.order["fields"]
    if fault == "no_staff":
        company.staff.clear()
    elif fault == "two_staff":
        company.staff.append(deepcopy(company.staff[0]))
    elif fault == "redirected_person":
        company.staff[0]["fields"][ledger.EMPLOYEE] = [{"id": "ou_other"}]
    elif fault == "redirected_id":
        company.staff[0]["fields"][ledger.ACCOUNT_ID] = "recOther"
    elif fault == "duplicate_order":
        company.intake.append(deepcopy(company.order))
    elif fault == "wrong_source_amount":
        fields["消耗经验"] = 201
    elif fault.startswith("wrong_"):
        name = {"wrong_rollup": ledger.COMPONENT, "wrong_earned": ledger.EARNED, "wrong_available": ledger.AVAILABLE}[fault]
        field = next(f for f in company.schema["tblStaff"] if f["field_name"] == name)
        field["property"]["formula_expression"] = "0"
    elif fault == "incomplete_post":
        fields[ledger.ACCOUNT] = "recStaff"
    elif fault == "prior_payment":
        fields["到账时间"] = fields["兑换时间"]
    elif fault == "preexisting_receipt":
        fields["入账凭证"] = "other-wallet-receipt"
    else:
        fields.update({ledger.ACCOUNT: "recStaff", ledger.POSTED: 20, "到账状态": "入账失败"})
    with pytest.raises(ApiError):
        company.reconcile()
    assert not company.writes


def test_projection_counts_distinct_equal_amounts_and_rejects_duplicate_order_across_pages(company):
    company.paginate = True
    assert company.reconcile().status == "pending"
    other = deepcopy(company.order)
    other["record_id"] = "recOther"
    other["fields"]["兑换单号"] = str(uuid4())
    company.intake.append(other)
    assert company.reconcile().status == "pending"
    assert company.reconcile().status == "credited"
    duplicate = deepcopy(other)
    duplicate["record_id"] = "recDuplicate"
    company.intake.append(duplicate)
    with pytest.raises(ApiError):
        company.reconcile()
    assert len(company.writes) == 2


def test_stale_reads_after_each_successful_native_write_do_not_resend_it(company):
    readback = exchange.NativeReadback()
    original = deepcopy(company.order["fields"])
    assert company.reconcile(readback).status == "pending" and readback.stage == "posted"
    posted = deepcopy(company.order["fields"])
    company.order["fields"] = original
    assert company.reconcile(readback).status == "pending"
    assert len(company.writes) == 1
    # A regressing source must not undo an already-issued official posting.
    original["到账状态"] = "入账失败"
    with pytest.raises(ApiError):
        company.reconcile(readback)
    company.order["fields"] = deepcopy(posted)
    assert company.reconcile(readback).status == "pending" and readback.stage == "acknowledged"
    confirmed = deepcopy(company.order["fields"])
    company.order["fields"] = posted
    assert company.reconcile(readback).status == "pending"
    assert len(company.writes) == 2
    company.order["fields"] = confirmed
    assert company.reconcile(readback).status == "credited"
    assert confirmed["到账时间"] == posted["到账时间"]


def test_new_record_waits_for_unique_search_and_a_duplicate_create_echo_cannot_post(company, monkeypatch):
    first = deepcopy(company.order)
    company.intake.clear()
    lookup = company.app_data

    def app_data(path, params, *, body=None, **kwargs):
        if path.endswith("/records") and "client_token" in params:
            duplicate = deepcopy(first)
            duplicate["record_id"] = "recSecond"
            company.intake.extend([first, duplicate])
            return {"record": deepcopy(first)}
        return lookup(path, params, body=body, **kwargs)

    monkeypatch.setattr(company, "app_data", app_data)
    result = exchange.sync_exchange_record(exchange_id=company.order_id, open_id="ou_employee", points=20,
        spent_xp=200, created_at=company.exchange_time, before_create=lambda: True)
    assert result.status == "pending" and not company.writes
    with pytest.raises(ApiError):
        company.reconcile()
    assert not company.writes


@pytest.mark.parametrize("formula,expected", [
    ("income+journey+new_source-spend", True),
    ("(income+journey)-spend+new_source", True),
    ("IF(tag=\"(+\",bonus,0)+(journey)", True),
    ("income-journey", False),
    ("(income-journey)+new_source", False),
    ("income+2*journey", False),
    ("income+(journey+extra)*2", False),
    ("income+journey+journey", False),
    ("income+ABS(journey)", False),
    ("IF(flag,income+journey,0)", False),
    ("income+\"journey\"", False),
])
def test_balance_must_include_one_positive_unscaled_component(formula, expected):
    assert ledger._positive_addend(formula, "journey") is expected
