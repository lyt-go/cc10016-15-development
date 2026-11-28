"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 跨模块回库交接上下文：追踪设备回收/装备归还时携带回库交接凭据等信息。
    voucher_no: str | None = None
    device_code: str | None = None
    team: str | None = None
    actor: str | None = None
    reason: str | None = None
    note: str | None = None
    equipment_id: int | None = None


class VoucherCreatePayload(BaseModel):
    device_code: str
    team: str
    equipment_id: int | None = None
    actor: str | None = None
    note: str | None = None


class VoucherActionPayload(BaseModel):
    actor: str | None = None
    team: str | None = None
    reason: str | None = None
    note: str | None = None
    device_code: str | None = None
