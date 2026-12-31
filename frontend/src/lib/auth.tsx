import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, ApiError } from '@/lib/api'
import type { CurrentUser, SetupStatus } from '@/lib/types'

interface AuthState {
  user: CurrentUser | null
  setup: SetupStatus | null
  loading: boolean
  refresh: () => Promise<void>
  login: (username: string, password: string) => Promise<void>
  setupAdmin: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<CurrentUser | null>(null)
  const [setup, setSetup] = useState<SetupStatus | null>(null)
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    const status = await api.get<SetupStatus>('/setup/status')
    setSetup(status)
    if (!status.initialized) {
      setUser(null)
      setLoading(false)
      return
    }
    try {
      const me = await api.get<CurrentUser>('/auth/me')
      setUser(me)
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 401) throw error
      setUser(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    refresh().catch(() => setLoading(false))
  }, [refresh])

  useEffect(() => {
    const onExpired = () => setUser(null)
    window.addEventListener('auth:expired', onExpired)
    return () => window.removeEventListener('auth:expired', onExpired)
  }, [])

  const login = useCallback(async (username: string, password: string) => {
    const result = await api.post<{ user: CurrentUser }>('/auth/login', { username, password })
    setUser(result.user)
  }, [])

  const setupAdmin = useCallback(async (username: string, password: string) => {
    const result = await api.post<{ user: CurrentUser }>('/setup', {
      username,
      password,
      source_path: '.',
      source_name: '默认来源',
    })
    setUser(result.user)
    setSetup(await api.get<SetupStatus>('/setup/status'))
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.post('/auth/logout')
    } finally {
      setUser(null)
    }
  }, [])

  const value = useMemo(
    () => ({ user, setup, loading, refresh, login, setupAdmin, logout }),
    [user, setup, loading, refresh, login, setupAdmin, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth 必须在 AuthProvider 内使用')
  return context
}