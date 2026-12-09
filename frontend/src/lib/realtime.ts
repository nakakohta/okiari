export type RealtimeConnectionState = 'connecting' | 'connected' | 'error' | 'closed'

type Subscriber = {
  receive: (event: Record<string, unknown>) => void
  connection: (state: RealtimeConnectionState, epoch?: number) => void
}

const connections = new Map<string, ReturnType<typeof createConnection>>()

function createConnection(path: string) {
  const subscribers = new Set<Subscriber>()
  let socket: WebSocket | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let watchdog: ReturnType<typeof setTimeout> | undefined
  let attempts = 0
  let state: RealtimeConnectionState = 'connecting'
  let epoch: number | undefined

  function notify(nextState: RealtimeConnectionState, nextEpoch?: number) {
    state = nextState
    epoch = nextEpoch
    for (const subscriber of subscribers) subscriber.connection(state, epoch)
  }

  function connect() {
    if (!subscribers.size) return
    const url = new URL(path, window.location.origin)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    const transport = new WebSocket(url)
    socket = transport
    const resetWatchdog = () => {
      clearTimeout(watchdog)
      watchdog = setTimeout(() => transport.close(), 25_000)
    }
    resetWatchdog()
    transport.onmessage = ({ data }) => {
      if (transport !== socket) return
      resetWatchdog()
      const event: Record<string, unknown> = JSON.parse(data)
      if (event.type === 'ready' && typeof event.epoch === 'number') {
        attempts = 0
        notify('connected', event.epoch)
      } else if (state === 'connected') {
        for (const subscriber of subscribers) subscriber.receive(event)
      }
    }
    transport.onerror = () => transport.close()
    transport.onclose = ({ code }) => {
      if (transport !== socket) return
      socket = undefined
      clearTimeout(watchdog)
      notify('error')
      if (code === 4401) {
        // Let the HTTP session check handle automatic redirection on expiry.
        for (const subscriber of subscribers) subscriber.receive({ type: 'changed' })
        return
      }
      timer = setTimeout(connect, Math.min(8_000, 300 * 2 ** Math.min(attempts++, 5)) + Math.random() * 200)
    }
  }

  function subscribe(subscriber: Subscriber) {
    subscribers.add(subscriber)
    subscriber.connection(state, epoch)
    if (subscribers.size === 1) connect()
    return () => {
      subscribers.delete(subscriber)
      if (subscribers.size) return
      const transport = socket
      socket = undefined
      transport?.close()
      clearTimeout(timer)
      clearTimeout(watchdog)
      connections.delete(path)
    }
  }
  return { subscribe }
}

export function subscribeRealtime(path: string, subscriber: Subscriber) {
  let connection = connections.get(path)
  if (!connection) {
    connection = createConnection(path)
    connections.set(path, connection)
  }
  return connection.subscribe(subscriber)
}
