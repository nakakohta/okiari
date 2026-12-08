<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { boardService } from '@/lib/services'
import { compareBoardOrder, nextBoardOrder } from '@/lib/boardOrder'
import { readInputValue } from '@/lib/liveInput'
import { liveFieldKey, useLiveBoard } from '@/composables/useLiveBoard'
import { useCreatedBoardRecord } from '@/composables/useRealtimeBoard'
import { createAutosaveQueue } from '@/lib/autosave'
import type { MDTableCell, MDTableColumn, MDTableLock, MDTableRow } from '@/lib/types'

const props = defineProps<{
  title: string
  floorGroup: 'first' | 'second' | 'third'
  rows: MDTableRow[]
  columns: MDTableColumn[]
  cells: MDTableCell[]
  locks: MDTableLock[]
  canEditStructure: boolean
  canSelectBooth: boolean
  canManageLocks: boolean
  canDelete: boolean
  canEditBooth: (booth: string) => boolean
}>()
const emit = defineEmits<{ refresh: []; error: [message: string] }>()

const localRows = ref<MDTableRow[]>([])
const localColumns = ref<MDTableColumn[]>([])
const values = ref<Record<string, string>>({})
const popupRowId = ref<number | null>(null)
const autosave = createAutosaveQueue()
const composing = new Set<string>()
const live = useLiveBoard()
const acceptCreated = useCreatedBoardRecord()

const boothGroups = {
  first: ['CSL', 'VIP(ブルー)', 'VIP(レッド)', 'その他'],
  second: ['2-1', '2-2', '2-3', '2-4', '2-5', '2-6', '2-7', '2-8'],
  third: ['3-1', '3-3', '3-5', '3-7', '3-9', '3-11(スイートラウンジ)'],
}

const boothLocked = computed(() => props.locks.some((lock) => lock.column_key === 'booth' && lock.is_locked))
const sortedRows = computed(() => [...localRows.value].sort(compareBoardOrder))
const sortedColumns = computed(() => [...localColumns.value].sort(compareBoardOrder))

watch(() => props.rows, (rows) => {
  localRows.value = rows.map((incoming) => {
    const current = localRows.value.find((row) => row.id === incoming.id)
    const liveValue = live?.getValue('md-rows', incoming.id, 'custom_booth')
    if (liveValue !== undefined) return { ...incoming, custom_booth: String(liveValue) }
    return current && autosave.has(`row:${incoming.id}:custom_booth`) ? { ...incoming, custom_booth: current.custom_booth } : { ...incoming }
  })
}, { immediate: true, deep: true })
watch(() => props.columns, (columns) => {
  localColumns.value = columns.map((incoming) => {
    const current = localColumns.value.find((column) => column.id === incoming.id)
    const liveValue = live?.getValue('md-columns', incoming.id, 'title')
    if (liveValue !== undefined) return { ...incoming, title: String(liveValue) }
    return current && autosave.has(`column:${incoming.id}:title`) ? { ...incoming, title: current.title } : { ...incoming }
  })
}, { immediate: true, deep: true })
watch([() => props.rows, () => props.columns, () => props.cells], ([rows, columns, cells]) => {
  const rowIds = new Set(rows.map(row => row.id))
  const columnIds = new Set(columns.map(column => column.id))
  const next: Record<string, string> = {}
  for (const cell of cells) {
    if (!rowIds.has(cell.row_id) || !columnIds.has(cell.column_id)) continue
    const cellKey = key(cell.row_id, cell.column_id)
    const liveValue = live?.getValue('md-cells', cell.id, 'value', { row_id: cell.row_id, column_id: cell.column_id })
    next[cellKey] = liveValue !== undefined ? String(liveValue)
      : composing.has(cellKey) || autosave.has(cellKey) ? values.value[cellKey] ?? cell.value : cell.value
  }
  for (const cellKey of Object.keys(values.value)) {
    if (cellKey in next) continue
    const [, rowId, columnId] = cellKey.split(':').map(Number)
    if (!rowId || !columnId || !rowIds.has(rowId) || !columnIds.has(columnId)) continue
    const liveValue = live?.getValue('md-cells', 0, 'value', { row_id: rowId, column_id: columnId })
    if (liveValue !== undefined) next[cellKey] = String(liveValue)
    else if (composing.has(cellKey) || autosave.has(cellKey)) next[cellKey] = values.value[cellKey] ?? ''
  }
  values.value = next
}, { immediate: true, deep: true })

