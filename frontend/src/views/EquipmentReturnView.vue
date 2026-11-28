<template>
  <section class="page" data-module="equipment_return">
    <header class="page-head">
      <div>
        <h2>回库交接凭据</h2>
        <p class="page-desc">
          装备归还与追踪设备回收共享同一张回库交接凭据：现场实物回收、装备端归还申请、库管拒收/验收与下一班受理全程留痕。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create-voucher" type="button" @click="openCreate">登记回库交接凭据</button>
        <button class="btn" type="button" @click="reloadAll">刷新</button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="card in snapshotCards" :key="card.label" class="stat-card">
        <span class="stat-label">{{ card.label }}</span>
        <strong class="stat-value">{{ card.value }}</strong>
      </article>
    </div>

    <section class="intake-panel" data-testid="next-shift-intake">
      <h3>下一班受理入口</h3>
      <p class="page-desc">
        仅展示实物已回收且拒收已解除的凭据；拒收未解除或设备尚在野外的凭据不会发给下一班。
      </p>
      <table v-if="intakeItems.length" class="data-table">
        <thead>
          <tr>
            <th>凭据号</th><th>设备编号</th><th>原领用组</th><th>回收方式</th><th>缺损</th><th>可接续动作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in intakeItems" :key="item.voucher_no" :data-testid="`intake-${item.voucher_no}`">
            <td>{{ item.voucher_no }}</td>
            <td>{{ item.device_code }}</td>
            <td>{{ item.team }}</td>
            <td>{{ item.recovered_via ?? '—' }}</td>
            <td>
              <span :class="['tag', item.damaged ? 'tag-danger' : 'tag-ok']">
                {{ item.damaged ? '缺损待维修' : '完好' }}
              </span>
            </td>
            <td>{{ item.next_actions.join('、') }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="empty-state">当前没有可发给下一班的回库交接凭据。</p>
    </section>

    <form class="filter-bar" @submit.prevent="reloadVouchers">
      <label class="filter-item">
        <span>设备编号</span>
        <input v-model="deviceFilter" data-testid="voucher-filter" placeholder="按设备编号检索凭据" />
      </label>
      <button class="btn" data-testid="voucher-query" type="submit">查询</button>
      <button class="btn ghost" type="button" @click="deviceFilter = ''; reloadVouchers()">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th>凭据号</th><th>设备编号</th><th>原领用组</th><th>状态</th>
          <th>现场回收回执</th><th>归还申请回执</th><th>实物回收</th><th>缺损/拒收</th><th>库存</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="voucher in vouchers" :key="voucher.voucher_no" :data-testid="`voucher-${voucher.voucher_no}`" :data-status="voucher.status">
          <td>{{ voucher.voucher_no }}</td>
          <td>{{ voucher.device_code }}</td>
          <td>{{ voucher.team }}</td>
          <td>
            <span :class="['tag', statusTagClass(voucher.status)]">{{ voucher.status }}</span>
            <small v-if="voucher.origin_voucher_no" class="muted">（源自 {{ voucher.origin_voucher_no }}）</small>
          </td>
          <td>{{ voucher.field_receipt ? '已回执' : '未回执' }}</td>
          <td>{{ voucher.return_receipt ? '已申请' : '未申请' }}</td>
          <td>
            <span :class="['tag', voucher.physical_recovered ? 'tag-ok' : 'tag-warn']">
              {{ voucher.physical_recovered ? `已回收·${voucher.recovered_via ?? ''}` : '在野外' }}
            </span>
          </td>
          <td>
            <span v-if="voucher.rejected" :class="['tag', voucher.reject_closed ? 'tag-warn' : 'tag-danger']">
              {{ voucher.reject_closed ? '拒收已关闭' : '拒收待处理' }}
            </span>
            <span v-else class="tag tag-ok">无拒收</span>
          </td>
          <td>
            <span :class="['tag', voucher.stock_applied ? 'tag-ok' : 'tag-warn']">
              {{ voucher.stock_applied ? '已计库存一次' : '未计库存' }}
            </span>
          </td>
          <td class="row-actions">
            <button class="link" type="button" @click="openDetail(voucher)">详情</button>
            <button
              v-if="canReturnApply(voucher)" class="link" type="button"
              @click="withActor((actor) => doAction(() => submitReturnApplication(voucher.voucher_no, { team: voucher.team, actor })))"
            >归还申请</button>
            <button
              v-if="canFieldRecover(voucher)" class="link" type="button"
              @click="withActor((actor) => doAction(() => confirmFieldRecovery(voucher.voucher_no, { team: voucher.team, actor })))"
            >现场回收确认</button>
            <button
              v-if="canBackfill(voucher)" class="link" type="button"
              @click="withActor((actor) => doAction(() => backfillFieldRecovery(voucher.voucher_no, { actor })))"
            >库管补办回收</button>
            <button
              v-if="canReject(voucher)" class="link danger" type="button"
              @click="openReject(voucher)"
            >发起拒收</button>
            <button
              v-if="canCloseRejection(voucher)" class="link" type="button"
              @click="withActor((actor) => doAction(() => closeRejection(voucher.voucher_no, { actor })))"
            >关闭拒收</button>
            <button
              v-if="canAccept(voucher)" class="link" type="button"
              @click="withActor((actor) => doAction(() => acceptIntoStore(voucher.voucher_no, { actor })))"
            >验收入库</button>
            <button
              v-if="canResubmit(voucher)" class="link" type="button"
              @click="withActor((actor) => doAction(() => resubmitForInspection(voucher.voucher_no, { actor })))"
            >重新送验</button>
          </td>
        </tr>
        <tr v-if="!vouchers.length">
          <td colspan="10" class="empty-state">暂无回库交接凭据，先登记一张接续装备归还与设备回收。</td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-voucher-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记回库交接凭据</h3>
        <label class="create-field"><span>设备编号 *</span><input v-model="createForm.device_code" data-testid="create-device-code" required /></label>
        <label class="create-field"><span>原领用组 *</span><input v-model="createForm.team" data-testid="create-team" required /></label>
        <label class="create-field"><span>装备档案ID（可选）</span><input v-model.number="createForm.equipment_id" data-testid="create-equipment-id" type="number" /></label>
        <label class="create-field"><span>经办人</span><input v-model="createForm.actor" data-testid="create-actor" /></label>
        <label class="create-field"><span>备注</span><input v-model="createForm.note" data-testid="create-note" /></label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create-voucher" type="submit" :disabled="busy">确认登记</button>
        </div>
      </form>
    </div>

    <div v-if="rejectTarget" class="modal-backdrop" data-testid="reject-modal">
      <form class="modal" @submit.prevent="submitReject">
        <h3>发起拒收 · {{ rejectTarget.voucher_no }}</h3>
        <label class="create-field"><span>缺损原因 *</span><input v-model="rejectReason" data-testid="reject-reason" required /></label>
        <div class="page-actions">
          <button class="btn" type="button" @click="rejectTarget = null">取消</button>
          <button class="btn primary" type="submit" :disabled="busy">确认拒收</button>
        </div>
      </form>
    </div>

    <div v-if="detail" class="modal-backdrop" data-testid="detail-modal" @click.self="detail = null">
      <div class="modal">
        <h3>凭据详情 · {{ detail.voucher_no }}</h3>
        <ul class="detail-grid">
          <li>设备编号：{{ detail.device_code }}</li>
          <li>原领用组：{{ detail.team }}</li>
          <li>当前状态：{{ detail.status }}</li>
          <li>实物回收：{{ detail.physical_recovered ? `${detail.recovered_via}（${detail.recovered_by} @ ${detail.recovered_at}）` : '尚未回收' }}</li>
          <li>拒收：{{ detail.rejected ? `${detail.reject_closed ? '已关闭' : '待处理'}，原因：${detail.reject_reason}` : '无' }}</li>
          <li>库存：{{ detail.stock_applied ? `已计一次（${detail.stored_by} @ ${detail.stored_at}）` : '未计库存' }}</li>
          <li v-if="detail.origin_voucher_no">来源凭据：{{ detail.origin_voucher_no }}</li>
          <li v-if="detail.superseded_by">接续凭据：{{ detail.superseded_by }}</li>
        </ul>
        <h4>交接事件链（原实物回收事实全程留存）</h4>
        <ol class="event-list">
          <li v-for="(event, index) in detail.events" :key="index">
            <span class="muted">{{ event.at }} · {{ event.actor }}</span>
            <div>{{ event.event }}</div>
          </li>
        </ol>
        <div class="page-actions"><button class="btn" type="button" @click="detail = null">关闭</button></div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ vouchers.length }} 张凭据</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  acceptIntoStore,
  backfillFieldRecovery,
  closeRejection,
  confirmFieldRecovery,
  createVoucher,
  listVouchers,
  nextShiftIntake,
  rejectReturn,
  resubmitForInspection,
  stockSnapshot,
  submitReturnApplication,
} from '@/api/equipment-return'
import type { NextShiftItem, ReturnVoucher, StockSnapshot } from '@/api/equipment-return'

