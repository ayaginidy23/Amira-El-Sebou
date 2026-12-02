// Language and theme for the whole app, shared through React context.
// Choices are remembered in the browser (if storage is available).
import { createContext, useContext, useEffect, useMemo, useState } from 'react'
import { dictionaries } from './i18n'

const SettingsContext = createContext(null)

function load(key, fallback) {
  try {
    return localStorage.getItem(key) || fallback
  } catch {
    return fallback
  }
}

function save(key, value) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // storage unavailable: the choice simply is not remembered
  }
}

export function SettingsProvider({ children }) {
  const [lang, setLang] = useState(() => load('lang', 'en'))
  const [theme, setTheme] = useState(() => load('theme', 'light'))

  // Language -> <html lang dir>, so the whole page flips right-to-left / left-to-right
  useEffect(() => {
    const root = document.documentElement
    root.lang = lang
    root.dir = lang === 'ar' ? 'rtl' : 'ltr'
    save('lang', lang)
  }, [lang])

  // Theme -> <html data-theme>, which switches every color variable in styles.css
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    save('theme', theme)
  }, [theme])

  const value = useMemo(() => {
    const dict = dictionaries[lang] ?? dictionaries.en
    // t('nav.pricing') -> text in the current language (the key itself if missing)
    const t = (key, vars = {}) => {
      let text = key.split('.').reduce((obj, k) => obj?.[k], dict) ?? key
      if (typeof text !== 'string') return key
      for (const [k, v] of Object.entries(vars)) text = text.replace(`{${k}}`, v)
      return text
    }
    return {
      lang,
      setLang,
      theme,
      isDark: theme === 'dark',
      toggleTheme: () => setTheme((x) => (x === 'dark' ? 'light' : 'dark')),
      t,
    }
  }, [lang, theme])

  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>
}

export const useSettings = () => useContext(SettingsContext)