function key(rowId: number, columnId: number) { return `cell:${rowId}:${columnId}` }
function displayBooth(row: MDTableRow) { return row.booth === 'その他' ? row.custom_booth || 'その他' : row.booth || 'ブース' }
function rowEditable(row: MDTableRow) { return props.canEditBooth(row.booth) }

function scheduleCell(rowId: number, columnId: number, event?: Event) {
  const cellKey = key(rowId, columnId)
  if (event) values.value[cellKey] = String(readInputValue(event))
  if (live) {
    const existing = props.cells.find((cell) => cell.row_id === rowId && cell.column_id === columnId)
    const update = composing.has(cellKey) ? live.preview : live.edit
    update('md-cells', existing?.id ?? 0, 'value', values.value[cellKey] ?? '', {
      row_id: rowId,
      column_id: columnId,
    })
    return
  }
  if (composing.has(cellKey)) return
  autosave.schedule(cellKey, async () => {
    const existing = props.cells.find((cell) => cell.row_id === rowId && cell.column_id === columnId)
    if (existing) await boardService.update('meal-drink', 'md-cells', existing.id, { value: values.value[cellKey] ?? '' })
    else await boardService.create('meal-drink', 'md-cells', { row_id: rowId, column_id: columnId, value: values.value[cellKey] ?? '' })
  }, {
    onError: (willRetry) => emit('error', willRetry
      ? '通信が不安定なため、食数の保存を再試行します。'
      : '食数を保存できませんでした。内容を確認してもう一度入力してください。'),
  })
}

function saveCell(rowId: number, columnId: number) {
  if (live) {
    const existing = props.cells.find(cell => cell.row_id === rowId && cell.column_id === columnId)
    live.flush('md-cells', existing?.id ?? 0, 'value', { row_id: rowId, column_id: columnId })
    return
  }
  const cellKey = key(rowId, columnId)
  if (!autosave.has(cellKey)) scheduleCell(rowId, columnId)
  autosave.flush(cellKey)
}

async function saveRow(row: MDTableRow, fields: Record<string, unknown>) {
  try { await boardService.update('meal-drink', 'md-rows', row.id, fields) }
  catch { emit('error', '売店名を保存できませんでした。') }
}

function scheduleCustomBooth(row: MDTableRow, event?: Event) {
  const timerKey = `row:${row.id}:custom_booth`
  if (event) row.custom_booth = String(readInputValue(event))
  if (live) {
    const update = composing.has(`row:${row.id}`) ? live.preview : live.edit
    update('md-rows', row.id, 'custom_booth', row.custom_booth)
    return
  }
  if (composing.has(`row:${row.id}`)) return
  autosave.schedule(timerKey, () => boardService.update('meal-drink', 'md-rows', row.id, { custom_booth: row.custom_booth }), {
    onError: (willRetry) => emit('error', willRetry
      ? '通信が不安定なため、その他売店名の保存を再試行します。'
      : 'その他売店名を保存できませんでした。内容を確認してもう一度入力してください。'),
  })
}
function saveCustomBooth(row: MDTableRow) {
  if (live) { live.flush('md-rows', row.id, 'custom_booth'); return }
  const timerKey = `row:${row.id}:custom_booth`
  if (!autosave.has(timerKey)) scheduleCustomBooth(row)
  autosave.flush(timerKey)
}

function selectBooth(row: MDTableRow, booth: string) {
  row.booth = booth
  if (booth !== 'その他') {
    row.custom_booth = ''
    popupRowId.value = null
  }
  void saveRow(row, { booth, custom_booth: row.custom_booth })
}

async function addRow() {
  try {
    const created = await boardService.create<MDTableRow>('meal-drink', 'md-rows', { floor_group: props.floorGroup, booth_type: props.floorGroup, booth: '', custom_booth: '', sort_order: nextBoardOrder(localRows.value) })
    if (!acceptCreated?.('mdtable_rows', created)) emit('refresh')
  } catch { emit('error', '行を追加できませんでした。') }
}

async function addColumn() {
  try {
    const created = await boardService.create<MDTableColumn>('meal-drink', 'md-columns', { floor_group: props.floorGroup, title: `商品名${localColumns.value.length + 1}`, sort_order: nextBoardOrder(localColumns.value) })
    if (!acceptCreated?.('mdtable_columns', created)) emit('refresh')
  } catch { emit('error', '列を追加できませんでした。') }
}

