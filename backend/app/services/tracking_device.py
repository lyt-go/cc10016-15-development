"""追踪设备领域服务：部署/信号等通用动作复用基类，回收动作接入回库交接凭据。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.equipment_return import (
    RECEIPT_FIELD,
    equipment_return_service,
)


class TrackingDeviceService(BaseModuleService):
    MODULE = "tracking_device"
    ENTITY = "设备档案"
    OPERATION_TERM = "确认部署"
    LIST_FIELDS = ["设备编号", "设备类型", "佩戴对象", "信号频率", "电池续航", "部署日期", "负责人", "备注说明"]
    REQUIRED_FIELDS = ["设备编号", "设备类型", "佩戴对象"]
    STATUS_ORDER = ["待部署", "已部署", "信号正常", "已回收"]
    ACTION_RULES = {"确认部署": "已部署", "标记正常": "信号正常", "回收设备": "已回收"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action != "回收设备":
            return super().run_action(entry_id, action)

        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        context = context or {}
        device_code = str(entry.get("设备编号", "")).strip()
        voucher_no = (context.get("voucher_no") or "").strip() or None
        team = (context.get("team") or "").strip() or None
        actor = (context.get("actor") or "").strip() or None
        note = (context.get("note") or context.get("remark") or "").strip() or None

        # 回收接口必须核对回库交接凭据；携带凭据号时要求与设备同属一张凭据。
        voucher, message = equipment_return_service.confirm_field_recovery(
            voucher_no=voucher_no,
            device_code=device_code,
            team=team,
            actor=actor,
            note=note,
            via=RECEIPT_FIELD,
        )
        if voucher is None:
            return None, message

        # 实物回收确认（含重复投递的幂等确认）后，设备档案统一标记为已回收。
        entry["status"] = "已回收"
        entry["pending"] = False
        entry["abnormal"] = bool(voucher.get("damaged"))
        return entry, f"设备 {device_code} 回收确认已登记（凭据 {voucher['voucher_no']}）：{message}"
