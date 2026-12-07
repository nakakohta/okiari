import assert from 'node:assert/strict'
import { handleApiRequest } from './api.ts'

const actor = '00000000-0000-0000-0000-000000000001'
const baseUrl = 'https://example.test'
const env = {
  SUPABASE_URL: baseUrl,
  SUPABASE_PUBLISHABLE_KEY: 'test-public-key',
  SUPABASE_SECRET_KEY: 'test-service-secret',
}

function call(path: string, method: string, payload: Record<string, unknown>) {
  return handleApiRequest(new Request(baseUrl + path, {
    method,
    headers: { Authorization: 'Bearer test-token', 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }), env)
}

async function withDatabase(
  options: { locked?: boolean; role?: string; canView?: boolean },
  check: (writes: Request[]) => Promise<void>,
) {
  const originalFetch = globalThis.fetch
  const writes: Request[] = []
  globalThis.fetch = async (input, init) => {
    const request = new Request(input, init)
    const url = new URL(request.url)
    if (url.pathname === '/auth/v1/user') return Response.json({ id: actor })
    if (url.pathname === '/realtime/v1/api/broadcast') {
      writes.push(request)
      return new Response(null, { status: 202 })
    }
    const records: Record<string, object> = {
      app_users: { id: actor, is_active: true, role: { code: options.role ?? 'sub_leader' } },
      user_store_assignments: { store_id: 1, can_edit: true, can_view: options.canView ?? true },
      shared_boards: { id: 5, revision: 10 },
      meal_reports: { id: 10, store_id: 1 },
      dtable_rows: { id: 10, board_id: 5, store_id: 1, scope: 'drink' },
      mftable_sections: { id: 10, board_id: 5, store_id: 2 },
      mdtable_rows: { id: 10, board_id: 5, floor_group: 'first', booth: 'Store One' },
      mdtable_columns: { id: 11, board_id: 5, floor_group: 'first' },
      mdtable_cells: { id: 12, board_id: 5, row_id: 10, column_id: 11, value: '12' },
      stores: { id: 1 },
      dtable_locks: { column_key: 'name' },
    }
    const table = url.pathname.replace('/rest/v1/', '')
    assert.ok(Object.hasOwn(records, table), `Unexpected request: ${request.url}`)
    if (request.method === 'GET') {
      if (table === 'dtable_rows' && url.searchParams.has('board_id') && !url.searchParams.has('id')) {
        const rows = [records[table], { ...records[table], id: 11, store_id: 2 }]
        return Response.json(url.searchParams.get('store_id') === 'in.(1)' ? rows.slice(0, 1) : rows)
      }
      if (table === 'dtable_locks' && !options.locked) return Response.json([])
      const accept = request.headers.get('accept') || ''
      return Response.json(accept.includes('vnd.pgrst.object') ? records[table] : [records[table]])
    }
    writes.push(request)
    return Response.json(records[table])
  }
  try {
    await check(writes)
  } finally {
    globalThis.fetch = originalFetch
  }
}

Deno.test('report updates accept business fields and reject server-managed fields', async () => {
  await withDatabase({}, async (writes) => {
    const path = '/meal-reports/10'
    assert.equal((await call(path, 'PATCH', { store_id: 2 })).status, 400)
    assert.equal((await call(path, 'PATCH', { created_at: '2026-01-01' })).status, 400)
    assert.equal(writes.length, 0)
    assert.equal((await call(path, 'PATCH', { note: 'Updated' })).status, 200)
    assert.equal(writes.length, 1)
    const request = writes[0]
    assert.equal(new URL(request.url).searchParams.get('store_id'), 'eq.1')
    const { note, reported_by, store_id } = await request.json()
    assert.equal(note, 'Updated')
    assert.equal(reported_by, actor)
    assert.equal(store_id, undefined)
  })
})

Deno.test('board updates enforce original store permissions and column locks', async () => {
  await withDatabase({ locked: true }, async (writes) => {
    assert.equal((await call('/boards/meal-food/mf-sections/10', 'PATCH', { values: { store_id: 1 } })).status, 403)
    assert.equal((await call('/boards/drink-refill/d-rows/10', 'PATCH', { values: { item_name: 'Tea' } })).status, 403)
    assert.equal(writes.length, 0)
  })
  await withDatabase({ canView: false }, async (writes) => {
    assert.equal((await call('/boards/drink-refill/d-rows/10', 'PATCH', { values: { item_name: 'Tea' } })).status, 403)
    assert.equal(writes.length, 0)
  })
  await withDatabase({}, async (writes) => {
    assert.equal((await call('/boards/drink-refill/d-rows/10', 'PATCH', { values: { item_name: 'Tea' } })).status, 200)
    assert.equal(writes.length, 1)
  })
})

Deno.test('drink board selects only the assigned stores for a viewer', async () => {
  await withDatabase({ role: 'viewer' }, async () => {
    const response = await handleApiRequest(new Request(baseUrl + '/boards/drink-refill', {
      headers: { Authorization: 'Bearer test-token' },
    }), env)
    assert.equal(response.status, 200)
    const data = await response.json()
    assert.deepEqual(data.dtable_rows.map((row: { store_id: number }) => row.store_id), [1])
    assert.equal(data.store_scope, '1')
    for (const [scope, status] of [['1', 204], ['1,2', 200]] as const) {
      const conditional = await handleApiRequest(new Request(baseUrl + `/boards/drink-refill?after_revision=10&after_scope=${scope}`, {
        headers: { Authorization: 'Bearer test-token' },
      }), env)
      assert.equal(conditional.status, status)
    }
  })
})

Deno.test('preview publishes an authorized provisional cell without saving it', async () => {
  const payload = {
    resource: 'md-cells', recordId: 0, field: 'value', value: 'お茶', revision: 1,
    clientId: 'test-client', clientSeq: 1, relations: { row_id: 10, column_id: 11 },
  }
  const path = '/boards/meal-drink/live/preview'
  await withDatabase({ role: 'viewer' }, async (writes) => {
    assert.equal((await call(path, 'POST', payload)).status, 403)
    assert.equal(writes.length, 0)
  })
  await withDatabase({}, async (writes) => {
    assert.equal((await call(path, 'POST', payload)).status, 200)
    assert.equal(writes.length, 1)
    const request = writes[0]
    assert.equal(new URL(request.url).pathname, '/realtime/v1/api/broadcast')
    assert.deepEqual(await request.json(), {
      messages: [{
        topic: 'board:meal-drink:preview', event: 'field_changed', private: true,
        payload: { ...payload, type: 'field_changed' },
      }],
    })
  })
})

Deno.test('a new meal drink cell uses its row and column as the upsert key', async () => {
  await withDatabase({}, async (writes) => {
    const response = await call('/boards/meal-drink/md-cells', 'POST', {
      values: { row_id: 10, column_id: 11, value: '12' },
    })
    assert.equal(response.status, 200)
    assert.equal((await response.json()).id, 12)
    assert.equal(writes.length, 1)
    const request = writes[0]
    assert.equal(new URL(request.url).searchParams.get('on_conflict'), 'row_id,column_id')
    assert.match(request.headers.get('prefer') ?? '', /resolution=merge-duplicates/)
    const fields = await request.json()
    assert.deepEqual(Object.keys(fields).sort(), ['board_id', 'column_id', 'row_id', 'updated_at', 'updated_by', 'value'])
    assert.equal(fields.updated_by, actor)
  })
})