function scheduleColumn(column: MDTableColumn, event?: Event) {
  const timerKey = `column:${column.id}:title`
  if (event) column.title = String(readInputValue(event))
  if (live) {
    const update = composing.has(`column:${column.id}`) ? live.preview : live.edit
    update('md-columns', column.id, 'title', column.title)
    return
  }
  if (composing.has(`column:${column.id}`)) return
  autosave.schedule(timerKey, () => boardService.update('meal-drink', 'md-columns', column.id, { title: column.title }), {
    onError: (willRetry) => emit('error', willRetry
      ? '通信が不安定なため、列名の保存を再試行します。'
      : '列名を保存できませんでした。内容を確認してもう一度入力してください。'),
  })
}
function saveColumn(column: MDTableColumn) {
  if (live) { live.flush('md-columns', column.id, 'title'); return }
  const timerKey = `column:${column.id}:title`
  if (!autosave.has(timerKey)) scheduleColumn(column)
  autosave.flush(timerKey)
}

async function remove(resource: 'md-rows' | 'md-columns', id: number, label: string) {
  if (!confirm(`この${label}を削除しますか？`)) return
  if (resource === 'md-rows') {
    autosave.cancelMatching((timerKey) => timerKey.startsWith(`row:${id}:`) || timerKey.startsWith(`cell:${id}:`))
  } else {
    autosave.cancelMatching((timerKey) => timerKey.startsWith(`column:${id}:`) || timerKey.endsWith(`:${id}`))
  }
  live?.cancel(resource, id)
  const beforeRows = localRows.value
  const beforeColumns = localColumns.value
  if (resource === 'md-rows') localRows.value = localRows.value.filter((row) => row.id !== id)
  else localColumns.value = localColumns.value.filter((column) => column.id !== id)
  try { await boardService.remove('meal-drink', resource, id); emit('refresh') }
  catch {
    localRows.value = beforeRows
    localColumns.value = beforeColumns
    emit('error', `${label}を削除できませんでした。`)
  }
}

async function toggleLock() {
  try { await boardService.lock('meal-drink', { floor_group: props.floorGroup, column_key: 'booth', is_locked: !boothLocked.value }); emit('refresh') }
  catch { emit('error', '売店列のロックを変更できませんでした。') }
}

async function clearData() {
  if (!confirm('書き込まれている食数を一斉クリアしますか？')) return
  try { await boardService.clear('meal-drink', { floor_group: props.floorGroup }); emit('refresh') }
  catch { emit('error', '食数をクリアできませんでした。') }
}

onBeforeUnmount(() => {
  unsubscribeLive?.()
  autosave.flushAll()
  autosave.stop()
})

const unsubscribeLive = live?.subscribe((change, restoreCommitted) => {
  if (change.resource === 'md-rows' && change.field === 'custom_booth') {
    const row = localRows.value.find((item) => item.id === change.recordId)
    const value = restoreCommitted ? props.rows.find((item) => item.id === change.recordId)?.custom_booth : change.value
    if (row) row.custom_booth = String(value ?? '')
  } else if (change.resource === 'md-columns' && change.field === 'title') {
    const column = localColumns.value.find((item) => item.id === change.recordId)
    const value = restoreCommitted ? props.columns.find((item) => item.id === change.recordId)?.title : change.value
    if (column) column.title = String(value ?? '')
  } else if (change.resource === 'md-cells' && change.field === 'value') {
    const cell = props.cells.find((item) => item.id === change.recordId)
    const rowId = change.relations?.row_id ?? cell?.row_id
    const columnId = change.relations?.column_id ?? cell?.column_id
    if (rowId && columnId && localRows.value.some(row => row.id === rowId) && localColumns.value.some(column => column.id === columnId)) {
      const value = restoreCommitted
        ? props.cells.find((item) => item.row_id === rowId && item.column_id === columnId)?.value
        : change.value
      values.value[key(rowId, columnId)] = String(value ?? '')
    }
  }
})
</script>

