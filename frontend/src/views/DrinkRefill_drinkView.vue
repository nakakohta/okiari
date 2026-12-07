<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import AppHeader from '@/components/AppHeader.vue'
import Sidebar from '@/components/AppSidebar.vue'
import DTable from '@/components/RestockTable/DTable.vue'
import { provideLiveBoard } from '@/composables/useLiveBoard'
import { useRealtimeBoard } from '@/composables/useRealtimeBoard'
import { boardService, mastersService } from '@/lib/services'
import { useAuthStore } from '@/stores/auth'
import type { DrinkBoardData, DTableLock, DTableRow, Store } from '@/lib/types'

const auth = useAuthStore()
const stores = ref<Store[]>([])
const data = ref<DrinkBoardData | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const activeStores = computed(() => stores.value
  .filter((store) =>
    store.is_active &&
    store.drink_refill_visible &&
    store.name !== 'フード売店' &&
    auth.canViewStore(store.id)
  )
  .sort((left, right) =>
    (left.drink_refill_sort_order ?? Number.MAX_SAFE_INTEGER)
    - (right.drink_refill_sort_order ?? Number.MAX_SAFE_INTEGER),
  ))

async function load(silent = false) {
  const version = snapshotVersion()
  if (!silent) loading.value = true
  try {
    const [storeData, board] = await Promise.all([mastersService.stores(), boardService.drink()])
    stores.value = storeData
    acceptSnapshot(board, version)
    errorMessage.value = ''
  } catch { errorMessage.value = 'ドリンク補充表を取得できませんでした。' }
  finally { if (!silent) loading.value = false }
}
function groupByScope<T extends { store_id: number; scope: string }>(records: readonly T[], previous?: Map<string, T[]>) {
  const groups = new Map<string, T[]>()
  for (const record of records) {
    const key = `${record.store_id}:${record.scope}`
    const group = groups.get(key)
    if (group) group.push(record)
    else groups.set(key, [record])
  }
  for (const [key, group] of groups) {
    const old = previous?.get(key)
    if (old?.length === group.length && group.every((record, index) => record === old[index])) groups.set(key, old)
  }
  return groups
}
const noRows: DTableRow[] = []
const noLocks: DTableLock[] = []
const rowsByScope = computed<Map<string, DTableRow[]>>((previous) => groupByScope(data.value?.dtable_rows ?? noRows, previous))
const locksByScope = computed<Map<string, DTableLock[]>>((previous) => groupByScope(data.value?.dtable_locks ?? noLocks, previous))
function rows(storeId: number, scope: 'drink' | 'consumable') { return rowsByScope.value.get(`${storeId}:${scope}`) ?? noRows }
function locks(storeId: number, scope: 'drink' | 'consumable') { return locksByScope.value.get(`${storeId}:${scope}`) ?? noLocks }
const viewStores = () => activeStores.value.map((store) => store.id)
const live = provideLiveBoard('drink-refill', () => load(true), viewStores)
const { realtimeState, acceptSnapshot, snapshotVersion } = useRealtimeBoard('drink-refill', data, live.reconcile, viewStores)
onMounted(load)
</script>

<template>
  <div class="layout"><Sidebar /><main class="content">
    <AppHeader title="ドリンク補充" description="入力内容は自動保存され、同じ表を開いているユーザーへ反映されます。" />
    <div class="store-menu"><div class="menu-head"><h2>売店一覧</h2><span :class="['realtime',realtimeState]">{{ realtimeState === 'connected' ? '● リアルタイム接続中' : '● 再接続中' }}</span></div><nav><template v-for="store in activeStores" :key="store.id"><a v-if="store.name !== 'フード売店'" :href="`#store-${store.id}`">{{ store.name }}</a></template></nav></div>
    <p v-if="errorMessage" class="error">{{ errorMessage }}</p><p v-if="loading" class="muted">読み込み中...</p>
    <template v-for="store in activeStores" :Key="store.id">
      <section v-if="store.name !== 'フード売店'" :id="`store-${store.id}`" class="store-section">
        <h2>{{ store.name }}</h2>
        <!-- <DTable title="ドリンク補充" :store-id="store.id" scope="drink" :rows="rows(store.id,'drink')" :locks="locks(store.id,'drink')" :readonly="!auth.canEditStore(store.id)" :can-manage-locks="auth.canManageLocks" :can-delete="auth.canManage" @refresh="load(true)" @error="errorMessage = $event" /> -->
        <DTable title="消耗品補充" :store-id="store.id" scope="consumable" :rows="rows(store.id,'consumable')" :locks="locks(store.id,'consumable')" :readonly="!auth.canEditStore(store.id)" :can-manage-locks="auth.canManageLocks" :can-delete="auth.canManage" @refresh="load(true)" @error="errorMessage = $event" />
      </section>
    </template>
  </main></div>
</template>

<style scoped>
.content{
  flex:1;min-width:0;padding:40px;background:#f5f7fa
  }
.store-menu{
  position:sticky;top:15px;z-index:90;margin-bottom:28px;padding:18px;border:1px solid #e2e8f0;border-radius:12px;background:white;box-shadow:0 8px 22px #0f172a12
  }
.menu-head{
  display:flex;align-items:center;justify-content:space-between
}
.menu-head h2{
  margin:0}nav{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}nav a{border-radius:7px;background:#2563eb;color:white;padding:7px 12px;text-decoration:none;font-weight:700
}
.store-section{
  scroll-margin-top:180px;margin-bottom:30px;padding:24px;border:1px solid #e2e8f0;border-radius:14px;background:#fff
}
.store-section>h2{
  padding-left:12px;border-left:5px solid #2563eb
}
.realtime{
  color:#b45309;font-size:13px;font-weight:700
}
.realtime.connected{
  color:#15803d
}
.error{
  padding:10px;background:#fee2e2;color:#b91c1c
  }
  .muted{
    color:#64748b
  }
  @media(max-width:767px) {
  .content {
    width: 100%;
    min-width: 0;
    padding: 18px 12px 100px;
    overflow-x: hidden;
  }

  .store-menu {
    position: sticky;
    top: 0;
    padding: 12px;
    margin-bottom: 16px;
  }

  .store-menu nav {
    display: flex;
    flex-wrap: nowrap;
    overflow-x: auto;
    gap: 8px;
    padding-bottom: 5px;
    -webkit-overflow-scrolling: touch;
  }

  .store-menu nav a {
    flex-shrink: 0;
    white-space: nowrap;
    font-size: 12px;
  }

  .store-section {
    padding: 14px;
    margin-bottom: 18px;
    scroll-margin-top: 100px;
  }

  .store-section > h2 {
    font-size: 18px;
  }

  .menu-head {
    flex-wrap: wrap;
    gap: 8px;
  }

  .realtime {
    font-size: 11px;
  }
}

</style>
