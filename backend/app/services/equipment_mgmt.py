"""装备管理领域服务：领用/归还/报修复用基类，并接入回库交接链路守卫。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.equipment_return import equipment_return_service


class EquipmentMgmtService(BaseModuleService):
    MODULE = "equipment_mgmt"
    ENTITY = "装备档案"
    OPERATION_TERM = "确认领用"
    LIST_FIELDS = ["装备名称", "装备类型", "购入日期", "使用状态", "保管人", "存放位置", "上次维护", "备注说明"]
    REQUIRED_FIELDS = ["装备名称", "装备类型", "购入日期"]
    STATUS_ORDER = ["在库", "已领用", "使用中", "待维修"]
    ACTION_RULES = {"确认领用": "已领用", "归还登记": "使用中", "报修处理": "待维修"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        context = context or {}

        if action == "确认领用":
            # 设备尚在野外或拒收未解除时，装备库不得确认出库（旧领用无凭据则不拦截）。
            blocked = equipment_return_service.guard_equipment_issue_by_id(entry_id)
            if blocked is None and context.get("device_code"):
                blocked = equipment_return_service.guard_equipment_issue(
                    device_code=str(context.get("device_code")), equipment=entry
                )
            if blocked:
                return None, blocked

        result_entry, message = super().run_action(entry_id, action)

        if action == "归还登记" and result_entry is not None:
            voucher_no = (context.get("voucher_no") or "").strip() or None
            device_code = (context.get("device_code") or "").strip() or None
            if voucher_no or device_code:
                # 装备端归还申请与现场回收核对同一张回库交接凭据，形成第二份在途回执。
                voucher, voucher_message = equipment_return_service.submit_return_application(
                    voucher_no=voucher_no,
                    device_code=device_code,
                    team=(context.get("team") or "").strip() or None,
                    actor=(context.get("actor") or "").strip() or None,
                    note=(context.get("note") or context.get("remark") or "").strip() or None,
                )
                if voucher is None:
                    return None, voucher_message
                message = f"{message}，并已关联回库交接凭据 {voucher['voucher_no']}"

        return result_entry, message
