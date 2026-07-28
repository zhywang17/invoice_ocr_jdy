"""配置加载测试：field_map 容错。"""

from __future__ import annotations

from app.config import FieldMap


def test_field_map_strips_child_prefix():
    """参数说明页子字段显示为「父ID.子ID」，加载时应自动剥离为子 ID。"""
    fm = FieldMap.model_validate(
        {
            "file": "f",
            "status": "s",
            "remark": "r",
            "items": {
                "_widget_100": {"name": "_widget_100._widget_200", "tax": "_widget_201"}
            },
        }
    )
    sub = fm.subform()
    assert sub == ("_widget_100", {"name": "_widget_200", "tax": "_widget_201"})
