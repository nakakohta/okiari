import { onMounted, onUnmounted } from 'vue'
import { subscribeRealtime, type RealtimeConnectionState } from '@/lib/realtime'
import type { BoardKey } from '@/lib/services'

export function useBoardChannels(
  board: BoardKey,
  event: 'changed' | 'field_changed',
  receive: (payload: unknown) => void,
  connection: (state: RealtimeConnectionState, epoch?: number) => void,
) {
  let stop: (() => void) | undefined
  onMounted(() => {
    stop = subscribeRealtime(`/api/ws/boards/${board}`, {
      receive: payload => { if (payload.type === event) receive(payload) },
      connection,
    })
  })
  onUnmounted(() => stop?.())
}
