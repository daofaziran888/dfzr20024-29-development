<template>
  <section class="page environment-page">
    <header class="page-head">
      <div>
        <h2>库房环境核对窗口</h2>
        <p class="page-desc">
          区分没有数据、读数无效、临时读取失败与正常测量；安排库房复测、办理环境复测交接单，并据此核验移库申请。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="reload-env" @click="reload">刷新核对结论</button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">在管库房</span>
        <strong class="stat-value">{{ rooms.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">未知环境库房</span>
        <strong class="stat-value">{{ unknownCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">复测中库房</span>
        <strong class="stat-value">{{ retestingCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">冲突任务</span>
        <strong class="stat-value">{{ conflictCount }}</strong>
      </article>
    </div>

    <div class="table-scroll">
      <table class="data-table" data-testid="room-table">
        <thead>
          <tr>
            <th>库房编号</th>
            <th>环境状态</th>
            <th>缺测类型</th>
            <th>正常依据（读数/时间/设备）</th>
            <th>待确认补录</th>
            <th>有效复测任务</th>
            <th>复测状态/领取人</th>
            <th>冲突说明</th>
            <th>办理</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="room in rooms" :key="room.库房编号" :data-testid="`room-${room.库房编号}`" :data-env="room.环境状态">
            <td>{{ room.库房编号 }}<br /><small>{{ room.管理员 }}</small></td>
            <td>
              <span class="env-badge" :class="envClass(room.环境状态)">{{ room.环境状态 }}</span>
            </td>
            <td>{{ room.缺测类型 || '—' }}</td>
            <td>
              <template v-if="room.依据读数ID">
                #{{ room.依据读数ID }} {{ room.温度 }}/{{ room.湿度 }}<br />
                <small>{{ room.记录时间 }} · {{ room.设备编号 }}</small>
                <em v-if="room.是否异常 === '是'" class="error-text">（读数异常但依据有效）</em>
              </template>
              <span v-else class="muted">无本库房确认依据</span>
            </td>
            <td>{{ room.待确认补录数 }}</td>
            <td>{{ room.有效复测任务 || '—' }}</td>
            <td>
              <template v-if="room.复测任务状态">{{ room.复测任务状态 }}<br /><small>{{ room.复测领取人 || '待领取' }}</small></template>
              <span v-else class="muted">—</span>
            </td>
            <td><span v-if="room.冲突说明" class="conflict-text">{{ room.冲突说明 }}</span><span v-else>—</span></td>
            <td class="row-actions">
              <button class="link" type="button" @click="openRoom(room.库房编号)">办理</button>
            </td>
          </tr>
          <tr v-if="!rooms.length">
            <td colspan="9" class="empty-state">暂无库房数据</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 单库房办理页：先区分缺测情形，再进入同一复测任务核对 -->
    <div v-if="selectedRoom" class="modal-backdrop" data-testid="room-modal" @click.self="closeRoom">
      <div class="modal room-modal">
        <div class="modal-head">
          <h3>库房 {{ selectedRoom }} 环境核对办理</h3>
          <button class="btn ghost" type="button" @click="closeRoom">关闭</button>
        </div>

        <template v-if="detail">
        <section class="detail-block">
          <h4>一、环境核对结论</h4>
          <dl class="kv-grid">
            <dt>环境状态</dt><dd><span class="env-badge" :class="envClass(detail.环境核对.环境状态)">{{ detail.环境核对.环境状态 }}</span></dd>
            <dt>缺测类型</dt><dd>{{ detail.环境核对.缺测类型 || '—' }}</dd>
            <dt>待确认补录</dt><dd>{{ detail.环境核对.待确认补录数 }} 条（未确认读数不能作为本库房依据）</dd>
          </dl>
        </section>

        <section class="detail-block">
          <h4>二、安排库房复测（环境复测交接单）</h4>
          <form class="inline-form" @submit.prevent="onArrange">
            <label>
              <span>缺测情形（先区分再进入同一复测任务）</span>
              <select v-model="arrangeForm.缺测类型" data-testid="gap-type">
                <option value="没有数据">没有数据</option>
                <option value="读数无效">读数无效</option>
                <option value="临时读取失败">临时读取失败</option>
              </select>
            </label>
            <label>
              <span>安排人</span>
              <input v-model="arrangeForm.安排人" placeholder="管理员" />
            </label>
            <button class="btn primary" type="submit" :disabled="busy">{{ busy ? '办理中…' : '安排复测' }}</button>
          </form>
          <p class="hint">同一库房同一次缺测办理只对应一张有效复测任务；断线重试返回原任务号与原经办范围。</p>
        </section>

        <section v-if="activeTask" class="detail-block" data-testid="active-task">
          <h4>三、当前有效复测任务 {{ activeTask.任务号 }}</h4>
          <dl class="kv-grid">
            <dt>状态</dt><dd>{{ activeTask.status }}</dd>
            <dt>缺测类型</dt><dd>{{ activeTask.缺测类型 }}</dd>
            <dt>经办范围</dt><dd>{{ activeTask.经办范围.join('、') }}</dd>
            <dt>领取人/时间</dt><dd>{{ activeTask.领取人 || '待领取' }} {{ activeTask.领取时间 }}</dd>
            <dt>复测读数</dt>
            <dd>
              <template v-if="activeTask.复测读数ID">
                #{{ activeTask.复测读数ID }} · {{ activeTask.复测时间 }} · {{ activeTask.复测设备 }}
                （{{ activeTask.复测温度 }}℃ / {{ activeTask.复测湿度 }}%）
              </template>
              <span v-else class="muted">尚未实测</span>
            </dd>
            <dt>冲突说明</dt><dd><span v-if="activeTask.冲突说明" class="conflict-text">{{ activeTask.冲突说明 }}</span><span v-else>无</span></dd>
          </dl>

          <div class="row-actions task-actions">
            <button v-if="activeTask.status === '待领取'" class="btn" type="button" :disabled="busy" @click="onClaim">现场领取</button>
            <button v-if="activeTask.status === '已领取' || activeTask.status === '已实测'" class="btn" type="button" @click="showMeasure = !showMeasure">
              {{ showMeasure ? '收起实测' : '登记实测结果' }}
            </button>
            <button v-if="activeTask.status === '已实测'" class="btn primary" type="button" :disabled="busy" @click="onConfirm">确认复测结果</button>
            <button v-if="activeTask.status !== '已完成' && activeTask.status !== '已作废'" class="btn ghost" type="button" :disabled="busy" @click="onVoid">作废并解除现场责任</button>
          </div>

          <form v-if="showMeasure && ['已领取', '已实测'].includes(activeTask.status)" class="inline-form" @submit.prevent="onMeasure">
            <label><span>复测设备</span><input v-model="measureForm.复测设备" required placeholder="TH-FIELD-01" /></label>
            <label><span>复测记录时间</span><input v-model="measureForm.复测时间" required placeholder="2026-12-06 14:30" /></label>
            <label><span>温度℃</span><input v-model="measureForm.复测温度" required placeholder="20.1" /></label>
            <label><span>湿度%</span><input v-model="measureForm.复测湿度" required placeholder="49.5" /></label>
            <button class="btn primary" type="submit" :disabled="busy">提交实测</button>
          </form>
        </section>

        <section class="detail-block">
          <h4>四、本库房全部复测交接单</h4>
          <div class="table-scroll">
            <table class="data-table compact">
              <thead>
                <tr><th>任务号</th><th>缺测类型</th><th>状态</th><th>领取人</th><th>复测时间/设备</th><th>锁定读数</th><th>冲突</th></tr>
              </thead>
              <tbody>
                <tr v-for="task in detail.全部复测任务" :key="task.id">
                  <td>{{ task.任务号 }}</td>
                  <td>{{ task.缺测类型 }}</td>
                  <td>{{ task.status }}</td>
                  <td>{{ task.领取人 || '—' }}</td>
                  <td>{{ task.复测时间 || '—' }} {{ task.复测设备 }}</td>
                  <td>{{ task.复测读数ID ?? '—' }}</td>
                  <td><span v-if="task.冲突说明" class="conflict-text">有</span><span v-else>—</span></td>
                </tr>
                <tr v-if="!detail.全部复测任务.length"><td colspan="7" class="empty-state">暂无复测任务</td></tr>
              </tbody>
            </table>
          </div>
        </section>
        </template>
        <p v-else class="muted">正在加载核对详情…</p>

        <p v-if="actionMessage" class="action-msg" :class="{ 'error-text': !lastOk }">{{ actionMessage }}</p>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  arrangeRetest,
  claimRetest,
  confirmRetest,
  loadEnvironmentRooms,
  loadRoomDetail,
  submitMeasurement,
  voidRetest,
  type EnvironmentRoom,
  type RetestTask,
  type RoomDetail,
} from '@/api/environment'

const rooms = ref<EnvironmentRoom[]>([])
const detail = ref<RoomDetail | null>(null)
const selectedRoom = ref('')
const errorMessage = ref('')
const actionMessage = ref('')
const lastOk = ref(true)
const busy = ref(false)
const showMeasure = ref(false)

const arrangeForm = ref({ 缺测类型: '没有数据', 安排人: '管理员' })
const measureForm = ref({ 复测设备: '', 复测时间: '', 复测温度: '', 复测湿度: '' })

const unknownCount = computed(() => rooms.value.filter((room) => room.环境状态 === '未知环境').length)
const retestingCount = computed(() => rooms.value.filter((room) => room.有效复测任务).length)
const conflictCount = computed(() => rooms.value.filter((room) => room.冲突说明).length)
const activeTask = computed<RetestTask | null>(() => detail.value?.有效复测任务 ?? null)

function envClass(status: string): string {
  if (status === '正常依据') return 'env-ok'
  if (status === '未知环境') return 'env-unknown'
  return 'env-pending'
}

async function reload() {
  errorMessage.value = ''
  try {
    rooms.value = await loadEnvironmentRooms()
    if (selectedRoom.value) await refreshDetail()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '库房环境读取失败'
  }
}

async function refreshDetail() {
  detail.value = await loadRoomDetail(selectedRoom.value)
}

async function openRoom(roomNo: string) {
  selectedRoom.value = roomNo
  actionMessage.value = ''
  arrangeForm.value.缺测类型 = rooms.value.find((room) => room.库房编号 === roomNo)?.缺测类型 || '没有数据'
  await refreshDetail()
}

function closeRoom() {
  selectedRoom.value = ''
  detail.value = null
  showMeasure.value = false
  actionMessage.value = ''
}

function report(ok: boolean, message: string) {
  lastOk.value = ok
  actionMessage.value = message
}

async function onArrange() {
  busy.value = true
  try {
    const result = await arrangeRetest({ 库房编号: selectedRoom.value, ...arrangeForm.value })
    report(result.ok, result.message)
    await Promise.all([refreshDetail(), reload()])
  } finally {
    busy.value = false
  }
}

async function onClaim() {
  const task = activeTask.value
  if (!task) return
  busy.value = true
  try {
    const result = await claimRetest(task.id, '现场复测人员')
    report(result.ok, result.message)
    await Promise.all([refreshDetail(), reload()])
  } finally {
    busy.value = false
  }
}

async function onMeasure() {
  const task = activeTask.value
  if (!task) return
  busy.value = true
  try {
    const result = await submitMeasurement(task.id, { ...measureForm.value })
    report(result.ok, result.message)
    if (result.ok) showMeasure.value = false
    await Promise.all([refreshDetail(), reload()])
  } finally {
    busy.value = false
  }
}

async function onConfirm() {
  const task = activeTask.value
  if (!task) return
  busy.value = true
  try {
    const result = await confirmRetest(task.id)
    report(result.ok, result.message)
    await Promise.all([refreshDetail(), reload()])
  } finally {
    busy.value = false
  }
}

async function onVoid() {
  const task = activeTask.value
  if (!task) return
  busy.value = true
  try {
    const result = await voidRetest(task.id, '补录确认与现场复测冲突，作废复测任务并解除现场责任')
    report(result.ok, result.message)
    await Promise.all([refreshDetail(), reload()])
  } finally {
    busy.value = false
  }
}

onMounted(reload)
</script>

<style scoped>
.environment-page .muted {
  color: var(--muted);
}
.env-badge {
  display: inline-block;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.env-ok {
  background: #dcefdc;
  color: #1d6b32;
}
.env-unknown {
  background: #f3e2d3;
  color: #9a5a1e;
}
.env-pending {
  background: #fdf0c8;
  color: #8a6a12;
}
.conflict-text {
  color: #b42318;
  font-size: 12px;
}
.room-modal {
  width: min(880px, 100%);
}
.modal-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}
.detail-block {
  border-top: 1px solid var(--border);
  padding: 14px 0;
}
.detail-block h4 {
  margin: 0 0 10px;
}
.kv-grid {
  display: grid;
  grid-template-columns: 130px 1fr;
  gap: 6px 12px;
  margin: 0;
  font-size: 13px;
}
.kv-grid dt {
  color: var(--muted);
}
.kv-grid dd {
  margin: 0;
}
.inline-form {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
}
.inline-form label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}
.inline-form input,
.inline-form select {
  padding: 8px;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  font: inherit;
}
.hint {
  font-size: 12px;
  color: var(--muted);
  margin: 8px 0 0;
}
.task-actions {
  margin: 12px 0;
}
.data-table.compact th,
.data-table.compact td {
  padding: 7px 8px;
  font-size: 12px;
}
.action-msg {
  margin-top: 10px;
  font-size: 13px;
}
</style>
