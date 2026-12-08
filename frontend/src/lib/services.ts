import { api } from '@/lib/api'
import type {
  AppUser,
  InventoryCheck,
  MealReport,
  Product,
  ProductCategory,
  RestockReport,
  RestockStatus,
  Role,
  Store,
  DrinkBoardData,
  InventoryBoardData,
  MealDrinkBoardData,
  MealFoodBoardData,
} from '@/lib/types'

export const mastersService = {
  async stores() {
    const { data } = await api.get<Store[]>('/stores')
    return data
  },
  async products(category: ProductCategory) {
    const { data } = await api.get<Product[]>('/products', { params: { category } })
    return data
  },
}

export const userService = {
  async list() {
    const { data } = await api.get<AppUser[]>('/users')
    return data
  },
  async create(payload: {
    display_name: string
    email: string
    password: string
    role_id: number
    is_active: boolean
  }) {
    const { data } = await api.post<AppUser>('/users', payload)
    return data
  },
  async updateRole(userId: string, roleId: number) {
    const { data } = await api.patch<AppUser>(`/users/${userId}/role`, { role_id: roleId })
    return data
  },
  async updateStatus(userId: string, isActive: boolean) {
    const { data } = await api.patch<AppUser>(`/users/${userId}/status`, { is_active: isActive })
    return data
  },
}

export const roleService = {
  async list() {
    const { data } = await api.get<Role[]>('/roles')
    return data
  },
  async create(payload: { code: string; name: string; description?: string | null }) {
    const { data } = await api.post<Role>('/roles', payload)
    return data
  },
  async update(roleId: number, payload: { code?: string; name?: string; description?: string | null }) {
    const { data } = await api.patch<Role>(`/roles/${roleId}`, payload)
    return data
  },
  async remove(roleId: number) {
    await api.delete(`/roles/${roleId}`)
  },
}

export const reportService = {
  async mealReports(reportDate?: string) {
    const { data } = await api.get<MealReport[]>('/meal-reports', {
      params: reportDate ? { report_date: reportDate } : undefined,
    })
    return data
  },
  async createMealReport(payload: {
    report_date: string
    store_id: number
    product_id: number
    quantity: number
    note?: string | null
  }) {
    const { data } = await api.post<MealReport>('/meal-reports', payload)
    return data
  },
  async upsertMealReport(payload: {
    report_date: string
    store_id: number
    product_id: number
    quantity: number
    note?: string | null
  }) {
    const { data } = await api.put<MealReport>('/meal-reports/cell', payload)
    return data
  },
  async updateMealReport(reportId: number, payload: { quantity?: number; note?: string | null }) {
    const { data } = await api.patch<MealReport>(`/meal-reports/${reportId}`, payload)
    return data
  },
  async drinkRefills() {
    const { data } = await api.get<RestockReport[]>('/drink-refills')
    return data
  },
  async createDrinkRefill(payload: {
    store_id: number
    product_id: number
    quantity: number
    note?: string | null
  }) {
    const { data } = await api.post<RestockReport>('/drink-refills', payload)
    return data
  },
  async updateDrinkStatus(reportId: number, status: RestockStatus) {
    const { data } = await api.patch<RestockReport>(`/drink-refills/${reportId}/status`, { status })
    return data
  },
  async updateDrinkRefill(
    reportId: number,
    payload: { quantity?: number; status?: RestockStatus; note?: string | null },
  ) {
    const { data } = await api.patch<RestockReport>(`/drink-refills/${reportId}`, payload)
    return data
  },
  async inventoryChecks() {
    const { data } = await api.get<InventoryCheck[]>('/inventory-checks')
    return data
  },
  async createInventoryCheck(payload: {
    check_date: string
    store_id: number
    product_id: number
    expected_quantity?: number | null
    actual_quantity: number
    is_confirmed: boolean
    note?: string | null
  }) {
    const { data } = await api.post<InventoryCheck>('/inventory-checks', payload)
    return data
  },
  async updateInventoryCheck(
    reportId: number,
    payload: {
      expected_quantity?: number
      actual_quantity?: number
      is_confirmed?: boolean
      note?: string | null
    },
  ) {
    const { data } = await api.patch<InventoryCheck>(`/inventory-checks/${reportId}`, payload)
    return data
  },
}

export type BoardKey = 'drink-refill' | 'meal-drink' | 'meal-food' | 'inventory'
export type BoardResource =
  | 'd-rows'
  | 'md-rows'
  | 'md-columns'
  | 'md-cells'
  | 'mf-sections'
  | 'mf-rows'
  | 'mf-containers'
  | 'm-rows'

export const boardService = {
  async sync<T>(board: BoardKey, afterRevision?: number, afterScope?: string) {
    const result = await api.get<T>(`/boards/${board}`, { params: { after_revision: afterRevision, after_scope: afterScope } })
    return result.status === 204 ? null : result.data
  },
  async drink() {
    const { data } = await api.get<DrinkBoardData>('/boards/drink-refill')
    return data
  },
  async mealDrink() {
    const { data } = await api.get<MealDrinkBoardData>('/boards/meal-drink')
    return data
  },
  async mealFood() {
    const { data } = await api.get<MealFoodBoardData>('/boards/meal-food')
    return data
  },
  async inventory() {
    const { data } = await api.get<InventoryBoardData>('/boards/inventory')
    return data
  },
  async create<T>(board: BoardKey, resource: BoardResource, values: Record<string, unknown>) {
    const { data } = await api.post<T>(`/boards/${board}/${resource}`, { values })
    return data
  },
  async update<T>(board: BoardKey, resource: BoardResource, id: number, values: Record<string, unknown>) {
    const { data } = await api.patch<T>(`/boards/${board}/${resource}/${id}`, { values })
    return data
  },
  async preview(board: BoardKey, payload: object) {
    const { data } = await api.post<{ revision: number }>(`/boards/${board}/live/preview`, payload, { timeout: 3_000 })
    return data
  },
  async commit(board: BoardKey, clientId: string, clientSeq: number) {
    const { data } = await api.post<{ applied: boolean; revision: number; boardRevision: number; recordId?: number }>(
      `/boards/${board}/live/commit`, { clientId, clientSeq }, { timeout: 4_000 },
    )
    return data
  },
  async remove(board: BoardKey, resource: BoardResource, id: number) {
    await api.delete(`/boards/${board}/${resource}/${id}`)
  },
  async reorder(board: BoardKey, resource: BoardResource, ids: number[]) {
    await api.put(`/boards/${board}/${resource}/order`, {
      items: ids.map((id, sort_order) => ({ id, sort_order })),
    })
  },
  async lock(board: 'drink-refill' | 'meal-drink', values: Record<string, unknown>) {
    await api.put(`/boards/${board}/lock`, values)
  },
  async clear(board: BoardKey, values: Record<string, unknown> = {}) {
    await api.post(`/boards/${board}/actions/clear`, values)
  },
}
