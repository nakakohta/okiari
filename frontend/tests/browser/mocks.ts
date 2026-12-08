const channels = new Set<{ receive: (event: Record<string, unknown>) => void }>()
const reservations = new Map<string, Record<string, unknown>>()
let revision = 0
export const listeners = new Set<() => void>()
export const writes: Array<Record<string, unknown>> = []
export const records = [
  { id: 3, board_id: 1, store_id: 1, scope: 'drink', item_name: '行3', max_quantity: 0, requested_quantity: 0, note: '', status: 'pending', sort_order: 1 },
  { id: 1, board_id: 1, store_id: 1, scope: 'drink', item_name: '行1', max_quantity: 0, requested_quantity: 0, note: '', status: 'pending', sort_order: 0 },
  { id: 2, board_id: 1, store_id: 1, scope: 'drink', item_name: '行2', max_quantity: 0, requested_quantity: 0, note: '', status: 'pending', sort_order: 1 },
]
let nextId = 3
export function subscribeRealtime(_path: string, subscriber: {
  receive: (event: Record<string, unknown>) => void
  connection: (state: string, epoch?: number) => void
}) {
  channels.add(subscriber)
  queueMicrotask(() => subscriber.connection('connected', 1))
  return () => channels.delete(subscriber)
}
export const boardService = {
  async preview(_board: string, payload: Record<string, unknown>) {
    const order = ++revision
    reservations.set(`${payload.clientId}:${payload.clientSeq}`, payload)
    channels.forEach(peer => peer.receive({ ...payload, type: 'field_changed', revision: order }))
    return { revision: order }
  },
  async commit(board: string, clientId: string, sequence: number) {
    const edit = reservations.get(`${clientId}:${sequence}`)
    if (!edit) throw new Error('Test edit was not previewed')
    const row = await this.update(board, String(edit.resource), Number(edit.recordId), { [String(edit.field)]: edit.value })
    return { applied: true, boardRevision: revision, recordId: row?.id }
  },
  async update(_board: string, _resource: string, id: number, values: Record<string, unknown>) {
    const record = records.find(row => row.id === id)
    if (record) Object.assign(record, values)
    writes.push(values)
    listeners.forEach(refresh => refresh())
    return record
  },
  async create(_board: string, _resource: string, values: Record<string, unknown>) {
    const row = { ...records[0], ...values, id: ++nextId }
    records.push(row)
    listeners.forEach(refresh => refresh())
    return row
  },
}
