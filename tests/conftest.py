"""pytest 公共夹具。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import FieldMap, Settings

FIELD_MAP_DICT = {
    "file": "_widget_file",
    "status": "_widget_status",
    "remark": "_widget_remark",
    "invoice_type": "_widget_type",
    "invoice_number": "_widget_number",
    "invoice_code": "_widget_code",
    "invoice_date": "_widget_date",
    "buyer_name": "_widget_buyer",
    "seller_name": "_widget_seller",
    "total_amount": "_widget_amount",
    "tax_rate": "_widget_rate",
    "total_tax": "_widget_tax",
    "total_with_tax": "_widget_total",
    "total_with_tax_cn": "_widget_total_cn",
    "items": {
        "_widget_sub": {
            "name": "_widget_s_name",
            "spec": "_widget_s_spec",
            "unit": "_widget_s_unit",
            "quantity": "_widget_s_qty",
            "unit_price": "_widget_s_price",
            "amount": "_widget_s_amount",
            "tax_rate": "_widget_s_rate",
            "tax": "_widget_s_tax",
        }
    },
}


@pytest.fixture()
def fmap() -> FieldMap:
    return FieldMap.model_validate(FIELD_MAP_DICT)


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    fm_path = tmp_path / "field_map.json"
    fm_path.write_text(json.dumps(FIELD_MAP_DICT), encoding="utf-8")
    return Settings(
        jdy_api_key="test-key",
        jdy_app_id="test-app",
        jdy_entry_id="test-entry",
        webhook_secret_path="s3cret-path",
        admin_token="adm-token",
        field_map_file=str(fm_path),
        data_dir=str(tmp_path / "data"),
    )
