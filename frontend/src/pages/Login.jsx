// Login screen: username + password. Language and theme can be switched before logging in.
import { useState } from 'react'
import { useAuth } from '../auth'
import Brand from '../components/Brand'
import { Segmented } from '../components/ui'
import { useSettings } from '../settings'

export default function Login() {
  const { t, lang, setLang, isDark, toggleTheme } = useSettings()
  const { login } = useAuth()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      await login(username, password)
    } catch (err) {
      setError(err.status === 401 ? t('login.wrong') : err.status === 429 ? t('login.locked') : err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap">
      <div className="login-tools">
        <button type="button" className="btn" onClick={toggleTheme}>
          {isDark ? t('header.light') : t('header.dark')}
        </button>
        <Segmented tone="pink" label={t('header.language')} value={lang} onChange={setLang}
                   options={[{ value: 'en', label: 'EN' }, { value: 'ar', label: 'عربي' }]} />
      </div>

      <form className="card login-card" onSubmit={submit}>
        <Brand />
        <h1>{t('login.title')}</h1>
        <p className="muted">{t('login.subtitle')}</p>

        <label className="field">
          <span>{t('login.username')}</span>
          <input value={username} onChange={(e) => setUsername(e.target.value)}
                 autoComplete="username" autoFocus required dir="ltr" />
        </label>
        <label className="field">
          <span>{t('login.password')}</span>
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                 autoComplete="current-password" required dir="ltr" />
        </label>

        {error && <p className="login-error" role="alert">{error}</p>}

        <button type="submit" className="btn send login-btn" disabled={busy || !username || !password}>
          {busy ? t('common.loading') : t('login.submit')}
        </button>
        <p className="muted small">{t('login.roles')}</p>
      </form>
    </div>
  )
}
