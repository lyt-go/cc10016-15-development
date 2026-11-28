"""回库交接凭据业务测试。

覆盖需求中的全部规则与端到端场景：
  - 一台甲组领出的设备：先拒收、再现场回收确认、重复投递
  - 装备库库存、回收端状态、下一班受理入口的最终核对
  - 同一设备两张在途回执（现场回收 / 装备端归还申请）
  - 拒收未解除不得发下一班；现场回收完成后可关闭拒收（损坏保留）
  - 下一班沿归还申请继续办理 / 现场端重新送验，均留存原实物回收事实
  - 并发/重复提交只保留一份实物回收确认，库管补办不重复增加库存
  - 仅原领用组可确认实物移交，其他队伍同编号记录不能验收
  - 设备尚在野外/拒收未解除时装备库不得确认出库；旧领用沿用已有验收归属

运行：python3 -m pytest backend/tests/test_equipment_return.py -v
或：python3 backend/tests/test_equipment_return.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.routers import equipment_return as return_router
from app.schemas import ActionPayload, VoucherActionPayload, VoucherCreatePayload
from app.services import service_for
from app.services.equipment_return import (
    STATUS_AWAIT_FIELD,
    STATUS_AWAIT_STORE,
    STATUS_REJECTED,
    STATUS_RESUBMITTED,
    STATUS_STORED,
    equipment_return_service,
    return_voucher_repo,
)
from app.store import store


class ReturnFlowTestBase(unittest.TestCase):
    def setUp(self) -> None:
        return_voucher_repo.clear()
        self.device_seq = 0
        self.equip_seq = 0

    # ---------------------------------------------------------- 测试夹具
    def create_device(self, team: str = "甲组") -> tuple[dict, str]:
        """登记一台由指定队伍领出的追踪设备，并返回（设备档案, 设备编号）。"""
        self.device_seq += 1
        code = f"UT-DEV-{self.device_seq:04d}"
        device, missing = service_for("tracking_device").create_entry(
            {
                "设备编号": code,
                "设备类型": "GPS项圈",
                "佩戴对象": "雪豹",
                "负责人": team,
            }
        )
        self.assertEqual(missing, [])
        # 部署到野外
        service_for("tracking_device").run_action(device["id"], "确认部署")
        return device, code

    def create_equipment(self, device_code: str) -> dict:
        """登记一件与设备绑定的装备档案并领用出库。"""
        self.equip_seq += 1
        equipment, missing = service_for("equipment_mgmt").create_entry(
            {
                "装备名称": f"UT装备{self.equip_seq}",
                "装备类型": "追踪终端",
                "购入日期": "2026-10-01",
                "备注说明": f"绑定设备 {device_code}",
            }
        )
        self.assertEqual(missing, [])
        return equipment

    def issue_equipment(self, equipment: dict) -> None:
        entry, message = service_for("equipment_mgmt").run_action(
            equipment["id"], "确认领用"
        )
        self.assertIsNotNone(entry, message)

    def stock_count(self) -> int:
        return sum(1 for row in store.rows("equipment_mgmt") if row.get("status") == "在库")

    def recovered_count(self) -> int:
        return sum(1 for row in store.rows("tracking_device") if row.get("status") == "已回收")


class TestFullReturnScenario(ReturnFlowTestBase):
    """端到端：甲组设备先拒收、再现场回收、重复投递后核对库存与下一班入口。"""

    def test_reject_then_field_recovery_then_duplicate_delivery(self):
        device, code = self.create_device("甲组")
        equipment = self.create_equipment(code)
        self.issue_equipment(equipment)
        stock_before = self.stock_count()

        # 1) 装备归还尚无接续凭据：登记回库交接凭据
        voucher, msg = equipment_return_service.create_voucher(
            device_code=code, team="甲组", equipment_id=equipment["id"], actor="甲组组长"
        )
        self.assertIsNotNone(voucher, msg)
        voucher_no = voucher["voucher_no"]
        self.assertEqual(voucher["status"], STATUS_AWAIT_FIELD)

        # 2) 装备端先提交归还申请（第一份在途回执之外的装备端回执）
        voucher, msg = equipment_return_service.submit_return_application(
            voucher_no=voucher_no, team="甲组", actor="甲组队员"
        )
        self.assertIsNotNone(voucher, msg)
        self.assertIsNotNone(voucher["return_receipt"])
        self.assertIsNone(voucher["field_receipt"])

        # 3) 库管因缺损发起拒收
        voucher, msg = equipment_return_service.reject_return(
            voucher_no=voucher_no, reason="外壳破损、卡扣缺失", actor="库管一班"
        )
        self.assertIsNotNone(voucher, msg)
        self.assertEqual(voucher["status"], STATUS_REJECTED)
        self.assertTrue(voucher["damaged"])

        # 拒收未解除：下一班受理入口看不到该凭据
        intake = equipment_return_service.next_shift_intake()
        self.assertNotIn(voucher_no, [item["voucher_no"] for item in intake["items"]])

        # 拒收未解除且设备尚在野外：装备库不得确认出库（发给下一班）
        blocked = equipment_return_service.guard_equipment_issue_by_id(equipment["id"])
        self.assertIsNotNone(blocked)

        # 4) 紧接着收到现场确认（损坏仍未解除）
        voucher, msg = equipment_return_service.confirm_field_recovery(
            voucher_no=voucher_no, team="甲组", actor="甲组回收员"
        )
        self.assertIsNotNone(voucher, msg)
        self.assertTrue(voucher["physical_recovered"])
        # 损坏仍未解除，状态保持拒收待处理
        self.assertEqual(voucher["status"], STATUS_REJECTED)
        self.assertTrue(voucher["damaged"])

        # 设备档案进入已回收
        device_row = service_for("tracking_device").get_entry(device["id"])
        self.assertEqual(device_row["status"], "已回收")

        # 现场回收已完成，装备库可以关闭拒收申请
        voucher, msg = equipment_return_service.close_rejection(
            voucher_no=voucher_no, actor="库管一班"
        )
        self.assertIsNotNone(voucher, msg)
        self.assertEqual(voucher["status"], STATUS_AWAIT_STORE)
        self.assertTrue(voucher["reject_closed"])
        self.assertTrue(voucher["damaged"], "关闭拒收不解除损坏标记")

        # 5) 重复投递现场回收：只保留一份实物回收确认，不增加库存
        voucher2, msg = equipment_return_service.confirm_field_recovery(
            voucher_no=voucher_no, team="甲组", actor="甲组回收员"
        )
        self.assertIsNotNone(voucher2, msg)
        self.assertEqual(voucher2["recovered_at"], voucher["recovered_at"])
        self.assertEqual(self.stock_count(), stock_before, "回收确认本身不动库存")

        # 库管补办回收同样幂等，不增加库存
        voucher3, msg = equipment_return_service.backfill_field_recovery(
            voucher_no=voucher_no, actor="库管二班"
        )
        self.assertIsNotNone(voucher3, msg)
        self.assertEqual(voucher3["recovered_via"], "现场回收")
        self.assertEqual(self.stock_count(), stock_before)

        # 6) 下一班受理入口出现该凭据，可沿归还申请继续办理
        intake = equipment_return_service.next_shift_intake()
        item = next((it for it in intake["items"] if it["voucher_no"] == voucher_no), None)
        self.assertIsNotNone(item)
        self.assertIn("沿回执关联的归还申请继续办理", item["next_actions"])

        # 7) 库管验收入库：库存恰好增加一次
        voucher, msg = equipment_return_service.accept_into_store(
            voucher_no=voucher_no, actor="库管二班"
        )
        self.assertIsNotNone(voucher, msg)
        self.assertEqual(voucher["status"], STATUS_STORED)
        self.assertEqual(self.stock_count(), stock_before + 1)
        self.assertTrue(voucher["stock_applied"])
        equipment_row = service_for("equipment_mgmt").get_entry(equipment["id"])
        self.assertEqual(equipment_row["status"], "在库")
        self.assertTrue(equipment_row["abnormal"], "缺损装备入库后保留异常标记")

        # 8) 重复验收不得重复增加库存
        voucher, msg = equipment_return_service.accept_into_store(
            voucher_no=voucher_no, actor="库管二班"
        )
        self.assertIsNotNone(voucher, msg)
        self.assertEqual(self.stock_count(), stock_before + 1)

        # 入库后下一班入口不再展示，快照与回收端状态一致
        intake = equipment_return_service.next_shift_intake()
        self.assertNotIn(voucher_no, [item["voucher_no"] for item in intake["items"]])
        snapshot = equipment_return_service.stock_snapshot()
        self.assertEqual(snapshot["stock_applied_vouchers"], 1)
        self.assertGreaterEqual(snapshot["devices_recovered"], 1)


class TestTwoInTransitReceipts(ReturnFlowTestBase):
    """同一设备两份在途回执：现场回收 + 装备端归还申请，互不替代。"""

    def test_two_receipts_share_same_voucher(self):
        _, code = self.create_device("乙组")
        voucher, _ = equipment_return_service.create_voucher(device_code=code, team="乙组")
        voucher_no = voucher["voucher_no"]

        # 装备端归还申请
        v1, _ = equipment_return_service.submit_return_application(
            voucher_no=voucher_no, team="乙组"
        )
        # 现场回收
        v2, _ = equipment_return_service.confirm_field_recovery(
            voucher_no=voucher_no, team="乙组"
        )
        self.assertEqual(v1["voucher_no"], v2["voucher_no"])
        self.assertEqual(v2["field_receipt"]["source"], "现场回收")
        self.assertEqual(v2["return_receipt"]["source"], "装备端归还申请")
        self.assertEqual(v2["status"], STATUS_AWAIT_STORE)

    def test_voucher_no_cross_check_mismatch_rejected(self):
        _, code_a = self.create_device("甲组")
        _, code_b = self.create_device("乙组")
        va, _ = equipment_return_service.create_voucher(device_code=code_a, team="甲组")
        vb, _ = equipment_return_service.create_voucher(device_code=code_b, team="乙组")

        # 拿 A 的凭据号去确认 B 的设备：核对失败
        result, msg = equipment_return_service.confirm_field_recovery(
            voucher_no=va["voucher_no"], device_code=code_b, team="乙组"
        )
        self.assertIsNone(result)
        self.assertIn("不一致", msg)

        # 装备端归还同样核对
        result, msg = equipment_return_service.submit_return_application(
            voucher_no=vb["voucher_no"], device_code=code_a, team="甲组"
        )
        self.assertIsNone(result)
        self.assertIn("不一致", msg)

    def test_action_without_voucher_is_guided_to_register(self):
        device, code = self.create_device("丙组")
        # 追踪设备回收接口在缺少回库交接凭据时给出明确受理引导
        entry, msg = service_for("tracking_device").run_action(
            device["id"], "回收设备", {"team": "丙组"}
        )
        self.assertIsNone(entry)
        self.assertIn("回库交接凭据", msg)


class TestTeamAuthority(ReturnFlowTestBase):
    """只有原领用组可确认实物移交，其他队伍同编号记录不能验收。"""

    def test_other_team_cannot_confirm_recovery(self):
        _, code = self.create_device("甲组")
        voucher, _ = equipment_return_service.create_voucher(device_code=code, team="甲组")

        result, msg = equipment_return_service.confirm_field_recovery(
            voucher_no=voucher["voucher_no"], team="乙组"
        )
        self.assertIsNone(result)
        self.assertIn("原领用组", msg)
        self.assertFalse(
            equipment_return_service.get_voucher(voucher["voucher_no"])["physical_recovered"]
        )

        # 原领用组可以确认
        result, msg = equipment_return_service.confirm_field_recovery(
            voucher_no=voucher["voucher_no"], team="甲组"
        )
        self.assertIsNotNone(result, msg)

    def test_other_team_cannot_accept_into_store(self):
        _, code = self.create_device("甲组")
        voucher, _ = equipment_return_service.create_voucher(device_code=code, team="甲组")
        equipment_return_service.confirm_field_recovery(
            voucher_no=voucher["voucher_no"], team="甲组"
        )
        result, msg = equipment_return_service.accept_into_store(
            voucher_no=voucher["voucher_no"], team="乙组同编号记录", actor="其他队伍"
        )
        self.assertIsNone(result)
        self.assertIn("不能验收", msg)


class TestIssueGuardAndLegacy(ReturnFlowTestBase):
    """设备尚在野外/拒收未解除不得确认出库；旧领用沿用已有验收归属。"""

    def test_cannot_issue_while_device_in_field(self):
        _, code = self.create_device("甲组")
        equipment = self.create_equipment(code)
        voucher, _ = equipment_return_service.create_voucher(
            device_code=code, team="甲组", equipment_id=equipment["id"]
        )
        # 凭据存在但实物未回收
        blocked = equipment_return_service.guard_equipment_issue_by_id(equipment["id"])
        self.assertIsNotNone(blocked)
        self.assertIn("尚在野外", blocked)

        entry, msg = service_for("equipment_mgmt").run_action(
            equipment["id"], "确认领用", {"device_code": code}
        )
        self.assertIsNone(entry)
        self.assertIn("不得确认出库", msg)

        # 回收后解除野外阻塞，但若无拒收则可放行
        equipment_return_service.confirm_field_recovery(
            voucher_no=voucher["voucher_no"], team="甲组"
        )
        self.assertIsNone(
            equipment_return_service.guard_equipment_issue_by_id(equipment["id"])
        )

    def test_rejection_blocks_issue_until_closed(self):
        _, code = self.create_device("甲组")
        equipment = self.create_equipment(code)
        voucher, _ = equipment_return_service.create_voucher(
            device_code=code, team="甲组", equipment_id=equipment["id"]
        )
        equipment_return_service.confirm_field_recovery(
            voucher_no=voucher["voucher_no"], team="甲组"
        )
        equipment_return_service.reject_return(
            voucher_no=voucher["voucher_no"], reason="天线损坏"
        )
        blocked = equipment_return_service.guard_equipment_issue_by_id(equipment["id"])
        self.assertIsNotNone(blocked)
        self.assertIn("拒收", blocked)

        equipment_return_service.close_rejection(voucher_no=voucher["voucher_no"])
        self.assertIsNone(
            equipment_return_service.guard_equipment_issue_by_id(equipment["id"])
        )

    def test_legacy_equipment_without_voucher_keeps_old_behavior(self):
        equipment = self.create_equipment("NO-SUCH-DEVICE")
        # 没有任何回库交接凭据：守卫不拦截，通用动作照常
        self.assertIsNone(
            equipment_return_service.guard_equipment_issue_by_id(equipment["id"])
        )
        entry, msg = service_for("equipment_mgmt").run_action(equipment["id"], "确认领用")
        self.assertIsNotNone(entry, msg)
        self.assertEqual(entry["status"], "已领用")

    def test_close_rejection_requires_physical_recovery(self):
        _, code = self.create_device("甲组")
        voucher, _ = equipment_return_service.create_voucher(device_code=code, team="甲组")
        equipment_return_service.reject_return(
            voucher_no=voucher["voucher_no"], reason="缺损"
        )
        result, msg = equipment_return_service.close_rejection(
            voucher_no=voucher["voucher_no"]
        )
        self.assertIsNone(result)
        self.assertIn("实物回收", msg)


class TestSingleOpenVoucherAndResubmit(ReturnFlowTestBase):
    """同一设备只允许一张未关闭凭据；重新送验继承原实物回收事实。"""

    def test_only_one_open_voucher_per_device(self):
        _, code = self.create_device("甲组")
        first, _ = equipment_return_service.create_voucher(device_code=code, team="甲组")
        second, msg = equipment_return_service.create_voucher(device_code=code, team="甲组")
        self.assertIsNone(second)
        self.assertIn("已存在未关闭", msg)

        # 入库后该设备可再次受理（已确认回库的设备只对应一个已关闭凭据）
        equipment_return_service.confirm_field_recovery(
            voucher_no=first["voucher_no"], team="甲组"
        )
        equipment_return_service.accept_into_store(voucher_no=first["voucher_no"])
        third, msg = equipment_return_service.create_voucher(device_code=code, team="甲组")
        self.assertIsNotNone(third, msg)

    def test_resubmit_keeps_physical_recovery_fact(self):
        _, code = self.create_device("甲组")
        equipment = self.create_equipment(code)
        self.issue_equipment(equipment)
        stock_before = self.stock_count()
        origin, _ = equipment_return_service.create_voucher(
            device_code=code, team="甲组", equipment_id=equipment["id"]
        )
        origin_no = origin["voucher_no"]
        equipment_return_service.submit_return_application(
            voucher_no=origin_no, team="甲组"
        )
        equipment_return_service.confirm_field_recovery(
            voucher_no=origin_no, team="甲组", actor="原回收员"
        )
        equipment_return_service.reject_return(
            voucher_no=origin_no, reason="外壳开裂"
        )

        # 现场端重新送验
        new_voucher, msg = equipment_return_service.resubmit_for_inspection(
            origin_voucher_no=origin_no, actor="现场班长"
        )
        self.assertIsNotNone(new_voucher, msg)
        self.assertEqual(new_voucher["status"], STATUS_AWAIT_STORE)
        self.assertTrue(new_voucher["physical_recovered"])
        self.assertEqual(new_voucher["origin_voucher_no"], origin_no)
        self.assertEqual(new_voucher["recovered_by"], "原回收员")
        self.assertTrue(new_voucher["damaged"], "损坏事实随重新送验保留")

        origin_after = equipment_return_service.get_voucher(origin_no)
        self.assertEqual(origin_after["status"], STATUS_RESUBMITTED)
        self.assertEqual(origin_after["superseded_by"], new_voucher["voucher_no"])
        # 原凭据的实物回收事实仍然留存
        self.assertTrue(origin_after["physical_recovered"])

        # 新凭据可直接验收入库，库存只增加一次
        accepted, msg = equipment_return_service.accept_into_store(
            voucher_no=new_voucher["voucher_no"], actor="下一班库管"
        )
        self.assertIsNotNone(accepted, msg)
        self.assertEqual(accepted["status"], STATUS_STORED)
        self.assertEqual(self.stock_count(), stock_before + 1)

        # 下一班沿新凭据办理，原凭据不再出现在入口
        intake = equipment_return_service.next_shift_intake()
        nos = [item["voucher_no"] for item in intake["items"]]
        self.assertNotIn(origin_no, nos)

    def test_continue_along_return_application_next_shift(self):
        """下一班沿回执关联的归还申请接着办：不重新送验，直接在原凭据验收。"""
        _, code = self.create_device("丁组")
        voucher, _ = equipment_return_service.create_voucher(device_code=code, team="丁组")
        equipment_return_service.submit_return_application(
            voucher_no=voucher["voucher_no"], team="丁组"
        )
        equipment_return_service.confirm_field_recovery(
            voucher_no=voucher["voucher_no"], team="丁组"
        )
        intake = equipment_return_service.next_shift_intake()
        item = next(
            it for it in intake["items"] if it["voucher_no"] == voucher["voucher_no"]
        )
        self.assertIsNotNone(item["return_receipt"])
        accepted, msg = equipment_return_service.accept_into_store(
            voucher_no=voucher["voucher_no"], actor="下一班库管"
        )
        self.assertIsNotNone(accepted, msg)


class TestRouterWiring(ReturnFlowTestBase):
    """通过路由函数直接验证 FastAPI 层的入参契约与串联效果。"""

    def test_router_end_to_end_and_http_400(self):
        from fastapi import HTTPException

        _, code = self.create_device("甲组")
        created = return_router.create_voucher(
            VoucherCreatePayload(device_code=code, team="甲组", actor="甲组组长")
        )
        voucher_no = created["voucher"]["voucher_no"]

        return_router.submit_return_application(
            voucher_no, VoucherActionPayload(team="甲组", actor="甲组队员")
        )
        with self.assertRaises(HTTPException) as ctx:
            # 其他队伍不能确认实物移交 -> 400
            return_router.confirm_field_recovery(
                voucher_no, VoucherActionPayload(team="乙组", actor="乙组队员")
            )
        self.assertEqual(ctx.exception.status_code, 400)

        recovery = return_router.confirm_field_recovery(
            voucher_no, VoucherActionPayload(team="甲组", actor="甲组回收员")
        )
        self.assertTrue(recovery["voucher"]["physical_recovered"])

        stored = return_router.accept_into_store(
            voucher_no, VoucherActionPayload(actor="库管")
        )
        self.assertEqual(stored["voucher"]["status"], STATUS_STORED)

        listed = return_router.list_vouchers(device_code=code)
        self.assertEqual(len(listed["items"]), 1)

    def test_tracking_action_payload_carries_voucher_context(self):
        device, code = self.create_device("甲组")
        created = return_router.create_voucher(
            VoucherCreatePayload(device_code=code, team="甲组")
        )
        voucher_no = created["voucher"]["voucher_no"]
        # 通用动作接口的扩展载荷（voucher_no/team）能透传到领域服务
        payload = ActionPayload(action="回收设备", voucher_no=voucher_no, team="甲组")
        entry, msg = service_for("tracking_device").run_action(
            device["id"], payload.action,
            payload.model_dump(exclude={"action", "remark"}, exclude_none=True),
        )
        self.assertIsNotNone(entry, msg)
        self.assertEqual(entry["status"], "已回收")
        self.assertTrue(
            equipment_return_service.get_voucher(voucher_no)["physical_recovered"]
        )

    def test_equipment_return_action_links_voucher(self):
        _, code = self.create_device("甲组")
        equipment = self.create_equipment(code)
        self.issue_equipment(equipment)
        created = return_router.create_voucher(
            VoucherCreatePayload(
                device_code=code, team="甲组", equipment_id=equipment["id"]
            )
        )
        voucher_no = created["voucher"]["voucher_no"]
        entry, msg = service_for("equipment_mgmt").run_action(
            equipment["id"],
            "归还登记",
            {"voucher_no": voucher_no, "team": "甲组", "device_code": code},
        )
        self.assertIsNotNone(entry, msg)
        self.assertIn(voucher_no, msg)
        voucher = equipment_return_service.get_voucher(voucher_no)
        self.assertIsNotNone(voucher["return_receipt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
