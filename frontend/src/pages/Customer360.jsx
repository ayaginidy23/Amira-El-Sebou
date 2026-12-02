// Customer 360: one customer's KPIs, RFM scores, segment persona, open debt and invoices.
import { Link, useParams } from 'react-router-dom'
import { Card, DataTable, ErrorBox, KpiCard, Loading } from '../components/ui'
import { humanize, pickText } from '../charts'
import { date, money, moneyParts, num } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

// Invoice columns to show, in this order, if the table has them
const INVOICE_COLUMNS = [
  'invoice_number', 'invoice_date', 'total_amount', 'paid_amount', 'remaining_amount',
  'status', 'payment_status', 'days_outstanding',
]
const MONEY = new Set(['total_amount', 'paid_amount', 'remaining_amount'])

export default function Customer360() {
  const { key } = useParams()
  const { t, lang } = useSettings()
  const { data, loading, error } = useApi(`/api/customers/${key}`)

  if (loading) return <div className="page"><Loading /></div>
  if (error) return <div className="page"><ErrorBox error={error} /></div>

  const p = data.profile
  const seg = data.segment?.[0]
  const revenue = moneyParts(p.revenue, lang)
  const aov = moneyParts(p.avg_order_value, lang)
  const outstanding = moneyParts(p.outstanding, lang)
  const persona = pickText(seg, 'persona', lang)
  const action = pickText(seg, 'recommended_action', lang)
  const segLabel = lang === 'ar' && p.segment_ar ? p.segment_ar : t(`segment.${p.segment}`)

  const available = data.invoices?.length ? Object.keys(data.invoices[0]) : []
  const invoiceColumns = INVOICE_COLUMNS.filter((c) => available.includes(c)).map((c) => ({
    key: c,
    label: t(`c360.col.${c}`) === `c360.col.${c}` ? humanize(c) : t(`c360.col.${c}`),
    format: MONEY.has(c) ? (v) => money(v, lang) : c.endsWith('_date') ? date : undefined,
  }))

  return (
    <div className="page">
      <Link to="/customers" className="back-link">← {t('c360.back')}</Link>
      <div className="page-head">
        <div>
          <h1>{t('pages.customer360')} #{p.customer_key}</h1>
          <p className="muted">
            {segLabel}
            {p.is_key_account && <> · <span className="badge high">{t('customers.keyAccount')}</span></>}
          </p>
        </div>
      </div>

      <div className="grid-3">
        <KpiCard tone="blue" label={t('customers.revenue')} value={revenue.value} unit={revenue.unit} />
        <KpiCard label={t('customers.orders')} value={num(p.orders)}
                 sub={t('c360.firstLast', { first: date(p.first_order_date), last: date(p.last_order_date) })} />
        <KpiCard label={t('c360.aov')} value={aov.value} unit={aov.unit} />
        <KpiCard tone="pink" label={t('customers.outstanding')} value={outstanding.value} unit={outstanding.unit} />
        <KpiCard label={t('customers.recency')} value={num(p.recency_days)} unit={t('customers.days')} />
        <KpiCard label="RFM" value={p.rfm_code ?? '—'}
                 sub={t('c360.rfmScores', { r: p.r_score ?? '—', f: p.f_score ?? '—', m: p.m_score ?? '—' })} />
      </div>

      {seg && (
        <Card title={t('customers.aiPersona')}>
          <p dir={persona.isArabic ? 'rtl' : 'ltr'}><strong>{persona.text}</strong></p>
          <p dir={action.isArabic ? 'rtl' : 'ltr'}><strong>{t('customers.action')}: </strong>{action.text}</p>
        </Card>
      )}

      <Card title={t('c360.invoices')}>
        <DataTable rows={data.invoices} columns={invoiceColumns} />
      </Card>
    </div>
  )
}
