// The assistant conversation lives here, ABOVE the pages, so it survives page changes:
// a question asked on the assistant page keeps running if the user opens another page,
// and the answer is waiting when they come back. Also kept in sessionStorage (per user),
// so a page refresh does not lose it. Cleared on "New chat" and on logout.
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { useAuth, useAuthFetch } from './auth'

const ChatContext = createContext(null)
const MAX_MESSAGES = 60
export const chatKey = (username) => `p4_chat_${username}`

function load(key) {
  try {
    return JSON.parse(sessionStorage.getItem(key)) || []
  } catch {
    return []
  }
}

function store(key, messages) {
  try {
    sessionStorage.setItem(key, JSON.stringify(messages.slice(-MAX_MESSAGES)))
  } catch {
    // storage full or blocked: the chat still works for this page view
  }
}

export function ChatProvider({ children }) {
  const { user } = useAuth()
  const authFetch = useAuthFetch()
  const key = chatKey(user?.username ?? 'anonymous')
  const [messages, setMessages] = useState(() => load(key))
  const [pending, setPending] = useState(null) // { question, startedAt } while the agents work
  const busyRef = useRef(false)

  useEffect(() => store(key, messages), [key, messages])

  const send = useCallback(async (question, lang) => {
    if (!question || busyRef.current) return
    busyRef.current = true
    setMessages((m) => [...m, { role: 'user', text: question }])
    setPending({ question, startedAt: Date.now() })
    try {
      const res = await authFetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question, lang }),
      })
      const body = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(body.detail || body.error || `HTTP ${res.status}`)
      setMessages((m) => [...m, { role: 'bot', text: body.answer, result: body }])
    } catch (err) {
      setMessages((m) => [...m, { role: 'bot', text: err.message, error: true }])
    } finally {
      busyRef.current = false
      setPending(null)
    }
  }, [authFetch])

  /** Show a saved question and its answer again, without asking the model. */
  const reopen = useCallback((row) => {
    setMessages((m) => [
      ...m,
      { role: 'user', text: row.question },
      { role: 'bot', text: row.answer, result: { ...row, fromHistory: true } },
    ])
  }, [])

  const clear = useCallback(() => setMessages([]), [])

  return (
    <ChatContext.Provider value={{ messages, pending, send, reopen, clear }}>
      {children}
    </ChatContext.Provider>
  )
}

export const useChat = () => useContext(ChatContext)
