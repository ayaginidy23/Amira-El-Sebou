// Logo + project name, used by the header and the login page.
// Logo: put your image at frontend/public/logo.png (any square image).
// If the file is missing, the initials below are shown instead.
// Name: the 'app.name' key in i18n.js (one value per language).
import { useState } from 'react'
import { useSettings } from '../settings'

const LOGO_SRC = '/logo.jpg'
const FALLBACK = 'P4'

export default function Brand() {
  const { t } = useSettings()
  const [logoOk, setLogoOk] = useState(true)
  return (
    <div className="brand">
      {logoOk ? (
        <img className="brand-logo" src={LOGO_SRC} alt="" onError={() => setLogoOk(false)} />
      ) : (
        <div className="brand-mark" aria-hidden="true">{FALLBACK}</div>
      )}
      <span>{t('app.name')}</span>
    </div>
  )
}
