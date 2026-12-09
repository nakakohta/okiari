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
  epoch?: number
  baseRevision?: number
  ttl?: number
  clientId: string
  clientSeq: number
  relations?: LiveFieldRelations
}

interface PendingEdit {
  change: LiveFieldChange
  timer: ReturnType<typeof setTimeout>
  failures: number
}

type FieldHandler = (change: LiveFieldChange, restoreCommitted: boolean) => void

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

function editorId() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = ((bytes[6] ?? 0) & 15) | 64
  bytes[8] = ((bytes[8] ?? 0) & 63) | 128
  const hex = Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

export function provideLiveBoard(board: BoardKey, refresh: () => Promise<void> | void, boardRevision: () => number | undefined) {
  const clientId = editorId()
  const lastChange = shallowRef<LiveFieldChange | null>(null)
  const handlers = new Set<FieldHandler>()
  const revisions = new Map<string, number>()
  const committed = new Map<string, { revision: number; value: unknown }>()
  const values = new Map<string, unknown>()
  const pending = new Map<string, PendingEdit>()
  const remotePreviews = new Map<string, { change: LiveFieldChange; timer: ReturnType<typeof setTimeout> }>()
  const reservations = new WeakMap<LiveFieldChange, Promise<number>>()
  const queued = new Map<string, LiveFieldChange>()
  const previewing = new Set<string>()
  const composing = new Map<string, { revision: number | undefined; guarded: boolean }>()
  const saving = new Set<string>()
  let clientSeq = 0
  let ready = false
  let disposed = false
  let epoch: number | undefined
  let refreshTimer: ReturnType<typeof setTimeout> | undefined
  let previewTimer: ReturnType<typeof setTimeout> | undefined
  let previewDelay = 0

  function apply(change: LiveFieldChange, key: string) {
    const before = values.get(key)
    values.set(key, change.value)
    lastChange.value = change
    for (const handler of handlers) handler(change, false)
    void preserveActiveSelection(key, before, change.value)
  }

  function refreshSoon() {
    if (disposed || refreshTimer !== undefined) return
    refreshTimer = setTimeout(() => {
      refreshTimer = undefined
      void refresh()
    }, 50)
  }

  function removeRemotePreview(key: string) {
    const remote = remotePreviews.get(key)
    if (!remote) return
    clearTimeout(remote.timer)
    remotePreviews.delete(key)
    return remote.change
  }

  function restoreCommitted(change: LiveFieldChange) {
    for (const handler of handlers) handler(change, true)
  }

  function expireRemotePreview(key: string) {
    const change = removeRemotePreview(key)
    if (!change || pending.has(key) || composing.has(key)) return
    values.delete(key)
    // A snapshot can reuse an unchanged record. Notify the table even when
    // its committed props keep the same identity after the next refresh.
    restoreCommitted(change)
    refreshSoon()
  }

  function processChange(change: LiveFieldChange) {
    if (!change || change.type !== 'field_changed' || change.clientId === clientId) return
    const key = fieldKey(change.resource, change.recordId, change.field, change.relations)
    if (change.revision <= (revisions.get(key) ?? 0)) return
    revisions.set(key, change.revision)
    if (pending.has(key) || composing.has(key) ||
        (document.activeElement as HTMLElement | null)?.dataset?.liveField === key) return
    removeRemotePreview(key)
    apply(change, key)
    remotePreviews.set(key, { change, timer: setTimeout(() => expireRemotePreview(key), change.ttl ?? 2500) })
  }

  function reserve(change: LiveFieldChange) {
    const existing = reservations.get(change)
    if (existing) return existing
    if (!change.epoch) return Promise.reject(new Error('Realtime socket is unavailable'))
    const { type: _type, revision: _revision, ...preview } = change
    if (numericFields.has(preview.field) && preview.value !== '') preview.value = normalizePostgresInteger(preview.value)
    const request = boardService.preview(board, preview).then(reply => reply.revision).catch(error => {
      reservations.delete(change)
      throw error
    })
    reservations.set(change, request)
    return request
  }

  function sendPreviews() {
    if (!ready || disposed || previewTimer !== undefined) return
    for (const [key, change] of queued) {
      if (previewing.size >= 2) break
      if (previewing.has(key)) continue
      queued.delete(key)
      previewing.add(key)
      let delay = 75
      void reserve(change).catch((error: unknown) => {
        const status = isAxiosError(error) ? error.response?.status : undefined
        if (status === undefined || status === 429 || status >= 500) delay = 1_000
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
    if (saving.has(key) || pending.get(key) !== edit || composing.has(key)) return
    if (!edit.change.epoch && !ready && !disposed) return
    saving.add(key)
    const { change } = edit
    const value = numericFields.has(change.field) ? normalizePostgresInteger(change.value) : change.value
    try {
      await reserve(change)
      if (pending.get(key) !== edit) return
      const result = await boardService.commit(board, change.clientId, change.clientSeq)
      if (pending.get(key) !== edit) return
      pending.delete(key)
      if (queued.get(key) === change) queued.delete(key)
      const canonical = committed.get(key)
      if (!result.applied || (canonical && canonical.revision >= result.boardRevision)) {
        if (canonical) apply({ ...change, value: canonical.value }, key)
        else restoreCommitted(change)
        values.delete(key)
        refreshSoon()
      } else if (value !== change.value) {
        apply({ ...change, value }, key)
      }
    } catch (error) {
      const status = isAxiosError(error) ? error.response?.status : undefined
      if (pending.get(key) === edit) {
        const retryable = status === undefined || status >= 500 || [408, 425, 429].includes(status)
        if (!disposed && retryable && edit.failures < 4 && change.epoch) {
          edit.timer = setTimeout(() => void persist(key, edit), 500 * 2 ** edit.failures++)
        } else {
          cancelMatching(candidate => candidate === key)
          if (!disposed) {
            restoreCommitted(change)
            window.dispatchEvent(new CustomEvent('okiari-save-failed'))
            refreshSoon()
          }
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
    for (const key of composing.keys()) if (predicate(key)) composing.delete(key)
    for (const key of remotePreviews.keys()) if (predicate(key)) removeRemotePreview(key)
    for (const collection of [revisions, committed, values, queued]) {
      for (const key of collection.keys()) if (predicate(key)) collection.delete(key)
    }
  }

  function startComposition(key: string) {
    if (composing.has(key)) return
    const draftRevision = pending.get(key)?.change.baseRevision
    composing.set(key, { revision: draftRevision ?? boardRevision(), guarded: !epoch || draftRevision !== undefined })
  }

  function changeField(resource: BoardResource, recordId: number, field: string, value: unknown, relations: LiveFieldRelations | undefined, preview: boolean) {
      const key = fieldKey(resource, recordId, field, relations)
      removeRemotePreview(key)
      const previous = pending.get(key)
      if (!preview && previous && previous.change.value === value) return
      if (previous) clearTimeout(previous.timer)
      if (preview) startComposition(key)
      const composition = composing.get(key)
      const draftRevision = composition?.guarded ? composition.revision : !epoch ? boardRevision() : undefined
      const baseRevision = previous?.change.baseRevision ?? draftRevision
      const sequence = ++clientSeq
      const change: LiveFieldChange = {
        type: 'field_changed',
        resource,
        recordId,
        field,
        value,
        revision: 0,
        epoch,
        ...(baseRevision !== undefined ? { baseRevision } : {}),
        clientId,
        clientSeq: sequence,
        ...(relations ? { relations } : {}),
      }
      values.set(key, value)
      if (preview) {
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
      removeRemotePreview(key)
      startComposition(key)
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
      for (const [field, value] of Object.entries(record)) {
        const key = fieldKey(resource, record.id, field, relations)
        if (!revisions.has(key) && !values.has(key)) continue
        if (value !== change.oldRecord?.[field]) committed.set(key, { revision: change.revision, value })
        if (!composing.has(key) && (values.get(key) === value || !pending.has(key))) {
          values.delete(key)
          removeRemotePreview(key)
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
  useBoardChannels(board, 'field_changed', (payload) => processChange(payload as LiveFieldChange), (state, nextEpoch) => {
    ready = state === 'connected'
    epoch = nextEpoch
    if (!ready) {
      for (const composition of composing.values()) composition.guarded = true
      for (const key of remotePreviews.keys()) expireRemotePreview(key)
    } else {
      // Reconnect with the revision visible when the input was made. The
      // server checks it again at commit so an offline draft cannot overwrite
      // work saved during the disconnect or between preview and commit.
      for (const change of queued.values()) {
        if (!change.epoch && change.baseRevision !== undefined) change.epoch = nextEpoch
      }
      sendPreviews()
      for (const [key, edit] of pending) {
        if (edit.change.baseRevision === undefined && edit.change.epoch) continue
        clearTimeout(edit.timer)
        void persist(key, edit)
      }
    }
  })
  onUnmounted(() => {
    disposed = true
    ready = false
    clearTimeout(previewTimer)
    clearTimeout(refreshTimer)
    for (const key of remotePreviews.keys()) removeRemotePreview(key)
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
