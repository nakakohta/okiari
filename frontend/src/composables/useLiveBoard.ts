import { inject, nextTick, onUnmounted, provide, shallowRef } from 'vue'
import type { ShallowRef } from 'vue'
import { isAxiosError } from 'axios'
import { boardService, type BoardKey, type BoardResource } from '@/lib/services'
import type { BoardChange } from '@/lib/boardRealtime'
import { useBoardChannels } from './useBoardChannels'
import { normalizePostgresInteger } from '@/lib/autosave'

export interface LiveFieldRelations {
  row_id?: number
  column_id?: number
}

export interface LiveFieldChange {
  type: 'field_changed'
  resource: BoardResource
  recordId: number
  field: string
  value: unknown
  revision: number
  clientId: string
  clientSeq: number
  relations?: LiveFieldRelations
}

interface PendingEdit {
  change: LiveFieldChange
  timer: ReturnType<typeof setTimeout>
  failures: number
}

type FieldHandler = (change: LiveFieldChange) => void

export interface LiveBoardContext {
  cancel(resource: BoardResource, recordId: number): void
  beginComposition(resource: BoardResource, recordId: number, field: string, relations?: LiveFieldRelations): void
  preview(resource: BoardResource, recordId: number, field: string, value: unknown, relations?: LiveFieldRelations): void
  flush(resource: BoardResource, recordId: number, field: string, relations?: LiveFieldRelations): void
  reconcile(change: BoardChange): void
  edit(resource: BoardResource, recordId: number, field: string, value: unknown, relations?: LiveFieldRelations): void
  getValue(resource: BoardResource, recordId: number, field: string, relations?: LiveFieldRelations): unknown
  hasPending(resource: BoardResource, recordId: number, field: string, relations?: LiveFieldRelations): boolean
  lastChange: ShallowRef<LiveFieldChange | null>
  subscribe(handler: FieldHandler): () => void
}

const liveBoardKey = Symbol('live-board')
const numericFields = new Set(['max_quantity', 'requested_quantity', 'expected_quantity', 'actual_quantity', 'quantity'])

function fieldKey(resource: BoardResource, recordId: number, field: string, relations?: LiveFieldRelations) {
  if (resource === 'md-cells' && relations?.row_id && relations.column_id) {
    return `${resource}:${relations.row_id}:${relations.column_id}:${field}`
  }
  return `${resource}:${recordId}:${field}`
}

function transformedPosition(position: number, before: string, after: string) {
  let prefix = 0
  while (prefix < before.length && prefix < after.length && before[prefix] === after[prefix]) prefix += 1
  let suffix = 0
  while (
    suffix < before.length - prefix
    && suffix < after.length - prefix
    && before[before.length - suffix - 1] === after[after.length - suffix - 1]
  ) suffix += 1
  if (position <= prefix) return position
  if (position >= before.length - suffix) return Math.max(0, position + after.length - before.length)
  return Math.min(after.length - suffix, prefix + Math.max(0, after.length - prefix - suffix))
}

async function preserveActiveSelection(key: string, before: unknown, after: unknown) {
  if (typeof before !== 'string' || typeof after !== 'string') return
  const active = document.activeElement
  if (!(active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement)) return
  if ((active as HTMLInputElement & { composing?: boolean }).composing) return
  if (active.dataset.liveField !== key) return
  const start = active.selectionStart
  const end = active.selectionEnd
  if (start === null || end === null) return
  await nextTick()
  if (document.activeElement !== active) return
  active.setSelectionRange(
    transformedPosition(start, before, after),
    transformedPosition(end, before, after),
  )
}

