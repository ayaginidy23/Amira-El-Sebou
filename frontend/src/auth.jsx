// Who is logged in. The token is kept for this browser session only (sessionStorage),
// sent with every API call, and dropped on logout or when the backend answers 401.
import { createContext, useCallback, useContext, useMemo, useState } from 'react'

const AuthContext = createContext(null)
const KEY = 'p4_session'
export const ROLE_LEVEL = { viewer: 1, manager: 2, admin: 3 }

function loadSession() {
  try {
    return JSON.parse(sessionStorage.getItem(KEY)) || null
  } catch {
    return null
  }
}

function saveSession(session) {
  try {
    if (session) sessionStorage.setItem(KEY, JSON.stringify(session))
    else sessionStorage.removeItem(KEY)
  } catch {
    // storage blocked: the session lasts until the page is reloaded
  }
}

export function AuthProvider({ children }) {
  const [session, setSession] = useState(loadSession)

  const login = useCallback(async (username, password) => {
    const res = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) throw Object.assign(new Error(body.detail || `HTTP ${res.status}`), { status: res.status })
    saveSession(body)
    setSession(body)
  }, [])

  const logout = useCallback(() => {
    try {
      Object.keys(sessionStorage).filter((k) => k.startsWith('p4_chat_')).forEach((k) => sessionStorage.removeItem(k))
    } catch {
      // nothing stored
    }
    saveSession(null)
    setSession(null)
  }, [])

  const value = useMemo(() => ({
    token: session?.token ?? null,
    user: session?.user ?? null,
    login,
    logout,
    /** can('manager') -> true for manager and admin */
    can: (role) => (ROLE_LEVEL[session?.user?.role] ?? 0) >= ROLE_LEVEL[role],
  }), [session, login, logout])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export const useAuth = () => useContext(AuthContext)

/** fetch() with the login token; logs out automatically when the session has expired. */
export function useAuthFetch() {
  const { token, logout } = useAuth()
  return useCallback(async (path, options = {}) => {
    const res = await fetch(path, {
      ...options,
      headers: { ...(options.headers || {}), Authorization: `Bearer ${token}` },
    })
    if (res.status === 401) logout()
    return res
  }, [token, logout])
}