const CLOSED_STATUSES = new Set(['已入库', '已重新送验'])
const vouchers = ref<ReturnVoucher[]>([])
const intakeItems = ref<NextShiftItem[]>([])
const snapshot = ref<StockSnapshot | null>(null)
const deviceFilter = ref('')
const errorMessage = ref('')
const busy = ref(false)
const showCreate = ref(false)
const detail = ref<ReturnVoucher | null>(null)
const rejectTarget = ref<ReturnVoucher | null>(null)
const rejectReason = ref('')
const createForm = ref({ device_code: '', team: '', equipment_id: null as number | null, actor: '', note: '' })

const snapshotCards = computed(() => {
  const s = snapshot.value
  return [
    { label: '凭据总数', value: s?.vouchers_total ?? 0 },
    { label: '待处理凭据', value: s?.vouchers_open ?? 0 },
    { label: '已入库凭据', value: s?.vouchers_stored ?? 0 },
    { label: '库存已计次数', value: s?.stock_applied_vouchers ?? 0 },
    { label: '装备库在库', value: s ? `${s.equipment_in_store}/${s.equipment_total}` : '—' },
    { label: '设备已回收', value: s?.devices_recovered ?? 0 },
  ]
})

function statusTagClass(status: string): string {
  if (status === '已入库') return 'tag-ok'
  if (status === '拒收待处理') return 'tag-danger'
  if (status === '已重新送验') return 'tag-warn'
  return 'tag-info'
}

