// Final app - AI assistant. Each question goes to /api/chat, where the agents
// (Memory -> Planner -> Data -> Analyst -> Critic -> Reporter) answer it from the read-only tools.
// The conversation is kept in ChatProvider (chat.jsx), so it survives page changes and refreshes,
// and the user's saved questions come back from the database (app.chat_log).
import { useEffect, useRef, useState } from 'react'
import { useAuthFetch } from '../auth'
import { useChat } from '../chat'
import { Pager, usePaged } from '../components/ui'
import { date } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

const SUGGESTIONS = {
  en: [
    'What is our total revenue?',
    'How did this week compare with last week?',
    'What is the forecast for next week?',
    'Which products have the lowest margin?',
    'How much money is overdue more than 31 days?',
    'Revenue by month',
  ],
  ar: [
    'إجمالي الإيرادات كام؟',
    'الأسبوع ده كان عامل إزاي مقارنة باللي فات؟',
    'إيه توقع الأسبوع الجاي؟',
    'أنهي منتجات هامشها أقل حاجة؟',
    'قد إيه فلوس متأخرة أكتر من 31 يوم؟',
    'الإيرادات حسب الشهر',
  ],
}

function Feedback({ id, initial }) {
  const { t } = useSettings()
  const authFetch = useAuthFetch()
  const [sent, setSent] = useState(initial ?? null)
  if (!id) return null
  if (sent) return <span className="chip">{sent > 0 ? '👍' : '👎'} {t('assistant.thanks')}</span>
  async function rate(value) {
    const res = await authFetch(`/api/chat/${id}/feedback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value }),
    })
    if (res.ok) setSent(value)
  }
  return (
    <span className="feedback">
      <button type="button" className="btn icon-btn small" onClick={() => rate(1)} aria-label={t('assistant.helpful')}>👍</button>
      <button type="button" className="btn icon-btn small" onClick={() => rate(-1)} aria-label={t('assistant.notHelpful')}>👎</button>
    </span>
  )
}

function Trace({ result }) {
  const { t } = useSettings()
  if (!result.steps?.length) return null
  return (
    <details className="trace">
      <summary>{t('assistant.howAnswered', { s: result.seconds ?? '—' })}</summary>
      <ol className="steps">
        {result.steps.map((s, i) => (
          <li key={i}>
            <span className={`agent agent-${s.agent}`}>{t(`assistant.agents.${s.agent}`)}</span>
            <span className="step-detail" dir="ltr">{s.detail}</span>
            <span className="chip">{((s.ms ?? 0) / 1000).toFixed(1)}s</span>
          </li>
        ))}
      </ol>
      {result.model && <p className="chip" dir="ltr">{t('assistant.model')}: {result.model}</p>}
    </details>
  )
}

/** The user's saved questions (from the database), loaded only when opened. */
function SavedQuestions({ onOpen }) {
  const { t } = useSettings()
  const { data, loading, error } = useApi('/api/chat/history?limit=50')
  const items = data?.items ?? []
  const { shown, pager } = usePaged(items, 6)
  if (loading) return <p className="muted">{t('common.loading')}</p>
  if (error) return <p className="muted">{error}</p>
  if (!items.length) return <p className="muted">{t('assistant.noHistory')}</p>
  return (
    <>
      <ul className="history-list">
        {shown.map((row) => (
          <li key={row.id}>
            <button type="button" className="history-item" onClick={() => onOpen(row)}>
              <span dir="auto">{row.question}</span>
              <span className="chip">{date(row.created_at)} {String(row.created_at ?? '').slice(11, 16)}</span>
            </button>
          </li>
        ))}
      </ul>
      <Pager {...pager} />
    </>
  )
}

export default function Assistant() {
  const { t, lang } = useSettings()
  const { messages, pending, send, reopen, clear } = useChat()
  const [input, setInput] = useState('')
  const [showHistory, setShowHistory] = useState(false)
  const [now, setNow] = useState(Date.now())
  const endRef = useRef(null)

  // seconds counter while the agents work; based on the start time, so it is right after a page change
  useEffect(() => {
    if (!pending) return undefined
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [pending])
  const elapsed = pending ? Math.max(0, Math.round((now - pending.startedAt) / 1000)) : 0

  // Braces matter: an effect may only return a cleanup function, and newer
  // browsers return a Promise from scrollIntoView.
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, pending])

  function submit(text) {
    const question = (text ?? input).trim()
    if (!question || pending) return
    setInput('')
    send(question, lang)
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{t('pages.assistant')}</h1>
          <p className="muted">{t('assistant.subtitle')}</p>
        </div>
        <div className="filters">
          <button type="button" className="btn" onClick={() => setShowHistory((x) => !x)} aria-expanded={showHistory}>
            {t('assistant.history')}
          </button>
          {messages.length > 0 && (
            <button type="button" className="btn" onClick={clear} disabled={Boolean(pending)}>
              {t('assistant.clear')}
            </button>
          )}
        </div>
      </div>

      {showHistory && (
        <section className="card">
          <div className="card-head"><h3>{t('assistant.history')}</h3></div>
          <p className="muted">{t('assistant.historyHint')}</p>
          <SavedQuestions onOpen={(row) => { reopen(row); setShowHistory(false) }} />
        </section>
      )}

      <section className="card chat">
        <div className="chat-log" aria-live="polite">
          {messages.length === 0 && !pending && (
            <div className="chat-empty">
              <p className="muted">{t('assistant.intro')}</p>
              <div className="suggestions">
                {SUGGESTIONS[lang].map((s) => (
                  <button key={s} type="button" className="btn" onClick={() => submit(s)}>{s}</button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m, i) => (
            <div key={i} className={`bubble ${m.role}${m.error ? ' error' : ''}`}>
              <div dir="auto" className="bubble-text">
                {m.error ? `${t('assistant.failed')}: ${m.text}` : m.text}
              </div>
              {m.result && (
                <>
                  <div className="bubble-meta">
                    {m.result.fromHistory && <span className="badge info">{t('assistant.fromHistory')}</span>}
                    {m.result.cached && !m.result.fromHistory && <span className="badge info">{t('assistant.cached')}</span>}
                    {m.result.tools?.length > 0 && (
                      <span className={`badge ${m.result.verified ? 'medium' : 'high'}`}>
                        {m.result.verified ? t('assistant.verified') : t('assistant.notVerified')}
                      </span>
                    )}
                    {(m.result.tools ?? []).map((tool, j) => (
                      <span key={j} className="badge info" dir="ltr">{tool.tool}</span>
                    ))}
                    <Feedback id={m.result.id} initial={m.result.feedback} />
                  </div>
                  <Trace result={m.result} />
                </>
              )}
            </div>
          ))}

          {pending && (
            <div className="bubble bot thinking">{t('assistant.working', { s: elapsed })}</div>
          )}
          <div ref={endRef} />
        </div>

        <form className="chat-input" onSubmit={(e) => { e.preventDefault(); submit() }}>
          <input
            dir="auto"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={t('assistant.placeholder')}
            maxLength={500}
            disabled={Boolean(pending)}
            aria-label={t('assistant.placeholder')}
          />
          <button type="submit" className="btn send" disabled={Boolean(pending) || !input.trim()}>
            {t('assistant.send')}
          </button>
        </form>
      </section>

      <p className="muted">{t('assistant.privacy')}</p>
    </div>
  )
}
