import { onMounted, onUnmounted, watch } from 'vue'
import type { RealtimeChannel } from '@supabase/supabase-js'
import { supabase } from '@/lib/supabase'
import type { BoardKey } from '@/lib/services'
import type { RealtimeConnectionState } from './useRealtimeRefresh'

export function useBoardChannels(
  board: BoardKey,
  event: 'changed' | 'field_changed',
  receive: (payload: unknown) => void,
  connection: (state: RealtimeConnectionState) => void,
  viewStores?: () => number[],
) {
  const channels = new Map<string, { channel: RealtimeChannel; state: RealtimeConnectionState }>()
  let stop: (() => void) | undefined
  let disposed = false
  let currentState: RealtimeConnectionState = 'connecting'

  function reportState() {
    const states = Array.from(channels.values(), (entry) => entry.state)
    const state = states.find((status) => status === 'error')
      ?? states.find((status) => status !== 'connected')
      ?? 'connected'
    if (state === currentState) return
    currentState = state
    connection(state)
  }

  onMounted(async () => {
    const { data } = await supabase.auth.getSession()
    if (data.session?.access_token) await supabase.realtime.setAuth(data.session.access_token)
    if (disposed) return
    const suffix = event === 'field_changed' ? ':preview' : ''
    stop = watch(
      () => viewStores?.().map((id) => `board:${board}:store:${id}${suffix}`) ?? [`board:${board}${suffix}`],
      (topics) => {
        for (const [topic, entry] of channels) {
          if (topics.includes(topic)) continue
          channels.delete(topic)
          void supabase.removeChannel(entry.channel)
        }
        for (const topic of topics) {
          if (channels.has(topic)) continue
          const channel = supabase.channel(topic, { config: { private: true } })
          channels.set(topic, { channel, state: 'connecting' })
          channel.on('broadcast', { event }, (message) => {
            if (channels.get(topic)?.channel === channel) receive(message.payload)
          }).subscribe((status, error) => {
            const entry = channels.get(topic)
            if (entry?.channel !== channel) return
            if (status === 'SUBSCRIBED') entry.state = 'connected'
            else if (status === 'CLOSED') entry.state = 'closed'
            else if (status === 'CHANNEL_ERROR' || status === 'TIMED_OUT') {
              entry.state = 'error'
              console.error(`Realtime subscription failed for ${board}`, error)
            }
            reportState()
          })
        }
        reportState()
      },
      { immediate: true },
    )
  })

  onUnmounted(() => {
    disposed = true
    stop?.()
    for (const { channel } of channels.values()) void supabase.removeChannel(channel)
    channels.clear()
  })
}