// 动作可见性严格对应后端状态机
const canReturnApply = (v: ReturnVoucher) => !CLOSED_STATUSES.has(v.status)
const canFieldRecover = (v: ReturnVoucher) => !CLOSED_STATUSES.has(v.status)
const canBackfill = (v: ReturnVoucher) => !CLOSED_STATUSES.has(v.status) && !v.physical_recovered
const canReject = (v: ReturnVoucher) => !CLOSED_STATUSES.has(v.status)
const canCloseRejection = (v: ReturnVoucher) => v.rejected && !v.reject_closed && v.physical_recovered
const canAccept = (v: ReturnVoucher) => v.physical_recovered && !(v.rejected && !v.reject_closed) && v.status !== '已入库'
const canResubmit = (v: ReturnVoucher) => v.status !== '已入库' && v.status !== '已重新送验'

function openCreate() {
  createForm.value = { device_code: '', team: '', equipment_id: null, actor: '', note: '' }
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await createVoucher({
      device_code: createForm.value.device_code.trim(),
      team: createForm.value.team.trim(),
      equipment_id: createForm.value.equipment_id ?? null,
      actor: createForm.value.actor.trim() || undefined,
      note: createForm.value.note.trim() || undefined,
    })
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '凭据登记失败'
  } finally {
    busy.value = false
  }
}

function openReject(voucher: ReturnVoucher) {
  rejectTarget.value = voucher
  rejectReason.value = ''
}

async function submitReject() {
  if (!rejectTarget.value) return
  busy.value = true
  try {
    const actor = window.prompt('经办人（库管）', '库管') ?? '库管'
    const result = await rejectReturn(rejectTarget.value.voucher_no, { reason: rejectReason.value, actor })
    if (!result.ok) throw new Error(result.message)
    rejectTarget.value = null
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '拒收失败'
  } finally {
    busy.value = false
  }
}

async function withActor(run: (actor: string) => Promise<unknown>) {
  const actor = window.prompt('经办人', '库管') ?? ''
  if (!actor.trim()) return
  await run(actor.trim())
}

async function doAction(task: () => Promise<{ ok: boolean; message: string }>) {
  errorMessage.value = ''
  try {
    const result = await task()
    if (!result.ok) throw new Error(result.message)
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

function openDetail(voucher: ReturnVoucher) {
  detail.value = voucher
}

async function reloadVouchers() {
  try {
    const result = await listVouchers(deviceFilter.value.trim())
    vouchers.value = result.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '凭据读取失败'
  }
}

async function reloadAll() {
  const [voucherResult, intakeResult, snapshotResult] = await Promise.all([
    listVouchers(deviceFilter.value.trim()),
    nextShiftIntake(),
    stockSnapshot(),
  ])
  vouchers.value = voucherResult.items
  intakeItems.value = intakeResult.items
  snapshot.value = snapshotResult
  if (detail.value) {
    const fresh = voucherResult.items.find((item) => item.voucher_no === detail.value?.voucher_no)
    if (fresh) detail.value = fresh
  }
}

onMounted(reloadAll)
</script>

<style scoped>
.intake-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 16px;
  margin-bottom: 16px;
}

.intake-panel h3 {
  margin: 0 0 6px;
}

.tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  border: 1px solid var(--border);
  white-space: nowrap;
}

.tag-ok { background: #dcfce7; border-color: #16a34a; color: #166534; }
.tag-danger { background: #fee2e2; border-color: #dc2626; color: #991b1b; }
.tag-warn { background: #fef3c7; border-color: #d97706; color: #92400e; }
.tag-info { background: #dbeafe; border-color: #2563eb; color: #1e40af; }

.link.danger { color: #b91c1c; }
.muted { color: #64748b; font-size: 12px; }

.detail-grid {
  list-style: none;
  padding: 0;
  margin: 8px 0;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px 16px;
}

.event-list {
  max-height: 240px;
  overflow: auto;
  padding-left: 20px;
}

.event-list li {
  margin-bottom: 8px;
}
</style>
