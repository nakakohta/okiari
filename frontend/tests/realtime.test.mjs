import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'
import { test } from 'node:test'
import ts from 'typescript'

const root = path.resolve(import.meta.dirname, '..')
function load(file, mocks = {}, globals = {}) {
  const module = { exports: {} }
  const source = ts.transpileModule(fs.readFileSync(path.join(root, file), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText
  vm.runInNewContext(source, {
    module, exports: module.exports, console, setTimeout, clearTimeout,
    ...globals,
    require: name => {
      if (name in mocks) return mocks[name]
      if (name.startsWith('./')) return load(path.join(path.dirname(file), name + '.ts'), mocks, globals)
      if (name.startsWith('@/')) return load('src/' + name.slice(2) + '.ts', mocks, globals)
      throw new Error('Unexpected dependency: ' + name)
    },
  }, { filename: file })
  return module.exports
}
const order = load('src/lib/boardOrder.ts')
const { insertCreatedBoardRecord, mergeBoardChange, reconcileBoardSnapshot } = load('src/lib/boardRealtime.ts')
const { readInputValue } = load('src/lib/liveInput.ts')
const ids = records => Array.from(records, record => record.id)

test('business dates use the JST midnight boundary', () => {
  const { businessDate } = load('src/lib/businessDate.ts')
  assert.equal(businessDate(new Date('2026-12-07T14:59:59Z')), '2026-12-07')
  assert.equal(businessDate(new Date('2026-12-07T15:00:00Z')), '2026-12-08')
})

test('concurrent equal-rank inserts and full reloads have the same order', () => {
  const left = { board: { key: 'drink-refill', revision: 0 }, dtable_rows: [{ id: 1, sort_order: 0 }] }
  const right = structuredClone(left)
  const changes = [2, 3].map(id => ({ boardKey: 'drink-refill', revision: id, table: 'dtable_rows', operation: 'INSERT', record: { id, sort_order: 1 }, oldRecord: null }))
  changes.forEach(change => mergeBoardChange(left, change))
  changes.toReversed().forEach(change => mergeBoardChange(right, change))
  assert.deepEqual(ids(left.dtable_rows), [1, 2, 3])
  assert.deepEqual(ids(right.dtable_rows), [1, 2, 3])
  assert.deepEqual(ids([...right.dtable_rows].reverse().sort(order.compareBoardOrder)), [1, 2, 3])
})
test('late updates do not resurrect deleted rows but different-row events survive', () => {
  const state = { board: { key: 'drink-refill', revision: 0 }, dtable_rows: [{ id: 1, sort_order: 0 }] }
  const change = (id, revision, deleted_at = null) => ({ boardKey: 'drink-refill', revision, table: 'dtable_rows', operation: 'UPDATE', record: { id, sort_order: 0, deleted_at }, oldRecord: null })
  mergeBoardChange(state, change(1, 10, 'deleted'))
  mergeBoardChange(state, change(1, 9))
  mergeBoardChange(state, change(2, 8))
  assert.deepEqual(ids(state.dtable_rows), [2])
})
test('a successful create is shown once and a late response does not restore a deleted row', () => {
  const state = { board: { key: 'drink-refill', revision: 2 }, dtable_rows: [] }
  const record = { id: 4, sort_order: 1 }
  assert.equal(insertCreatedBoardRecord(state, 'dtable_rows', record), true)
  const event = { boardKey: 'drink-refill', table: 'dtable_rows', oldRecord: null, record }
  mergeBoardChange(state, { ...event, revision: 3, operation: 'INSERT' })
  insertCreatedBoardRecord(state, 'dtable_rows', record)
  assert.deepEqual(ids(state.dtable_rows), [4])
  mergeBoardChange(state, { ...event, revision: 4, operation: 'DELETE' })
  insertCreatedBoardRecord(state, 'dtable_rows', record)
  assert.deepEqual(ids(state.dtable_rows), [])
})
test('a snapshot repairs missed deletes and edits using the last snapshot revision', async () => {
  const initial = { board: { key: 'meal-drink', revision: 1 }, mdtable_rows: [{ id: 2 }], mdtable_cells: [{ id: 3, value: 'old' }] }
  const fresh = { board: { key: 'meal-drink', revision: 4 }, mdtable_rows: [], mdtable_cells: [{ id: 3, value: 'new' }, { id: 4 }] }
  const data = { value: structuredClone(initial) }
  const pendingTimers = new Map()
  let timerId = 0, connection, receive
  const requests = [], repairs = []
  const { useRealtimeBoard } = load('src/composables/useRealtimeBoard.ts', {
    vue: { ref: value => ({ value }), provide() {}, onMounted() {}, onUnmounted() {} },
    '@/lib/services': { boardService: { async sync(...args) { requests.push(args); return fresh } } },
    '@/lib/boardRealtime': { mergeBoardChange, reconcileBoardSnapshot },
    './useBoardChannels': { useBoardChannels(_board, _event, onReceive, onConnection) { receive = onReceive; connection = onConnection } },
  }, {
    document: { visibilityState: 'visible' },
    setTimeout: callback => { pendingTimers.set(++timerId, callback); return timerId },
    clearTimeout: id => pendingTimers.delete(id),
  })
  const { acceptSnapshot } = useRealtimeBoard('meal-drink', data, change => repairs.push(change))
  acceptSnapshot(initial)
  receive({ boardKey: 'meal-drink', revision: 4, table: 'mdtable_cells', operation: 'INSERT', record: { id: 4 }, oldRecord: null })
  acceptSnapshot({ ...initial, board: { ...initial.board, revision: 2 } })
  assert.equal(data.value.board.revision, 4)
  connection('error')
  for (const run of [...pendingTimers.values()]) run()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(requests, [['meal-drink', 1, undefined]])
  assert.equal(data.value, fresh)
  assert.deepEqual(repairs.map(change => change.operation), ['INSERT', 'DELETE', 'UPDATE'])
})
test('append uses maximum rank, not count after deletions', () => {
  assert.equal(order.nextBoardOrder([{ id: 1, sort_order: 0 }, { id: 3, sort_order: 8 }]), 9)
})
test('drag remains attached to IDs when another user adds or removes a row', () => {
  const rows = [{ id: 4, sort_order: 0 }, { id: 1, sort_order: 1 }, { id: 3, sort_order: 2 }]
  const moved = order.moveBoardRecord(rows, 1, 3)
  assert.deepEqual(ids(moved), [4, 3, 1])
  assert.deepEqual(ids([...moved].sort(order.compareBoardOrder)), [4, 3, 1])
  assert.equal(order.moveBoardRecord(rows, 2, 3), null)
})
test('input value comes from DOM, including uncommitted Japanese and empty numbers', () => {
  assert.equal(readInputValue({ target: { type: 'text', value: 'おちゃ' } }), 'おちゃ')
  assert.equal(readInputValue({ target: { type: 'number', value: '' } }), '')
  assert.equal(readInputValue({ target: { type: 'number', value: '12' } }), 12)
})

test('rapid inventory selections send one save at a time and keep the latest selection', async () => {
  const { createAutosaveQueue } = load('src/lib/autosave.ts', { axios: {} })
  const queue = createAutosaveQueue()
  const writes = []
  let finishFirst
  queue.schedule('1:product_id', async () => {
    writes.push(1)
    await new Promise(resolve => { finishFirst = resolve })
  })
  queue.flush('1:product_id')
  queue.flush('1:product_id')
  queue.schedule('1:product_id', async () => { writes.push(2) })
  queue.flush('1:product_id')
  queue.schedule('1:product_id', async () => { writes.push(3) })
  queue.flushAll()
  queue.stop()
  assert.deepEqual(writes, [1])
  finishFirst()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(writes, [1, 3])
})

async function clients(service) {
  const channels = []
  const timers = new Map()
  let timerId = 0, clientId = 0
  const globals = {
    document: { activeElement: null }, HTMLInputElement: class {}, HTMLTextAreaElement: class {},
    crypto: { randomUUID: () => 'client-' + ++clientId },
    setTimeout: (callback, delay) => { timers.set(++timerId, { callback, delay }); return timerId },
    clearTimeout: id => timers.delete(id),
  }
  const reservations = new Map()
  let revision = 0
  const boardService = {
    ...service,
    async preview(board, payload) {
      if (service.preview) await service.preview(board, payload)
      const order = ++revision
      reservations.set(`${payload.clientId}:${payload.clientSeq}`, payload)
      channels.forEach(peer => peer.handler({ ...payload, revision: order, type: 'field_changed' }))
      return { revision: order }
    },
    async commit(board, id, sequence) {
      const payload = reservations.get(`${id}:${sequence}`)
      const value = payload.value === '' && ['max_quantity', 'quantity'].includes(payload.field) ? 0 : payload.value
      if (payload.recordId > 0) await service.update?.(board, payload.resource, payload.recordId, { [payload.field]: value })
      else await service.create?.(board, payload.resource, { ...payload.relations, [payload.field]: value })
      return { applied: true, boardRevision: service.boardRevision ?? 20 }
    },
  }
  async function create() {
    const mounted = []
    const vue = {
      provide() {}, inject() {}, shallowRef: value => ({ value }), nextTick: async () => {},
      onMounted: fn => mounted.push(fn), onUnmounted() {},
      watch(source, receive) { receive(source()); return () => {} },
    }
    const { provideLiveBoard } = load('src/composables/useLiveBoard.ts', {
      vue, axios: { isAxiosError: () => false }, '@/lib/services': { boardService },
      './useBoardChannels': { useBoardChannels(_board, _event, receive, connection) {
        mounted.push(() => { channels.push({ handler: receive, connection }); connection('connected', 1) })
      } },
    }, globals)
    const context = provideLiveBoard('drink-refill', () => {}, () => service.currentBoardRevision?.() ?? 18)
    await Promise.all(mounted.map(fn => fn()))
    return context
  }
  const tick = async (through = Infinity) => {
    for (let i = 0; i < 16; i++) await Promise.resolve()
    for (const [id, task] of [...timers]) {
      if (task.delay > through || !timers.delete(id)) continue
      task.callback()
    }
    for (let i = 0; i < 16; i++) await Promise.resolve()
  }
  return { left: await create(), right: await create(), tick, channels }
}
test('server preview sequence discards late updates and an unconfirmed preview expires', async () => {
  const { left, channels, tick } = await clients({})
  const visibleUpdates = []
  left.subscribe((change, restoreCommitted) => visibleUpdates.push(restoreCommitted ? 'saved' : change.value))
  const event = { type: 'field_changed', resource: 'd-rows', recordId: 1, field: 'note', ttl: 500 }
  channels[0].handler({ ...event, value: 'newer', revision: 2 })
  channels[0].handler({ ...event, value: 'older', revision: 1 })
  assert.equal(left.getValue('d-rows', 1, 'note'), 'newer')
  await tick(550)
  assert.equal(left.getValue('d-rows', 1, 'note'), undefined)
  assert.deepEqual(visibleUpdates, ['newer', 'saved'])
})
test('IME previews reflect before Enter; only committed text is saved', async () => {
  const writes = []
  const { left, right, tick } = await clients({ update: async (...args) => writes.push(args) })
  left.preview('d-rows', 12, 'item_name', 'お')
  assert.equal(right.getValue('d-rows', 12, 'item_name'), 'お')
  left.preview('d-rows', 12, 'item_name', 'おちゃ')
  await tick(100)
  assert.equal(right.getValue('d-rows', 12, 'item_name'), 'おちゃ')
  await tick(); assert.equal(writes.length, 0)
  left.edit('d-rows', 12, 'item_name', 'お茶')
  await tick(100)
  assert.equal(right.getValue('d-rows', 12, 'item_name'), 'お茶')
  await tick(); assert.equal(writes.length, 1)
  assert.equal(writes[0][3].item_name, 'お茶')
})

test('an edit made while reconnecting waits for a new epoch and keeps its original base revision', async () => {
  const previews = []
  const writes = []
  const { left, channels, tick } = await clients({
    preview: async (_board, payload) => previews.push(payload),
    update: async (...args) => writes.push(args),
  })
  channels[0].connection('error')
  left.edit('d-rows', 12, 'note', 'offline draft')
  await tick(300)
  assert.equal(left.getValue('d-rows', 12, 'note'), 'offline draft')
  assert.equal(previews.length, 0)
  assert.equal(writes.length, 0)
  channels[0].connection('connected', 2)
  await tick()
  assert.equal(previews.length, 1)
  assert.equal(previews[0].epoch, 2)
  assert.equal(previews[0].baseRevision, 18)
  assert.equal(writes.length, 1)
})

test('IME composition that spans a disconnect keeps the original board revision when committed', async () => {
  for (const beganOffline of [false, true]) {
    let boardRevision = 18
    const previews = []
    const { left, channels, tick } = await clients({
      currentBoardRevision: () => boardRevision,
      preview: async (_board, payload) => previews.push(payload),
    })
    if (beganOffline) channels[0].connection('error')
    left.beginComposition('d-rows', 12, 'note')
    if (!beganOffline) channels[0].connection('error')
    left.preview('d-rows', 12, 'note', 'へんかん')
    boardRevision = 19
    channels[0].connection('connected', 2)
    await tick(100)
    left.edit('d-rows', 12, 'note', '変換')
    await tick()
    assert.equal(previews.at(-1).value, '変換')
    assert.equal(previews.at(-1).baseRevision, 18)
    assert.equal(previews.at(-1).epoch, 2)
  }
})
test('rapid typing is coalesced and the final backspace reaches the other user', async () => {
  const { left, right, tick } = await clients({ update: async () => {} })
  left.edit('d-rows', 1, 'item_name', 'abc')
  left.edit('d-rows', 1, 'item_name', 'abcd')
  left.edit('d-rows', 1, 'item_name', 'ab')
  left.edit('d-rows', 2, 'item_name', 'other')
  assert.equal(right.getValue('d-rows', 1, 'item_name'), 'abc')
  assert.equal(right.getValue('d-rows', 2, 'item_name'), 'other')
  await tick(100)
  assert.equal(right.getValue('d-rows', 1, 'item_name'), 'ab')
})
test('slow saves are serialized and cannot roll back newer typing', async () => {
  const writes = []
  let release
  const { left, right, tick } = await clients({ update: async (_b, _r, _id, values) => { writes.push(values); if (writes.length === 1) await new Promise(resolve => { release = resolve }) } })
  left.edit('d-rows', 1, 'item_name', 'a'); await tick()
  right.edit('d-rows', 1, 'item_name', 'remote')
  right.cancel('d-rows', 1) // Isolate the remote notification from its DB request.
  left.edit('d-rows', 1, 'item_name', 'abc'); await tick()
  assert.equal(writes.length, 1)
  release(); await tick()
  assert.equal(writes.length, 2)
  assert.equal(writes[1].item_name, 'abc')
  assert.equal(left.getValue('d-rows', 1, 'item_name'), 'abc')
})
test('live number fields save valid integers when cleared, fractional, or out of range', async () => {
  const writes = []
  const previews = []
  const { left, tick } = await clients({
    update: async (_board, _resource, _id, values) => writes.push(values.max_quantity),
    preview: async (_board, payload) => previews.push(payload.value),
  })
  for (const value of ['', 5.6, -8, 2_147_483_648]) {
    left.edit('d-rows', 1, 'max_quantity', value)
    await tick(100)
    await tick(300)
  }
  assert.deepEqual(writes, [0, 5, 0, 2_147_483_647])
  assert.deepEqual(previews, ['', 5, 0, 2_147_483_647])
  assert.equal(left.getValue('d-rows', 1, 'max_quantity'), 2_147_483_647)
})
test('deleted records discard queued edits and blur flushes final input', async () => {
  const writes = []
  const { left, tick } = await clients({ update: async (...args) => writes.push(args) })
  left.edit('d-rows', 1, 'item_name', 'discard'); left.cancel('d-rows', 1); await tick()
  assert.equal(writes.length, 0)
  left.edit('d-rows', 2, 'item_name', 'saved'); left.flush('d-rows', 2, 'item_name')
  await tick(0)
  assert.equal(writes.length, 1)
})
test('DB acknowledgement retires the preview; older DB updates cannot erase newer input', async () => {
  const { left } = await clients({ update: async () => {} })
  left.edit('d-rows', 2, 'item_name', 'new')
  const change = value => ({ table: 'dtable_rows', operation: 'UPDATE', record: { id: 2, item_name: value }, oldRecord: null })
  left.reconcile(change('old'))
  assert.equal(left.getValue('d-rows', 2, 'item_name'), 'new')
  left.reconcile(change('new'))
  assert.equal(left.getValue('d-rows', 2, 'item_name'), undefined)
})
test('a newer canonical event received during a save is shown when that save finishes', async () => {
  let finish
  const { left, tick } = await clients({ update: async () => new Promise(resolve => { finish = resolve }) })
  left.edit('d-rows', 2, 'item_name', 'my value')
  await tick(300)
  left.reconcile({ table: 'dtable_rows', operation: 'UPDATE', revision: 21,
    record: { id: 2, item_name: 'last saved', updated_at: new Date(Date.now() + 100).toISOString() },
    oldRecord: { id: 2, item_name: 'my value' },
  })
  assert.equal(left.getValue('d-rows', 2, 'item_name'), 'my value')
  finish()
  await tick(0)
  assert.equal(left.lastChange.value.value, 'last saved')
  assert.equal(left.getValue('d-rows', 2, 'item_name'), undefined)
})
test('deleting MD row or column also cancels unsaved cell creation', async () => {
  const writes = []
  const { left, tick } = await clients({ create: async (...args) => { writes.push(args); return { id: 9 } } })
  left.edit('md-cells', 0, 'value', '1', { row_id: 2, column_id: 3 })
  left.cancel('md-columns', 3); await tick()
  assert.equal(writes.length, 0)
})
