import { onMounted, onUnmounted, ref, type Ref } from 'vue'
import { boardService, type BoardKey } from '@/lib/services'
import { mergeBoardChange, reconcileBoardSnapshot, type BoardChange } from '@/lib/boardRealtime'
import type { SharedBoard } from '@/lib/types'
import type { RealtimeConnectionState } from './useRealtimeRefresh'
import { useBoardChannels } from './useBoardChannels'

export function useRealtimeBoard<T extends { board: SharedBoard }>(
  board: BoardKey,
  data: Ref<T | null>,
  reconcile: (change: BoardChange) => void,
  viewStores?: () => number[],
) {
  const realtimeState = ref<RealtimeConnectionState>('connecting')
  let snapshotRevision: number | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let urgent = false
  let syncing = false
  let refreshRequested = false
  let disposed = false

  function acceptSnapshot(fresh: T) {
    if (disposed) return
    const current = data.value
    // A response started before a Realtime event may arrive after that event.
    if (current && fresh.board.revision < current.board.revision) return
    if (current) reconcileBoardSnapshot(current, fresh, reconcile)
    data.value = fresh
    snapshotRevision = fresh.board.revision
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
    try {
      // Request from the last full snapshot so a newer event for another row
      // cannot hide a notification that was missed in between.
      const fresh = await boardService.sync<T>(board, snapshotRevision)
      if (fresh) acceptSnapshot(fresh)
    } catch {
      // Keep displaying the last successful snapshot during an outage.
    } finally {
      syncing = false
      if (!disposed) scheduleSync(refreshRequested ? 250 : realtimeState.value === 'connected' ? 15_000 : 5_000)
      refreshRequested = false
    }
  }

  function requestSync() {
    if (syncing) refreshRequested = true
    else if (!urgent) scheduleSync(250)
  }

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

  return { realtimeState, acceptSnapshot }
}
