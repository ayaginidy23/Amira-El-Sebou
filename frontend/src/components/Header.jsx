// Top bar: brand, the pages this user's role may open, theme, language, user + logout.
import { NavLink } from 'react-router-dom'
import { useAuth } from '../auth'
import { useSettings } from '../settings'
import Brand from './Brand'
import { Segmented } from './ui'

// minimum role for each page (the backend enforces the same rules)
export const NAV = [
  { to: '/', key: 'overview', end: true, role: 'viewer' },
  { to: '/pricing', key: 'pricing', role: 'viewer' },
  { to: '/customers', key: 'customers', role: 'manager' },
  { to: '/treasury', key: 'treasury', role: 'viewer' },
  { to: '/forecast', key: 'forecast', role: 'viewer' },
  { to: '/assistant', key: 'assistant', role: 'manager' },
  { to: '/admin', key: 'admin', role: 'admin' },
]

function SunIcon() {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
    </svg>
  )
}

function MoonIcon() {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
      <path d="M20 14.5A8 8 0 019.5 4 8 8 0 1020 14.5z" />
    </svg>
  )
}

export default function Header() {
  const { t, lang, setLang, isDark, toggleTheme } = useSettings()
  const { user, can, logout } = useAuth()

  return (
    <header className="header">
      <Brand />

      <nav className="nav" aria-label={t('header.mainNav')}>
        {NAV.filter((item) => can(item.role)).map((item) => (
          <NavLink key={item.to} to={item.to} end={item.end}
                   className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
            {t(`nav.${item.key}`)}
          </NavLink>
        ))}
      </nav>

      <div className="header-tools">
        <button type="button" className="btn" onClick={toggleTheme} aria-label={t('header.toggleTheme')}>
          {isDark ? <SunIcon /> : <MoonIcon />}
          {isDark ? t('header.light') : t('header.dark')}
        </button>

        <Segmented
          tone="pink"
          label={t('header.language')}
          value={lang}
          onChange={setLang}
          options={[{ value: 'en', label: 'EN' }, { value: 'ar', label: 'عربي' }]}
        />

        <div className="user-chip" title={user?.username}>
          <span className="avatar" aria-hidden="true">{(user?.display_name || user?.username || '?').slice(0, 1).toUpperCase()}</span>
          <span className="user-text">
            <strong>{user?.display_name || user?.username}</strong>
            <small>{t(`roles.${user?.role}`)}</small>
          </span>
          <button type="button" className="btn" onClick={logout}>{t('header.logout')}</button>
        </div>
      </div>
    </header>
  )
}
