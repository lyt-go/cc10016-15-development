"""回库交接凭据领域服务。

装备归还与追踪设备回收共享同一张「回库交接凭据」，把现场实物回收、装备端归还
申请、库管验收和下一班受理串成一条可审计的交接链路。

凭据状态机
----------
  待现场回收   凭据已建，装备仍在野外，两端回执都还没确认实物移交
  待库管验收   现场实物回收已确认（或库管补办回收），等待装备库验收入库
  拒收待处理   库管因缺损拒收；现场回收完成后可关闭拒收，回到待库管验收
  已入库       库管完成验收入库，本次交接结束
  已重新送验   现场端重新送验生成新凭据，原凭据作废但实物回收事实保留

关键业务约束（对应需求条目）
----------------------------
1. 同一台设备同时只允许一张未关闭（未入库/未作废）的凭据，已确认回库的设备只
   能形成一个可领状态。
2. 现场回收接口与装备归还同时携带凭据号时，必须核对为同一张回库交接凭据。
3. 同一台设备可有两份在途回执：现场回收回执 + 装备端归还申请回执，互不替代。
4. 现场与库管并发提交只允许一份实物回收确认；库管补办回收不重复增加库存，库管
   验收入库幂等，重复投递不会重复增加库存。
5. 只有本次归还设备的原领用组可确认实物移交，其他队伍同编号记录不能验收。
6. 拒收未解除（拒收待处理）时不得发给下一班；拒收申请在现场回收完成后可关闭，
   损坏标记仍保留。
7. 下一班可沿回执关联的归还申请继续办理，或由现场端重新送验，两条路径都留存原
   实物回收事实。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

# 凭据状态
STATUS_AWAIT_FIELD = "待现场回收"
STATUS_AWAIT_STORE = "待库管验收"
STATUS_REJECTED = "拒收待处理"
STATUS_STORED = "已入库"
STATUS_RESUBMITTED = "已重新送验"

OPEN_STATUSES = (STATUS_AWAIT_FIELD, STATUS_AWAIT_STORE, STATUS_REJECTED)

# 两种在途回执来源
RECEIPT_FIELD = "现场回收"
RECEIPT_EQUIPMENT = "装备端归还申请"

MODULE = "equipment_return"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class ReturnVoucherRepository:
    """回库交接凭据的内存仓库（独立于 18 个业务模块的通用仓库）。"""

    def __init__(self) -> None:
        self._vouchers: list[dict[str, Any]] = []
        self._seq = 0

    def clear(self) -> None:
        self._vouchers.clear()
        self._seq = 0

    def all(self) -> list[dict[str, Any]]:
        return list(self._vouchers)

    def add(self, voucher: dict[str, Any]) -> dict[str, Any]:
        self._vouchers.append(voucher)
        return voucher

    def next_no(self) -> str:
        self._seq += 1
        return f"RK-{datetime.now().strftime('%Y%m%d')}-{self._seq:04d}"

    def find(self, voucher_no: str) -> dict[str, Any] | None:
        voucher_no = (voucher_no or "").strip()
        for voucher in self._vouchers:
            if voucher["voucher_no"] == voucher_no:
                return voucher
        return None

    def open_for_device(self, device_code: str) -> dict[str, Any] | None:
        """返回该设备当前未关闭的凭据（同一设备至多一张）。"""
        device_code = (device_code or "").strip()
        for voucher in self._vouchers:
            if voucher["device_code"] == device_code and voucher["status"] in OPEN_STATUSES:
                return voucher
        return None

    def by_device(self, device_code: str) -> list[dict[str, Any]]:
        device_code = (device_code or "").strip()
        return [v for v in self._vouchers if v["device_code"] == device_code]


return_voucher_repo = ReturnVoucherRepository()


class EquipmentReturnService:
    """回库交接受理与恢复入口的领域逻辑。"""

    REPOSITORY = return_voucher_repo

    # ------------------------------------------------------------------ 辅助
    def _find_tracking_device(self, device_code: str) -> dict[str, Any] | None:
        for row in store.rows("tracking_device"):
            if str(row.get("设备编号", "")).strip() == (device_code or "").strip():
                return row
        return None

    def _find_equipment(self, equipment_id: int | None) -> dict[str, Any] | None:
        if equipment_id is None:
            return None
        return store.find("equipment_mgmt", int(equipment_id))

    def _find_equipment_by_device(self, device_code: str) -> dict[str, Any] | None:
        """通过备注中登记的设备编号反查装备档案（旧领用沿用已有验收归属）。"""
        device_code = (device_code or "").strip()
        for row in store.rows("equipment_mgmt"):
            if device_code and device_code in str(row.get("备注说明", "")):
                return row
        return None

    def _append_event(self, voucher: dict[str, Any], event: str, actor: str | None) -> None:
        voucher.setdefault("events", []).append(
            {"at": _now(), "actor": actor or "系统", "event": event}
        )

    def _snapshot(self, voucher: dict[str, Any]) -> dict[str, Any]:
        return dict(voucher)

    # ------------------------------------------------------------ 凭据登记
    def create_voucher(
        self,
        *,
        device_code: str,
        team: str,
        equipment_id: int | None = None,
        actor: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """登记一张回库交接凭据，作为现场回收与装备归还共同的接续凭据。"""
        device_code = (device_code or "").strip()
        team = (team or "").strip()
        if not device_code:
            return None, "设备编号不能为空"
        if not team:
            return None, "原领用组不能为空"
        device = self._find_tracking_device(device_code)
        if device is None:
            return None, f"追踪设备 {device_code} 不存在，无法建立回库交接凭据"

        # 规则1：同一设备只允许一张未关闭凭据——已确认回库的设备只能有一个可领状态。
        existing = self.REPOSITORY.open_for_device(device_code)
        if existing is not None:
            return None, (
                f"设备 {device_code} 已存在未关闭的回库交接凭据 {existing['voucher_no']}"
                f"（状态：{existing['status']}），不能重复受理"
            )

        equipment = self._find_equipment(equipment_id)
        if equipment_id is not None and equipment is None:
            return None, f"装备档案 {equipment_id} 不存在"

        voucher_no = self.REPOSITORY.next_no()
        voucher: dict[str, Any] = {
            "voucher_no": voucher_no,
            "device_code": device_code,
            "equipment_id": equipment_id,
            "team": team,
            "status": STATUS_AWAIT_FIELD,
            # 两份在途回执
            "field_receipt": None,
            "return_receipt": None,
            # 实物回收事实（现场确认或库管补办，只允许一份）
            "physical_recovered": False,
            "recovered_by": None,
            "recovered_at": None,
            "recovered_via": None,
            # 库管拒收与验收
            "rejected": False,
            "reject_reason": None,
            "reject_closed": False,
            "damaged": False,
            "stored": False,
            "stored_at": None,
            "stored_by": None,
            "stock_applied": False,
            # 重新送验链
            "superseded_by": None,
            "origin_voucher_no": None,
            "note": note or "",
            "created_by": actor or team,
            "created_at": _now(),
            "events": [],
        }
        self._append_event(voucher, f"登记回库交接凭据，原领用组：{team}", actor)
        self.REPOSITORY.add(voucher)
        return self._snapshot(voucher), "回库交接凭据已登记"

    def _resolve_voucher(
        self, voucher_no: str | None, device_code: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        if voucher_no:
            voucher = self.REPOSITORY.find(voucher_no)
            if voucher is None:
                return None, f"回库交接凭据 {voucher_no} 不存在"
            if device_code and voucher["device_code"] != device_code.strip():
                return None, (
                    f"凭据 {voucher_no} 归属设备 {voucher['device_code']}，"
                    f"与提交设备 {device_code} 不一致，核对失败"
                )
            return voucher, ""
        if device_code:
            voucher = self.REPOSITORY.open_for_device(device_code)
            if voucher is None:
                return None, (
                    f"设备 {device_code} 没有可接续的回库交接凭据，"
                    "请先登记回库交接凭据再办理回收/归还"
                )
            return voucher, ""
        return None, "必须提供回库交接凭据号或设备编号"

    def _check_team(self, voucher: dict[str, Any], team: str | None) -> bool:
        """规则5：只有原领用组可确认实物移交。"""
        return bool(team) and team.strip() == voucher["team"]

    # ----------------------------------------------------- 装备端：归还申请
    def submit_return_application(
        self,
        *,
        voucher_no: str | None = None,
        device_code: str | None = None,
        team: str | None = None,
        actor: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """装备端提交归还申请，形成与现场回收并列的第二份在途回执。"""
        voucher, error = self._resolve_voucher(voucher_no, device_code)
        if voucher is None:
            return None, error
        if voucher["status"] in (STATUS_STORED, STATUS_RESUBMITTED):
            return None, f"凭据 {voucher['voucher_no']} 已{voucher['status']}，不能再提交归还申请"
        if team and not self._check_team(voucher, team):
            return None, (
                f"只有原领用组 {voucher['team']} 可办理该设备的归还，"
                f"队伍 {team} 的同编号记录不能验收"
            )

        if voucher["return_receipt"] is None:
            voucher["return_receipt"] = {
                "source": RECEIPT_EQUIPMENT,
                "submitted_by": actor or team or "装备端",
                "submitted_at": _now(),
                "note": note or "",
            }
            self._append_event(voucher, "装备端提交归还申请（在途回执）", actor or team)
        else:
            self._append_event(voucher, "装备端重复投递归还申请，沿用既有回执", actor or team)
        return self._snapshot(voucher), "归还申请已关联到回库交接凭据"

    # ------------------------------------------------------- 现场端：回收
    def confirm_field_recovery(
        self,
        *,
        voucher_no: str | None = None,
        device_code: str | None = None,
        team: str | None = None,
        actor: str | None = None,
        note: str | None = None,
        via: str = RECEIPT_FIELD,
    ) -> tuple[dict[str, Any] | None, str]:
        """现场确认实物回收（也用于库管凭已发生的回收事实补办）。

        并发/重复投递时只保留一份实物回收确认，且不触发库存增加。
        """
        voucher, error = self._resolve_voucher(voucher_no, device_code)
        if voucher is None:
            return None, error
        if voucher["status"] == STATUS_STORED:
            return None, f"凭据 {voucher['voucher_no']} 已入库，无需再确认回收"
        if voucher["status"] == STATUS_RESUBMITTED:
            return None, f"凭据 {voucher['voucher_no']} 已重新送验，请到新凭据办理"

        # 规则5：现场实物移交仅原领用组可确认；库管补办走独立入口不受此限。
        if via == RECEIPT_FIELD and not self._check_team(voucher, team):
            return None, (
                f"只有原领用组 {voucher['team']} 可确认实物移交，"
                f"队伍 {team or '未提供'} 不能验收该设备"
            )

        already = voucher["physical_recovered"]
        # 规则4：只允许一份实物回收确认——重复/并发投递幂等返回，不重复记账。
        if already:
            self._append_event(
                voucher,
                f"重复收到{via}回收确认，沿用既有实物回收事实（{voucher['recovered_via']}），不重复增加库存",
                actor or team,
            )
            return self._snapshot(voucher), (
                "实物回收确认已存在，重复投递已忽略，未重复增加库存"
            )

        voucher["physical_recovered"] = True
        voucher["recovered_by"] = actor or team or "现场"
        voucher["recovered_at"] = _now()
        voucher["recovered_via"] = via
        if voucher["field_receipt"] is None:
            voucher["field_receipt"] = {
                "source": RECEIPT_FIELD,
                "submitted_by": actor or team or "现场",
                "submitted_at": voucher["recovered_at"],
                "note": note or "",
            }
        self._append_event(voucher, f"{via}确认实物回收，实物已交接到库", actor or team)

        # 无论从现场回收接口还是库管补办入口进入，追踪设备档案统一标记为已回收，
        # 保证回收端状态与凭据事实一致。
        device = self._find_tracking_device(voucher["device_code"])
        if device is not None:
            device["status"] = "已回收"
            device["pending"] = False
            device["abnormal"] = bool(voucher["damaged"])

        # 实物已回收但拒收尚未解除：保持拒收待处理，等待库管关闭拒收。
        if voucher["rejected"] and not voucher["reject_closed"]:
            voucher["status"] = STATUS_REJECTED
        else:
            voucher["status"] = STATUS_AWAIT_STORE
        return self._snapshot(voucher), "实物回收确认成功，等待装备库验收"

    def backfill_field_recovery(
        self,
        *,
        voucher_no: str,
        actor: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """库管补办入口：现场回收已发生但系统漏登记时，由库管补录回收事实。

        补办只还原实物回收事实，不增加库存（库存只能由验收入库动作增加一次）。
        """
        voucher = self.REPOSITORY.find(voucher_no)
        if voucher is None:
            return None, f"回库交接凭据 {voucher_no} 不存在"
        result, message = self.confirm_field_recovery(
            voucher_no=voucher_no,
            team=voucher["team"],  # 库管补办代表原领用组补录，不做队伍拦截
            actor=actor or "库管",
            note=note,
            via="库管补办",
        )
        return result, message

    # --------------------------------------------------------- 库管：拒收
    def reject_return(
        self,
        *,
        voucher_no: str,
        reason: str,
        actor: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """库管因缺损发起拒收。拒收未解除前不得发给下一班。"""
        voucher = self.REPOSITORY.find(voucher_no)
        if voucher is None:
            return None, f"回库交接凭据 {voucher_no} 不存在"
        if voucher["status"] == STATUS_STORED:
            return None, f"凭据 {voucher_no} 已入库，不能再拒收"
        if voucher["status"] == STATUS_RESUBMITTED:
            return None, f"凭据 {voucher_no} 已重新送验"
        if not reason or not reason.strip():
            return None, "拒收必须填写缺损原因"

        voucher["rejected"] = True
        voucher["reject_closed"] = False
        voucher["reject_reason"] = reason.strip()
        voucher["damaged"] = True
        voucher["status"] = STATUS_REJECTED
        self._append_event(voucher, f"库管因缺损发起拒收：{reason.strip()}", actor or "库管")
        return self._snapshot(voucher), "拒收申请已发起，损坏未解除前不得发给下一班"

    def close_rejection(
        self,
        *,
        voucher_no: str,
        actor: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """现场回收完成后，装备库关闭拒收申请；损坏标记仍保留。"""
        voucher = self.REPOSITORY.find(voucher_no)
        if voucher is None:
            return None, f"回库交接凭据 {voucher_no} 不存在"
        if not voucher["rejected"]:
            return None, f"凭据 {voucher_no} 没有进行中的拒收申请"
        if voucher["reject_closed"]:
            return None, f"凭据 {voucher_no} 的拒收申请已关闭"
        if not voucher["physical_recovered"]:
            return None, "现场实物回收尚未完成，不能关闭拒收申请"

        voucher["reject_closed"] = True
        # 损坏仍未解除：damaged 保持 True，仅解除流程阻塞。
        voucher["status"] = STATUS_AWAIT_STORE
        self._append_event(
            voucher,
            "现场回收已完成，库管关闭拒收申请（缺损标记保留，待验收处理）",
            actor or "库管",
        )
        return self._snapshot(voucher), "拒收申请已关闭，可继续验收入库"

    # ------------------------------------------------------- 库管：验收入库
    def accept_into_store(
        self,
        *,
        voucher_no: str,
        actor: str | None = None,
        team: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """库管验收入库：只在首次验收时把装备置为在库一次，重复投递幂等。"""
        voucher = self.REPOSITORY.find(voucher_no)
        if voucher is None:
            return None, f"回库交接凭据 {voucher_no} 不存在"
        if voucher["status"] == STATUS_STORED:
            return self._snapshot(voucher), "凭据已入库，重复验收已忽略，未重复增加库存"
        if voucher["status"] == STATUS_RESUBMITTED:
            return None, f"凭据 {voucher_no} 已重新送验，请到新凭据验收"
        if not voucher["physical_recovered"]:
            return None, "实物回收尚未确认，库管可凭已发生的回收确认或先补办回收再验收"
        if voucher["rejected"] and not voucher["reject_closed"]:
            return None, "拒收尚未解除，不能验收入库，也不得发给下一班"
        if team and not self._check_team(voucher, team):
            return None, (
                f"只有原领用组 {voucher['team']} 的归还记录可验收，"
                f"队伍 {team} 不能验收"
            )

        equipment = self._find_equipment(voucher.get("equipment_id"))
        if equipment is None:
            equipment = self._find_equipment_by_device(voucher["device_code"])

        first_acceptance = not voucher["stored"]
        if first_acceptance:
            voucher["stored"] = True
            voucher["stored_at"] = _now()
            voucher["stored_by"] = actor or "库管"
            voucher["status"] = STATUS_STORED
            self._append_event(voucher, "库管验收入库，装备恢复为在库可领状态", actor or "库管")
            if equipment is not None:
                equipment["status"] = "在库"
                equipment["pending"] = False
                equipment["abnormal"] = bool(voucher["damaged"])
                if voucher["damaged"]:
                    equipment["使用状态"] = "缺损待维修"
                voucher["stock_applied"] = True
                self._append_event(
                    voucher,
                    f"装备档案 #{equipment['id']} 库存增加一次（在库），缺损标记：{voucher['damaged']}",
                    actor or "库管",
                )
            else:
                self._append_event(voucher, "未关联装备档案，仅记录凭据入库事实", actor or "库管")
            return self._snapshot(voucher), "验收入库成功，库存已增加一次"

        # 规则4：库管补办/重复验收不得重复增加库存。
        self._append_event(voucher, "重复验收入库请求已忽略，库存不重复增加", actor or "库管")
        return self._snapshot(voucher), "验收已完成，重复请求未重复增加库存"

    # ------------------------------------------------------- 现场端：重新送验
    def resubmit_for_inspection(
        self,
        *,
        origin_voucher_no: str,
        actor: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """现场端重新送验：原凭据作废，新凭据继承实物回收事实，全程留痕。"""
        origin = self.REPOSITORY.find(origin_voucher_no)
        if origin is None:
            return None, f"回库交接凭据 {origin_voucher_no} 不存在"
        if origin["status"] == STATUS_STORED:
            return None, f"凭据 {origin_voucher_no} 已入库，无需重新送验"

        # 重新送验前先关闭原凭据可能存在的拒收流程（保留损坏事实）。
        if origin["rejected"] and not origin["reject_closed"]:
            if not origin["physical_recovered"]:
                return None, "实物回收尚未完成，不能重新送验"
            origin["reject_closed"] = True

        new_voucher_no = self.REPOSITORY.next_no()
        new_voucher: dict[str, Any] = {
            "voucher_no": new_voucher_no,
            "device_code": origin["device_code"],
            "equipment_id": origin.get("equipment_id"),
            "team": origin["team"],
            "status": STATUS_AWAIT_STORE if origin["physical_recovered"] else STATUS_AWAIT_FIELD,
            "field_receipt": dict(origin["field_receipt"]) if origin["field_receipt"] else None,
            "return_receipt": dict(origin["return_receipt"]) if origin["return_receipt"] else None,
            # 留存原实物回收事实
            "physical_recovered": origin["physical_recovered"],
            "recovered_by": origin["recovered_by"],
            "recovered_at": origin["recovered_at"],
            "recovered_via": origin["recovered_via"],
            "rejected": False,
            "reject_reason": origin["reject_reason"],
            "reject_closed": True,
            "damaged": origin["damaged"],
            "stored": False,
            "stored_at": None,
            "stored_by": None,
            "stock_applied": False,
            "superseded_by": None,
            "origin_voucher_no": origin["voucher_no"],
            "note": note or f"由凭据 {origin['voucher_no']} 重新送验",
            "created_by": actor or origin["team"],
            "created_at": _now(),
            "events": [],
        }
        self._append_event(
            new_voucher,
            f"现场端重新送验，继承原凭据 {origin['voucher_no']} 的实物回收事实",
            actor or origin["team"],
        )
        self.REPOSITORY.add(new_voucher)

        origin["status"] = STATUS_RESUBMITTED
        origin["superseded_by"] = new_voucher_no
        self._append_event(origin, f"现场端重新送验，新凭据 {new_voucher_no}，原实物回收事实保留", actor)
        return self._snapshot(new_voucher), f"重新送验已受理，新凭据 {new_voucher_no} 继承原回收事实"

    # ----------------------------------------------------------- 下一班受理
    def next_shift_intake(self) -> dict[str, Any]:
        """下一班受理入口：只列出实物已回收且拒收已解除、可继续办理的凭据。"""
        items: list[dict[str, Any]] = []
        for voucher in self.REPOSITORY.all():
            blocked = (
                not voucher["physical_recovered"]
                or (voucher["rejected"] and not voucher["reject_closed"])
                or voucher["status"] in (STATUS_STORED, STATUS_RESUBMITTED)
            )
            if blocked:
                continue
            items.append(
                {
                    "voucher_no": voucher["voucher_no"],
                    "device_code": voucher["device_code"],
                    "team": voucher["team"],
                    "status": voucher["status"],
                    "damaged": voucher["damaged"],
                    "recovered_at": voucher["recovered_at"],
                    "recovered_via": voucher["recovered_via"],
                    "return_receipt": voucher["return_receipt"],
                    "equipment_id": voucher.get("equipment_id"),
                    "origin_voucher_no": voucher.get("origin_voucher_no"),
                    "next_actions": self._next_actions(voucher),
                }
            )
        return {
            "count": len(items),
            "items": items,
            "stock_snapshot": self.stock_snapshot(),
        }

    def _next_actions(self, voucher: dict[str, Any]) -> list[str]:
        actions = ["验收入库"]
        if voucher.get("origin_voucher_no"):
            actions.append("沿重新送验凭据继续办理")
        elif voucher["return_receipt"]:
            actions.append("沿回执关联的归还申请继续办理")
        return actions

    def stock_snapshot(self) -> dict[str, Any]:
        """装备库库存与回收端状态快照，供重复投递后核对。"""
        equipment_rows = store.rows("equipment_mgmt")
        device_rows = store.rows("tracking_device")
        vouchers = self.REPOSITORY.all()
        return {
            "equipment_in_store": sum(1 for row in equipment_rows if row.get("status") == "在库"),
            "equipment_total": len(equipment_rows),
            "devices_recovered": sum(1 for row in device_rows if row.get("status") == "已回收"),
            "vouchers_total": len(vouchers),
            "vouchers_stored": sum(1 for v in vouchers if v["status"] == STATUS_STORED),
            "vouchers_open": sum(1 for v in vouchers if v["status"] in OPEN_STATUSES),
            "stock_applied_vouchers": sum(1 for v in vouchers if v.get("stock_applied")),
        }

    # ----------------------------------------------------------- 查询/守卫
    def list_vouchers(self, device_code: str | None = None) -> list[dict[str, Any]]:
        vouchers = self.REPOSITORY.all()
        if device_code:
            vouchers = [v for v in vouchers if v["device_code"] == device_code.strip()]
        return [self._snapshot(v) for v in vouchers]

    def get_voucher(self, voucher_no: str) -> dict[str, Any] | None:
        voucher = self.REPOSITORY.find(voucher_no)
        return self._snapshot(voucher) if voucher else None

    def guard_equipment_issue_by_id(self, equipment_id: int) -> str | None:
        """装备档案维度的出库守卫：通过凭据上的 equipment_id 关联。"""
        for voucher in self.REPOSITORY.all():
            if voucher.get("equipment_id") != equipment_id:
                continue
            if voucher["status"] not in OPEN_STATUSES:
                continue
            if not voucher["physical_recovered"]:
                return (
                    f"装备对应设备 {voucher['device_code']} 尚在野外"
                    f"（凭据 {voucher['voucher_no']} 未完成实物回收），装备库不得确认出库"
                )
            if voucher["rejected"] and not voucher["reject_closed"]:
                return (
                    f"装备对应设备 {voucher['device_code']} 的拒收申请尚未解除"
                    f"（凭据 {voucher['voucher_no']}），不得发给下一班"
                )
        return None

    def guard_equipment_issue(
        self, *, device_code: str | None, equipment: dict[str, Any]
    ) -> str | None:
        """装备库确认出库（确认领用）前的守卫。

        设备尚在野外（实物未回收）或拒收未解除时，装备库不得确认出库。
        旧领用没有回库交接凭据时沿用已有验收归属，不拦截。
        """
        if not device_code:
            return None
        voucher = self.REPOSITORY.open_for_device(device_code)
        if voucher is None:
            return None  # 旧领用沿用已有验收归属
        if not voucher["physical_recovered"]:
            return (
                f"设备 {device_code} 尚在野外（凭据 {voucher['voucher_no']} 未完成实物回收），"
                "装备库不得确认出库"
            )
        if voucher["rejected"] and not voucher["reject_closed"]:
            return (
                f"设备 {device_code} 的拒收申请尚未解除（凭据 {voucher['voucher_no']}），"
                "不得发给下一班"
            )
        return None


equipment_return_service = EquipmentReturnService()
