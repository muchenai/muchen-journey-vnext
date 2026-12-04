import hashlib
from uuid import uuid4

import pytest
from pydantic import ValidationError

from journey_api.config import Settings
from journey_api.feishu_directory import FeishuDirectory, FeishuTenantClient, get_mall_gateway
from journey_api.mall_exchange_delivery import target_hash


def test_writer_credentials_are_an_optional_pair_and_secrets_are_redacted():
    secret = "a-synthetic-writer-secret"
    assert not Settings().feishu_mall_app_id
    assert secret not in repr(Settings(feishu_mall_app_id="writer", feishu_mall_app_secret=secret))
    for app_id, app_secret in [("writer", ""), ("", secret), ("writer ", secret), ("writer", "short")]:
        with pytest.raises(ValidationError) as exc:
            Settings(feishu_mall_app_id=app_id, feishu_mall_app_secret=app_secret)
        assert secret not in str(exc.value)


def test_writer_requests_and_cached_tokens_follow_the_selected_credential_pair(monkeypatch):
    settings = Settings(feishu_app_id="login", feishu_app_secret="synthetic-login-secret",
                        feishu_mall_app_id="writer", feishu_mall_app_secret="synthetic-writer-secret")
    pairs = []

    def mock_call(self, path, params=None, *, body=None, token=None):
        if path == "/auth/v3/tenant_access_token/internal":
            pairs.append((body["app_id"], body["app_secret"]))
            return {"tenant_access_token": f"token-{len(pairs)}", "expire": 7200}
        assert path in {"/contact/v3/users/ou_example", "/bitable/v1/apps/base/tables/table/records/search"}
        return {"data": {"bearer": token}}

    monkeypatch.setattr(FeishuTenantClient, "_call", mock_call)
    contact = "/contact/v3/users/ou_example"
    table = "/bitable/v1/apps/base/tables/table/records/search"
    login = FeishuDirectory(settings)
    writer = get_mall_gateway(settings)
    assert login.app_data(contact)["bearer"] == "token-1"
    assert writer.app_data(contact)["bearer"] == "token-2"
    assert get_mall_gateway(settings).app_data(table)["bearer"] == "token-2"

    rotated = settings.model_copy(update={"feishu_mall_app_secret": "synthetic-rotated-secret"})
    assert get_mall_gateway(rotated).app_data(table)["bearer"] == "token-3"
    switched = rotated.model_copy(update={"feishu_mall_app_id": "other-writer"})
    assert get_mall_gateway(switched).app_data(table)["bearer"] == "token-4"
    legacy = settings.model_copy(update={"feishu_mall_app_id": "", "feishu_mall_app_secret": ""})
    assert get_mall_gateway(legacy).app_data(table)["bearer"] == "token-5"
    assert login.app_data(contact)["bearer"] == "token-1"
    assert pairs == [
        ("login", "synthetic-login-secret"), ("writer", "synthetic-writer-secret"),
        ("writer", "synthetic-rotated-secret"), ("other-writer", "synthetic-rotated-secret"),
        ("login", "synthetic-login-secret"),
    ]


def test_delivery_hash_preserves_legacy_orders_and_pins_both_applications():
    org = uuid4()
    settings = Settings(feishu_app_id="login", feishu_learner_organization_id=org,
                        feishu_mall_base_token="base", feishu_mall_table_id="tblTest")
    historical = hashlib.sha256("\0".join(("login", str(org), "base", "tblTest")).encode()).hexdigest()
    assert target_hash(settings) == historical
    assert target_hash(settings.model_copy(update={"feishu_mall_app_id": "login"})) == historical
    distinct = settings.model_copy(update={"feishu_mall_app_id": "writer"})
    writer_target = target_hash(distinct)
    assert writer_target != historical
    for field, changed in [("feishu_app_id", "other-login"), ("feishu_mall_app_id", "other-writer"),
                           ("feishu_learner_organization_id", uuid4()), ("feishu_mall_base_token", "otherBase"),
                           ("feishu_mall_table_id", "tblOther")]:
        assert target_hash(distinct.model_copy(update={field: changed})) != writer_target
    assert target_hash(distinct.model_copy(update={"feishu_mall_app_secret": "rotated"})) == writer_target
