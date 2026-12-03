import { onUnmounted, ref } from 'vue'
import type { BoardKey } from '@/lib/services'
import type { BoardChange } from '@/lib/boardRealtime'
import type { RealtimeConnectionState } from '@/composables/useRealtimeRefresh'
import { useBoardChannels } from './useBoardChannels'

export function useRealtimeBoard(
  board: BoardKey,
  refresh: () => Promise<void> | void,
  applyChange?: (change: BoardChange) => boolean | void,
  viewStores?: () => number[],
) {
  const realtimeState = ref<RealtimeConnectionState>('connecting')
  let timer: ReturnType<typeof setTimeout> | null = null
  let subscribedOnce = false

  function scheduleRefresh() {
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      void refresh()
    }, 250)
  }

  useBoardChannels(board, 'changed', (payload) => {
    const change = payload as BoardChange | undefined
    if (change && applyChange && applyChange(change) !== false) return
    scheduleRefresh()
  }, (state) => {
    realtimeState.value = state
    if (state === 'connected') {
      if (subscribedOnce) void refresh()
      subscribedOnce = true
    }
  }, viewStores)

  onUnmounted(() => {
    if (timer) clearTimeout(timer)
    realtimeState.value = 'closed'
  })

  return { realtimeState }
}
