"""回库交接凭据 API：装备归还与追踪设备回收共享的受理和恢复入口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.schemas import VoucherActionPayload, VoucherCreatePayload
from app.services.equipment_return import equipment_return_service

router = APIRouter(prefix="/api/equipment-return", tags=["回库交接凭据"])


def _require(voucher, message: str):
    if voucher is None:
        raise HTTPException(status_code=400, detail=message)
    return voucher


# 固定路径必须注册在 /vouchers/{voucher_no} 之前，否则会被动态路径抢先匹配。
@router.get("/vouchers")
def list_vouchers(device_code: str | None = Query(default=None)):
    """回库交接凭据列表，可按设备编号过滤。"""
    return {"items": equipment_return_service.list_vouchers(device_code)}


@router.get("/next-shift-intake")
def next_shift_intake():
    """下一班受理入口：实物已回收且拒收已解除的待办凭据。"""
    return equipment_return_service.next_shift_intake()


@router.get("/stock-snapshot")
def stock_snapshot():
    """装备库库存、回收端状态与凭据计数快照。"""
    return equipment_return_service.stock_snapshot()


@router.post("/vouchers")
def create_voucher(payload: VoucherCreatePayload):
    voucher, message = equipment_return_service.create_voucher(
        device_code=payload.device_code,
        team=payload.team,
        equipment_id=payload.equipment_id,
        actor=payload.actor,
        note=payload.note,
    )
    if voucher is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "voucher": voucher}


@router.get("/vouchers/{voucher_no}")
def get_voucher(voucher_no: str):
    voucher = equipment_return_service.get_voucher(voucher_no)
    if voucher is None:
        raise HTTPException(status_code=404, detail=f"回库交接凭据 {voucher_no} 不存在")
    return voucher


@router.post("/vouchers/{voucher_no}/return-application")
def submit_return_application(voucher_no: str, payload: VoucherActionPayload):
    """装备端归还申请：与现场回收核对同一张凭据的在途回执。"""
    voucher, message = equipment_return_service.submit_return_application(
        voucher_no=voucher_no,
        device_code=payload.device_code,
        team=payload.team,
        actor=payload.actor,
        note=payload.note,
    )
    _require(voucher, message)
    return {"ok": True, "message": message, "voucher": voucher}


@router.post("/vouchers/{voucher_no}/field-recovery")
def confirm_field_recovery(voucher_no: str, payload: VoucherActionPayload):
    """现场端实物回收确认：仅原领用组可确认，重复投递幂等且不增加库存。"""
    voucher, message = equipment_return_service.confirm_field_recovery(
        voucher_no=voucher_no,
        device_code=payload.device_code,
        team=payload.team,
        actor=payload.actor,
        note=payload.note,
    )
    _require(voucher, message)
    return {"ok": True, "message": message, "voucher": voucher}


@router.post("/vouchers/{voucher_no}/backfill-recovery")
def backfill_field_recovery(voucher_no: str, payload: VoucherActionPayload):
    """库管补办：凭已发生的回收事实补录，不重复增加库存。"""
    voucher, message = equipment_return_service.backfill_field_recovery(
        voucher_no=voucher_no, actor=payload.actor, note=payload.note
    )
    _require(voucher, message)
    return {"ok": True, "message": message, "voucher": voucher}


@router.post("/vouchers/{voucher_no}/reject")
def reject_return(voucher_no: str, payload: VoucherActionPayload):
    """库管因缺损发起拒收；拒收未解除不得发给下一班。"""
    voucher, message = equipment_return_service.reject_return(
        voucher_no=voucher_no, reason=payload.reason or "", actor=payload.actor
    )
    _require(voucher, message)
    return {"ok": True, "message": message, "voucher": voucher}


@router.post("/vouchers/{voucher_no}/close-rejection")
def close_rejection(voucher_no: str, payload: VoucherActionPayload):
    """现场回收完成后关闭拒收申请，损坏标记保留。"""
    voucher, message = equipment_return_service.close_rejection(
        voucher_no=voucher_no, actor=payload.actor, note=payload.note
    )
    _require(voucher, message)
    return {"ok": True, "message": message, "voucher": voucher}


@router.post("/vouchers/{voucher_no}/accept")
def accept_into_store(voucher_no: str, payload: VoucherActionPayload):
    """库管验收入库：首次验收增加一次库存，重复投递幂等。"""
    voucher, message = equipment_return_service.accept_into_store(
        voucher_no=voucher_no, actor=payload.actor, team=payload.team, note=payload.note
    )
    _require(voucher, message)
    return {"ok": True, "message": message, "voucher": voucher}


@router.post("/vouchers/{voucher_no}/resubmit")
def resubmit_for_inspection(voucher_no: str, payload: VoucherActionPayload):
    """现场端重新送验：生成继承原实物回收事实的新凭据。"""
    voucher, message = equipment_return_service.resubmit_for_inspection(
        origin_voucher_no=voucher_no, actor=payload.actor, note=payload.note
    )
    _require(voucher, message)
    return {"ok": True, "message": message, "voucher": voucher}
