import { isAxiosError } from 'axios'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api } from '@/lib/api'
import type { AppUser, MeResponse, Role, StoreAssignment } from '@/lib/types'

export const useAuthStore = defineStore('auth', () => {
  const initialized = ref(false)
  const loading = ref(false)
  const role = ref<string | null>(null)
  const roleDetail = ref<Role | null>(null)
  const user = ref<AppUser | null>(null)
  const storeAssignments = ref<StoreAssignment[]>([])
  const mustChangePassword = ref(false)

  const isAuthenticated = computed(() => Boolean(user.value))
  const canManage = computed(() => role.value === 'admin')
  const canManageLocks = computed(() => role.value === 'admin' || role.value === 'leader')
  const canEditReports = computed(() => ['admin', 'leader', 'sub_leader'].includes(role.value || ''))

  function reset() {
    role.value = null
    roleDetail.value = null
    user.value = null
    storeAssignments.value = []
    mustChangePassword.value = false
  }

  async function fetchMe() {
    const requestProfile = () => api.get<MeResponse>('/auth/me', { timeout: 30_000 })
    const { data } = await requestProfile().catch((error: unknown) => {
      if (!isAxiosError(error) || error.response?.status !== 503) throw error
      return requestProfile()
    })
    user.value = data.user
    roleDetail.value = data.role
    role.value = data.role.code
    storeAssignments.value = data.store_assignments
    mustChangePassword.value = data.must_change_password
    return data
  }

  function canViewStore(storeId: number) {
    return role.value === 'admin' || role.value === 'leader' || storeAssignments.value.some(
      (assignment) => assignment.store_id === storeId && assignment.can_view,
    )
  }

  function canEditStore(storeId: number) {
    return role.value === 'admin' || role.value === 'leader' || (
      canEditReports.value && storeAssignments.value.some(
        (assignment) => assignment.store_id === storeId && assignment.can_edit,
      )
    )
  }

  async function initialize() {
    if (initialized.value) return
    initialized.value = true
    try {
      await fetchMe()
    } catch {
      reset()
    }
  }

  async function login(email: string, password: string) {
    loading.value = true
    try {
      await api.post('/auth/login', { email, password })
      await fetchMe()
      return { success: true }
    } catch (error) {
      reset()
      if (isAxiosError(error) && error.response?.status === 401) {
        return { success: false, error: 'メールアドレスまたはパスワードが正しくありません' }
      }
      if (isAxiosError(error) && error.response?.status === 429) {
        return { success: false, error: 'ログイン試行が多すぎます。時間をおいて再試行してください。' }
      }
      return { success: false, error: 'ログイン情報を取得できませんでした' }
    } finally {
      loading.value = false
    }
  }

  async function logout() {
    await api.post('/auth/logout')
    reset()
  }

  async function changePassword(currentPassword: string, newPassword: string) {
    await api.post('/auth/password', { current_password: currentPassword, new_password: newPassword })
    await fetchMe()
  }

  return {
    initialized,
    loading,
    role,
    roleDetail,
    user,
    storeAssignments,
    mustChangePassword,
    isAuthenticated,
    canManage,
    canManageLocks,
    canEditReports,
    canViewStore,
    canEditStore,
    initialize,
    fetchMe,
    login,
    logout,
    changePassword,
  }
})
