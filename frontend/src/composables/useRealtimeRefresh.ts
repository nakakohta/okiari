import { onMounted, onUnmounted, ref } from 'vue'
import { subscribeRealtime, type RealtimeConnectionState } from '@/lib/realtime'

export type { RealtimeConnectionState } from '@/lib/realtime'

export function useRealtimeRefresh(table: string, refresh: () => Promise<void> | void) {
  const state = ref<RealtimeConnectionState>('connecting')
  let stop: (() => void) | undefined
  let refreshTimer: ReturnType<typeof setTimeout> | undefined

  function scheduleRefresh() {
    if (refreshTimer !== undefined) return
    refreshTimer = setTimeout(() => {
      refreshTimer = undefined
      void refresh()
    }, 80)
  }

  onMounted(() => {
    stop = subscribeRealtime(`/api/ws/reports/${table}`, {
      receive: payload => { if (payload.type === 'changed') scheduleRefresh() },
      connection: value => {
        state.value = value
        if (value === 'connected') scheduleRefresh()
      },
    })
  })
  onUnmounted(() => {
    clearTimeout(refreshTimer)
    stop?.()
    state.value = 'closed'
  })
  return { realtimeState: state }
}
