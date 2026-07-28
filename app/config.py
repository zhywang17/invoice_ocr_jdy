"""配置加载：.env（Settings）+ field_map.json（字段 widget ID 映射）。"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # 简道云
    jdy_api_key: str = ""
    jdy_app_id: str = ""
    jdy_entry_id: str = ""
    jdy_base_url: str = "https://api.jiandaoyun.com"

    # Webhook 随机路径
    webhook_secret_path: str = ""

    # 字段映射文件
    field_map_file: str = "field_map.json"

    # 识别引擎：auto | pdf_text | paddle
    ocr_engine: str = "auto"
    paddle_ocr_url: str = "http://127.0.0.1:8080"

    # 管理接口令牌
    admin_token: str = ""

    # 运行
    data_dir: str = "./data"
    keep_files: bool = False
    log_level: str = "INFO"
    worker_concurrency: int = 2

    # 超时（秒）
    download_timeout: float = 30.0
    ocr_timeout: float = 60.0
    jdy_timeout: float = 10.0


class FieldMap(BaseModel):
    """语义名 -> 简道云 widget ID；items: {子表单widget: {语义名: 子字段widget}}"""

    file: str
    status: str
    remark: str
    invoice_type: str = ""
    invoice_number: str = ""
    invoice_code: str = ""
    invoice_date: str = ""
    buyer_name: str = ""
    seller_name: str = ""
    total_amount: str = ""
    tax_rate: str = ""
    total_tax: str = ""
    total_with_tax: str = ""
    total_with_tax_cn: str = ""
    items: dict[str, dict[str, str]] = Field(default_factory=dict)

    @field_validator("items", mode="before")
    @classmethod
    def _strip_child_prefix(cls, v):
        """容错：参数说明页子字段显示为「父ID.子ID」复合形式，API 只用子 ID，自动剥离。"""
        if isinstance(v, dict):
            for children in v.values():
                if isinstance(children, dict):
                    for sem, widget in children.items():
                        if isinstance(widget, str) and "." in widget:
                            children[sem] = widget.rsplit(".", 1)[-1]
        return v

    def subform(self) -> tuple[str, dict[str, str]] | None:
        """返回 (子表单widget, {语义名: 子字段widget})；未配置返回 None。"""
        for sub_widget, children in self.items.items():
            return sub_widget, children
        return None


def load_field_map(path: str | Path) -> FieldMap:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"字段映射文件不存在: {p}（请参照 field_map.example.json 创建）"
        )
    return FieldMap.model_validate(json.loads(p.read_text(encoding="utf-8")))
