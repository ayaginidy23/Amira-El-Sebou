// Temporary page shown until each real page is built.
import { Card } from '../components/ui'
import { useSettings } from '../settings'

export default function Placeholder({ titleKey }) {
  const { t } = useSettings()
  return (
    <div className="page">
      <div className="page-head"><h1>{t(titleKey)}</h1></div>
      <Card><p className="muted">{t('common.underConstruction')}</p></Card>
    </div>
  )
}
