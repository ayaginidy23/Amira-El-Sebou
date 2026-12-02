// Loads JSON from the backend (with the login token) and tracks loading / error state.
import { useEffect, useState } from 'react'
import { useAuthFetch } from './auth'

export function useApi(path) {
  const authFetch = useAuthFetch()
  const [state, setState] = useState({ data: null, loading: true, error: null })

  useEffect(() => {
    let active = true // ignore a late answer if the page changed meanwhile
    setState({ data: null, loading: true, error: null })
    authFetch(path)
      .then(async (res) => {
        if (!res.ok) {
          // the backend returns {detail} (and {error} for crashes): show the reason
          let detail = `HTTP ${res.status}`
          try {
            const body = await res.json()
            detail = body.detail ? `${body.error ?? ''} ${body.detail}`.trim() : detail
          } catch { /* not JSON */ }
          throw new Error(detail)
        }
        return res.json()
      })
      .then((data) => active && setState({ data, loading: false, error: null }))
      .catch((err) => active && setState({ data: null, loading: false, error: err.message }))
    return () => {
      active = false
    }
  }, [path, authFetch])

  return state
}
