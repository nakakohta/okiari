import { inject, onMounted, onUnmounted, provide, ref, type InjectionKey, type Ref } from 'vue'
import { boardService, type BoardKey } from '@/lib/services'
import { insertCreatedBoardRecord, mergeBoardChange, reconcileBoardSnapshot, type BoardChange } from '@/lib/boardRealtime'
import type { SharedBoard } from '@/lib/types'
import type { RealtimeConnectionState } from './useRealtimeRefresh'
import { useBoardChannels } from './useBoardChannels'

const createdRecordKey: InjectionKey<(table: string, record: { id: number }) => boolean> = Symbol('created-board-record')

export function useCreatedBoardRecord() {
  return inject(createdRecordKey, null)
}

export function useRealtimeBoard<T extends { board: SharedBoard; store_scope?: string }>(
  board: BoardKey,
  data: Ref<T | null>,
  reconcile: (change: BoardChange) => void,
  viewStores?: () => number[],
) {
  const realtimeState = ref<RealtimeConnectionState>('connecting')
  let snapshotRevision: number | undefined
  let snapshotScope: string | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let urgent = false
  let syncing = false
  let refreshRequested = false
  let creationVersion = 0
  let disposed = false

  function acceptSnapshot(fresh: T, version = creationVersion) {
    if (disposed || version !== creationVersion) return
    const current = data.value
    // A response started before a Realtime event may arrive after that event.
    if (current && fresh.board.revision < current.board.revision) return
    if (current) reconcileBoardSnapshot(current, fresh, reconcile)
    data.value = fresh
    snapshotRevision = fresh.board.revision
    snapshotScope = fresh.store_scope
  }

  function scheduleSync(delay: number) {
    clearTimeout(timer)
    urgent = delay === 250
    timer = setTimeout(() => {
      urgent = false
      void sync()
    }, delay)
  }

  async function sync() {
    if (disposed || document.visibilityState === 'hidden') return
    if (syncing) { refreshRequested = true; return }
    syncing = true
    const version = creationVersion
    try {
      // Request from the last full snapshot so a newer event for another row
      // cannot hide a notification that was missed in between.
      const fresh = await boardService.sync<T>(board, snapshotRevision, snapshotScope)
      if (fresh) acceptSnapshot(fresh, version)
    } catch {
      // Keep displaying the last successful snapshot during an outage.
    } finally {
      syncing = false
      if (!disposed) scheduleSync(refreshRequested ? 250 : realtimeState.value === 'connected' ? 8_000 : 4_000)
      refreshRequested = false
    }
  }

  function requestSync() {
    if (syncing) refreshRequested = true
    else if (!urgent) scheduleSync(250)
  }

  function acceptCreated(table: string, record: { id: number }) {
    if (disposed || !data.value) return false
    const inserted = insertCreatedBoardRecord(data.value, table, record)
    if (inserted === undefined) return false
    if (inserted) {
      creationVersion++
      requestSync()
    }
    return true
  }

  provide(createdRecordKey, acceptCreated)

  useBoardChannels(board, 'changed', (payload) => {
    const change = payload as BoardChange | undefined
    if (change && data.value && mergeBoardChange(data.value, change, reconcile)) return
    requestSync()
  }, (state) => {
    realtimeState.value = state
    requestSync()
  }, viewStores)

  onMounted(() => {
    scheduleSync(5_000)
    document.addEventListener('visibilitychange', requestSync)
  })
  onUnmounted(() => {
    disposed = true
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', requestSync)
    realtimeState.value = 'closed'
  })

  return { realtimeState, acceptSnapshot, acceptCreated, snapshotVersion: () => creationVersion }
}
