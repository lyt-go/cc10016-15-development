import { request } from './client'

/** 回库交接凭据：装备归还与追踪设备回收共享的接续凭据。 */
export type ReturnVoucher = {
  voucher_no: string
  device_code: string
  equipment_id: number | null
  team: string
  status: string
  field_receipt: { source: string; submitted_by: string; submitted_at: string; note: string } | null
  return_receipt: { source: string; submitted_by: string; submitted_at: string; note: string } | null
  physical_recovered: boolean
  recovered_by: string | null
  recovered_at: string | null
  recovered_via: string | null
  rejected: boolean
  reject_reason: string | null
  reject_closed: boolean
  damaged: boolean
  stored: boolean
  stored_at: string | null
  stored_by: string | null
  stock_applied: boolean
  superseded_by: string | null
  origin_voucher_no: string | null
  note: string
  created_by: string
  created_at: string
  events: { at: string; actor: string; event: string }[]
}

export type NextShiftItem = {
  voucher_no: string
  device_code: string
  team: string
  status: string
  damaged: boolean
  recovered_at: string | null
  recovered_via: string | null
  return_receipt: ReturnVoucher['return_receipt']
  equipment_id: number | null
  origin_voucher_no: string | null
  next_actions: string[]
}

export type StockSnapshot = {
  equipment_in_store: number
  equipment_total: number
  devices_recovered: number
  vouchers_total: number
  vouchers_stored: number
  vouchers_open: number
  stock_applied_vouchers: number
}

async function asJson<T>(response: Response): Promise<T> {
  const payload = await response.json()
  if (!response.ok) throw new Error(payload.detail ?? '回库交接接口调用失败')
  return payload as T
}

export async function listVouchers(deviceCode = ''): Promise<{ items: ReturnVoucher[] }> {
  const query = deviceCode ? `?device_code=${encodeURIComponent(deviceCode)}` : ''
  return asJson(await request(`/api/equipment-return/vouchers${query}`))
}

export async function getVoucher(voucherNo: string): Promise<ReturnVoucher> {
  return asJson(await request(`/api/equipment-return/vouchers/${encodeURIComponent(voucherNo)}`))
}

export async function createVoucher(input: {
  device_code: string
  team: string
  equipment_id?: number | null
  actor?: string
  note?: string
}): Promise<{ ok: boolean; message: string; voucher: ReturnVoucher }> {
  return asJson(await request('/api/equipment-return/vouchers', {
    method: 'POST',
    body: JSON.stringify(input),
  }))
}

async function postVoucherAction<T>(voucherNo: string, action: string, body: Record<string, unknown> = {}): Promise<T> {
  return asJson(await request(
    `/api/equipment-return/vouchers/${encodeURIComponent(voucherNo)}/${action}`,
    { method: 'POST', body: JSON.stringify(body) },
  ))
}

export const submitReturnApplication = (voucherNo: string, body: { team?: string; actor?: string; note?: string }) =>
  postVoucherAction<{ ok: boolean; message: string; voucher: ReturnVoucher }>(voucherNo, 'return-application', body)

export const confirmFieldRecovery = (voucherNo: string, body: { team?: string; actor?: string; note?: string }) =>
  postVoucherAction<{ ok: boolean; message: string; voucher: ReturnVoucher }>(voucherNo, 'field-recovery', body)

export const backfillFieldRecovery = (voucherNo: string, body: { actor?: string; note?: string }) =>
  postVoucherAction<{ ok: boolean; message: string; voucher: ReturnVoucher }>(voucherNo, 'backfill-recovery', body)

export const rejectReturn = (voucherNo: string, body: { reason: string; actor?: string }) =>
  postVoucherAction<{ ok: boolean; message: string; voucher: ReturnVoucher }>(voucherNo, 'reject', body)

export const closeRejection = (voucherNo: string, body: { actor?: string }) =>
  postVoucherAction<{ ok: boolean; message: string; voucher: ReturnVoucher }>(voucherNo, 'close-rejection', body)

export const acceptIntoStore = (voucherNo: string, body: { actor?: string; team?: string }) =>
  postVoucherAction<{ ok: boolean; message: string; voucher: ReturnVoucher }>(voucherNo, 'accept', body)

export const resubmitForInspection = (voucherNo: string, body: { actor?: string; note?: string }) =>
  postVoucherAction<{ ok: boolean; message: string; voucher: ReturnVoucher }>(voucherNo, 'resubmit', body)

export async function nextShiftIntake(): Promise<{ count: number; items: NextShiftItem[]; stock_snapshot: StockSnapshot }> {
  return asJson(await request('/api/equipment-return/next-shift-intake'))
}

export async function stockSnapshot(): Promise<StockSnapshot> {
  return asJson(await request('/api/equipment-return/stock-snapshot'))
}