export function provideLiveBoard(board: BoardKey, refresh: () => Promise<void> | void, viewStores?: () => number[]) {
  const clientId = crypto.randomUUID()
  const lastChange = shallowRef<LiveFieldChange | null>(null)
  const handlers = new Set<FieldHandler>()
  const revisions = new Map<string, number>()
  const committed = new Map<string, { time: number; value: unknown }>()
  const values = new Map<string, unknown>()
  const pending = new Map<string, PendingEdit>()
  const deferred = new Map<string, LiveFieldChange>()
  const queued = new Map<string, LiveFieldChange>()
  const previewing = new Set<string>()
  const composing = new Set<string>()
  const saving = new Set<string>()
  const cellIds = new Map<string, number>()
  let clientSeq = 0
  let ready = false
  let disposed = false
  let revision = 0
  let previewTimer: ReturnType<typeof setTimeout> | undefined
  let previewDelay = 0

  function apply(change: LiveFieldChange, key: string) {
    const before = values.get(key)
    values.set(key, change.value)
    lastChange.value = change
    for (const handler of handlers) handler(change)
    void preserveActiveSelection(key, before, change.value)
  }

  function processChange(change: LiveFieldChange) {
    if (!change || change.type !== 'field_changed' || change.clientId === clientId) return
    const key = fieldKey(change.resource, change.recordId, change.field, change.relations)
    if (change.revision <= Math.max(revisions.get(key) ?? 0, committed.get(key)?.time ?? 0)) return
    revisions.set(key, change.revision)
    revision = Math.max(revision, change.revision)
    const outstanding = pending.get(key)
    if (outstanding || composing.has(key)) {
      if (!outstanding || change.revision > outstanding.change.revision) deferred.set(key, change)
      return
    }
    apply(change, key)
  }

  function sendPreviews() {
    if (!ready || disposed || previewTimer !== undefined) return
    for (const [key, change] of queued) {
      if (previewing.size >= 2) break
      if (previewing.has(key)) continue
      queued.delete(key)
      previewing.add(key)
      const { type: _type, ...preview } = change
      if (numericFields.has(preview.field) && preview.value !== '') preview.value = normalizePostgresInteger(preview.value)
      let delay = 100
      void boardService.preview(board, preview).catch((error: unknown) => {
        const status = isAxiosError(error) ? error.response?.status : undefined
        if (status === undefined || status === 429 || status >= 500) delay = 2_000
      }).finally(() => {
        previewing.delete(key)
        if (disposed) return
        if (previewTimer !== undefined && delay <= previewDelay) return
        clearTimeout(previewTimer)
        previewDelay = delay
        previewTimer = setTimeout(() => {
          previewTimer = undefined
          sendPreviews()
        }, delay)
      })
    }
  }

  async function persist(key: string, edit: PendingEdit) {
    // A slow earlier request must not arrive after a newer request for this
    // field. Other fields remain independent.
    if (saving.has(key) || pending.get(key) !== edit || composing.has(key)) return
    saving.add(key)
    const { change } = edit
    const value = numericFields.has(change.field) ? normalizePostgresInteger(change.value) : change.value
    try {
      if (change.resource === 'md-cells' && change.relations) {
        const recordId = cellIds.get(key) ?? change.recordId
        if (recordId > 0) {
          await boardService.update(board, change.resource, recordId, { [change.field]: value })
        } else {
          const created = await boardService.create<{ id: number }>(board, change.resource, {
            ...change.relations,
            [change.field]: value,
          })
          change.recordId = created.id
          cellIds.set(key, created.id)
        }
      } else {
        await boardService.update(board, change.resource, change.recordId, { [change.field]: value })
      }
      if (pending.get(key) === edit) pending.delete(key)
      if (queued.get(key) === change) queued.delete(key)
      if (!pending.has(key) && !composing.has(key)) {
        const held = deferred.get(key)
        const canonical = committed.get(key)
        if (held && held.revision > Math.max(change.revision, canonical?.time ?? 0)) {
          apply(held, key)
        } else if (canonical && canonical.time >= change.revision && values.has(key)) {
          // A newer database event can arrive while this request is pending.
          if (values.get(key) !== canonical.value) apply({ ...change, value: canonical.value }, key)
          values.delete(key)
        } else if (value !== change.value) {
          apply({ ...change, value }, key)
        }
        deferred.delete(key)
      }
    } catch (error) {
      const status = isAxiosError(error) ? error.response?.status : undefined
      if (edit.failures === 0) console.error(`Live field persistence failed for ${key}`, status)
      if (pending.get(key) === edit) {
        if (status && status < 500 && ![408, 425, 429].includes(status)) {
          cancelMatching((candidate) => candidate === key)
          if (!disposed) void refresh()
        } else if (!disposed) {
          const delay = 1_000 * 2 ** Math.min(edit.failures++, 5)
          edit.timer = setTimeout(() => void persist(key, edit), delay)
        }
      }
    } finally {
      saving.delete(key)
      const next = pending.get(key)
      if (next && next !== edit && !composing.has(key)) {
        clearTimeout(next.timer)
        void persist(key, next)
      }
    }
  }

  function cancelMatching(predicate: (key: string) => boolean) {
    for (const [key, edit] of pending) {
      if (!predicate(key)) continue
      clearTimeout(edit.timer)
      pending.delete(key)
    }
    for (const key of composing) if (predicate(key)) composing.delete(key)
    for (const collection of [revisions, committed, values, deferred, queued, cellIds]) {
      for (const key of collection.keys()) if (predicate(key)) collection.delete(key)
    }
  }

  function changeField(resource: BoardResource, recordId: number, field: string, value: unknown, relations: LiveFieldRelations | undefined, preview: boolean) {
      const key = fieldKey(resource, recordId, field, relations)
      const previous = pending.get(key)
      if (!preview && previous && previous.change.value === value) return
      if (previous) clearTimeout(previous.timer)
      const sequence = ++clientSeq
      const change: LiveFieldChange = {
        type: 'field_changed',
        resource,
        recordId,
        field,
        value,
        revision: revision = Math.max(Date.now() * 1_000, revision + 1),
        clientId,
        clientSeq: sequence,
        ...(relations ? { relations } : {}),
      }
      values.set(key, value)
      revisions.set(key, change.revision)
      if (preview) {
        composing.add(key)
        pending.delete(key)
      } else {
        composing.delete(key)
        const edit: PendingEdit = {
          change,
          timer: setTimeout(() => void persist(key, edit), 300),
          failures: 0,
        }
        pending.set(key, edit)
      }
      queued.set(key, change)
      sendPreviews()
  }

  const context: LiveBoardContext = {
    beginComposition(resource, recordId, field, relations) {
      const key = fieldKey(resource, recordId, field, relations)
      composing.add(key)
      const active = document.activeElement
      if ((active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement) && active.dataset.liveField === key) {
        values.set(key, active.value)
      }
    },
    edit(resource, recordId, field, value, relations) {
      changeField(resource, recordId, field, value, relations, false)
    },
    preview(resource, recordId, field, value, relations) {
      // Share what the IME displays without saving provisional conversion
      // candidates. compositionend commits through edit().
      changeField(resource, recordId, field, value, relations, true)
    },
    flush(resource, recordId, field, relations) {
      const key = fieldKey(resource, recordId, field, relations)
      const edit = pending.get(key)
      if (edit) { clearTimeout(edit.timer); void persist(key, edit) }
    },
    reconcile(change) {
      const resources: Record<string, BoardResource> = {
        dtable_rows: 'd-rows', mdtable_rows: 'md-rows', mdtable_columns: 'md-columns', mdtable_cells: 'md-cells',
        mftable_rows: 'mf-rows', mftable_containers: 'mf-containers', mtable_rows: 'm-rows',
      }
      const resource = resources[change.table]
      const record = change.record ?? change.oldRecord
      if (!resource || !record || typeof record.id !== 'number') return
      const relations = resource === 'md-cells' ? { row_id: Number(record.row_id), column_id: Number(record.column_id) } : undefined
      if (change.operation === 'DELETE' || record.deleted_at) {
        if (resource === 'md-cells' && relations) {
          const key = fieldKey(resource, record.id, 'value', relations)
          cancelMatching((candidate) => candidate === key)
        } else context.cancel(resource, record.id)
        return
      }
      const time = typeof record.updated_at === 'string' ? Date.parse(record.updated_at) * 1_000 : 0
      for (const [field, value] of Object.entries(record)) {
        const key = fieldKey(resource, record.id, field, relations)
        if (!revisions.has(key) && !values.has(key)) continue
        if (time && value !== change.oldRecord?.[field]) committed.set(key, { time, value })
        const replacesPreview = !pending.has(key) && (committed.get(key)?.time ?? 0) >= (revisions.get(key) ?? 0)
        if (!composing.has(key) && (values.get(key) === value || replacesPreview)) {
          values.delete(key)
        }
      }
    },
    cancel(resource, recordId) {
      cancelMatching((key) => key.startsWith(`${resource}:${recordId}:`)
        || (resource === 'md-rows' && key.startsWith(`md-cells:${recordId}:`))
        || (resource === 'md-columns' && key.startsWith('md-cells:') && key.split(':')[2] === String(recordId)))
    },
    getValue(resource, recordId, field, relations) {
      return values.get(fieldKey(resource, recordId, field, relations))
    },
    hasPending(resource, recordId, field, relations) {
      return pending.has(fieldKey(resource, recordId, field, relations))
    },
    lastChange,
    subscribe(handler) {
      handlers.add(handler)
      return () => handlers.delete(handler)
    },
  }

  provide(liveBoardKey, context)
  useBoardChannels(board, 'field_changed', (payload) => processChange(payload as LiveFieldChange), (state) => {
    ready = state === 'connected'
    sendPreviews()
  }, viewStores)
  onUnmounted(() => {
    disposed = true
    ready = false
    clearTimeout(previewTimer)
    queued.clear()
    for (const [key, edit] of pending) {
      clearTimeout(edit.timer)
      void persist(key, edit)
    }
    handlers.clear()
  })
  return context
}

export function useLiveBoard() {
  return inject<LiveBoardContext | null>(liveBoardKey, null)
}

export function liveFieldKey(resource: BoardResource, recordId: number, field: string, relations?: LiveFieldRelations) {
  return fieldKey(resource, recordId, field, relations)
}
