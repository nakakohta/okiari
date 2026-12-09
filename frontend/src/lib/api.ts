import axios from 'axios'
import { apiBaseUrl } from '@/lib/apiBase'

export const api = axios.create({
  baseURL: apiBaseUrl(),
  timeout: 12_000,
  headers: { 'Content-Type': 'application/json' },
})

api.interceptors.response.use(
  response => response,
  error => {
    if (error.response?.status === 401 && window.location.pathname !== '/login') {
      window.location.assign('/login')
    }
    return Promise.reject(error)
  },
)