<template>
  <div class="md-table">
    <div class="header"><h3>{{ title }}</h3><button v-if="canDelete" class="clear" @click="clearData">クリア</button></div>
    <div v-if="canEditStructure" class="toolbar"><button @click="addRow">＋行追加</button><button @click="addColumn">＋列追加</button></div>
    <div class="table-wrap"><table>
      <thead><tr>
        <th class="booth-head">売店 <button class="lock" :disabled="!canManageLocks" @click="toggleLock">{{ boothLocked ? '🔒' : '🔓' }}</button></th>
        <th v-for="column in sortedColumns" :key="column.id">
          <input v-model="column.title" :data-live-field="liveFieldKey('md-columns',column.id,'title')" :disabled="!canEditStructure" @input="scheduleColumn(column,$event)" @blur="saveColumn(column)" @compositionstart="composing.add(`column:${column.id}`);live?.beginComposition('md-columns',column.id,'title')" @compositionend="composing.delete(`column:${column.id}`);scheduleColumn(column,$event)" />
        </th><th v-if="canDelete"></th>
      </tr></thead>
      <tbody><tr v-for="row in sortedRows" :key="row.id">
        <td class="booth-cell">
          <button class="booth" :disabled="boothLocked || !canSelectBooth" @click="popupRowId = popupRowId === row.id ? null : row.id">{{ displayBooth(row) }} ▾</button>
          <div v-if="popupRowId === row.id" class="booth-popup">
            <button v-for="booth in boothGroups[floorGroup]" :key="booth" :disabled="!canEditBooth(booth)" @click="selectBooth(row, booth)">{{ booth }}</button>
            <div v-if="row.booth === 'その他'" class="custom"><input v-model="row.custom_booth" :data-live-field="liveFieldKey('md-rows',row.id,'custom_booth')" placeholder="売店名" @input="scheduleCustomBooth(row,$event)" @blur="saveCustomBooth(row)" @compositionstart="composing.add(`row:${row.id}`);live?.beginComposition('md-rows',row.id,'custom_booth')" @compositionend="composing.delete(`row:${row.id}`);scheduleCustomBooth(row,$event)" /><button @click="popupRowId = null">決定</button></div>
          </div>
        </td>
        <td v-for="column in sortedColumns" :key="column.id">
          <input v-model="values[key(row.id,column.id)]" :data-live-field="liveFieldKey('md-cells',props.cells.find(cell => cell.row_id === row.id && cell.column_id === column.id)?.id ?? 0,'value',{row_id:row.id,column_id:column.id})" inputmode="numeric" :disabled="!rowEditable(row)" @input="scheduleCell(row.id,column.id,$event)" @blur="saveCell(row.id,column.id)" @compositionstart="composing.add(key(row.id,column.id));live?.beginComposition('md-cells',0,'value',{row_id:row.id,column_id:column.id})" @compositionend="composing.delete(key(row.id,column.id));scheduleCell(row.id,column.id,$event)" />
        </td>
        <td v-if="canDelete"><button class="small-delete" @click="remove('md-rows', row.id, '行')">削除</button></td>
      </tr></tbody>
    </table></div>
  </div>
</template>

<style scoped>
.md-table{position:relative}.header,.toolbar{display:flex;align-items:center;justify-content:space-between;gap:10px}.header h3{font-size:21px}.toolbar{justify-content:flex-start;margin-bottom:12px}.toolbar button{border:0;border-radius:8px;background:#2563eb;color:#fff;padding:9px 14px;font-weight:700}.clear,.small-delete{border:0;border-radius:7px;background:#fee2e2;color:#b91c1c;padding:8px}.table-wrap{overflow:auto}table{width:100%;min-width:700px;border-collapse:collapse}th,td{position:relative;border:1px solid #dbe4ee;padding:8px;text-align:center}th{background:#f8fafc}th input,td>input{box-sizing:border-box;width:100%;border:1px solid #cbd5e1;border-radius:6px;padding:8px}.booth-head,.booth-cell{min-width:190px}.booth{width:100%;border:0;border-radius:7px;background:#e0f2fe;padding:9px;font-weight:700}.lock{border:0;background:transparent}.booth-popup{position:absolute;top:48px;left:8px;z-index:50;display:grid;width:220px;padding:8px;border:1px solid #cbd5e1;border-radius:10px;background:#fff;box-shadow:0 12px 28px #0f172a26}.booth-popup>button{border:0;background:white;padding:9px;text-align:left}.custom{display:flex;gap:5px}.custom input{min-width:0}.small-delete{margin-top:5px}button:disabled,input:disabled{opacity:.55;cursor:not-allowed}
</style>
