// App 4 - Treasury & reconciliation.
// The payment-method filter drives the four cash KPIs and the cash chart.
// Receivables (who owes us) are per invoice, not per method, so they are labeled "all methods".
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Bar, BarChart, CartesianGrid, Cell, ComposedChart, Line, ReferenceLine, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from 'recharts'
import { AlertList, Card, DataTable, ErrorBox, KpiCard, Loading, Segmented } from '../components/ui'
import { chartColors, humanize, pickText, tooltipStyle } from '../charts'
import { date, money, moneyParts, num, pct, shortDate } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

const AGING_ORDER = ['0-7 days', '8-14 days', '15-30 days', '31+ days']
const STATUS_BADGE = { compliant: 'info', not_applicable: 'info', violation: 'high' }
const ALL = '__all__' // our own "all methods" value, so it never clashes with a method named "all"

export default function Treasury() {
  const { t, lang, isDark } = useSettings()
  const navigate = useNavigate()
  const { data, loading, error } = useApi('/api/treasury')
  const [method, setMethod] = useState(ALL)
  const c = chartColors(isDark)

  const rawCash = data?.daily_cash ?? []
  // The data may already contain total rows named "all": use them for "all methods", never add them twice
  const hasTotalRows = rawCash.some((r) => r.payment_method === 'all')
  const methods = useMemo(
    () => [...new Set(rawCash.map((r) => r.payment_method).filter((m) => m && m !== 'all'))],
    [rawCash],
  )

  // One row per day for the chosen method + running balance
  const cash = useMemo(() => {
    const keep = (r) => (method === ALL
      ? (hasTotalRows ? r.payment_method === 'all' : r.payment_method !== 'all')
      : r.payment_method === method)
    const byDay = new Map()
    for (const r of rawCash.filter(keep)) {
      const d = String(r.movement_date).slice(0, 10)
      const row = byDay.get(d) ?? { date: d, cash_in: 0, cash_out: 0, net: 0 }
      row.cash_in += r.cash_in ?? 0
      row.cash_out -= Math.abs(r.cash_out ?? 0) // drawn below zero
      row.net += r.net ?? 0
      byDay.set(d, row)
    }
    let running = 0
    return [...byDay.values()]
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((r) => ({ ...r, balance: (running += r.net) }))
  }, [rawCash, method, hasTotalRows])

  // Cash KPIs computed from the chart rows, so they follow the method filter
  const cashKpis = useMemo(() => ({
    in: cash.reduce((s, r) => s + r.cash_in, 0),
    out: cash.reduce((s, r) => s - r.cash_out, 0),
    net: cash.reduce((s, r) => s + r.net, 0),
    lowest: cash.length ? Math.min(...cash.map((r) => r.balance)) : null,
  }), [cash])

  const aging = useMemo(
    () => [...(data?.aging ?? [])].sort((a, b) => AGING_ORDER.indexOf(a.bucket) - AGING_ORDER.indexOf(b.bucket)),
    [data],
  )

  if (loading) return <div className="page"><Loading /></div>
  if (error) return <div className="page"><ErrorBox error={error} /></div>

  const k = data.kpis[0] ?? {}
  const tip = tooltipStyle(c)
  const methodLabel = (m) => {
    const key = `treasury.methods.${m}`
    return t(key) === key ? humanize(m) : t(key)
  }
  const chosen = method === ALL ? t('treasury.allMethods') : methodLabel(method)
  const mp = (v) => moneyParts(v, lang)

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{t('pages.treasury')}</h1>
          <p className="muted">{t('treasury.subtitle')}</p>
        </div>
        <Segmented
          label={t('treasury.method')}
          value={method}
          onChange={setMethod}
          options={[{ value: ALL, label: t('treasury.allMethods') }, ...methods.map((m) => ({ value: m, label: methodLabel(m) }))]}
        />
      </div>

      {/* ---------- KPIs: 4 follow the method, 2 are about invoices ---------- */}
      <div className="grid-3">
        <KpiCard tone="blue" label={t('treasury.cashIn')} {...mp(cashKpis.in)} sub={chosen} />
        <KpiCard tone="pink" label={t('treasury.cashOut')} {...mp(cashKpis.out)} sub={chosen} />
        <KpiCard label={t('treasury.netCash')} {...mp(cashKpis.net)} sub={chosen} />
        <KpiCard label={t('treasury.lowest')} {...mp(cashKpis.lowest)} sub={t('treasury.lowestNote')} />
        <KpiCard label={t('treasury.receivables')} {...mp(k.receivables_total)}
                 sub={t('treasury.receivablesNote', { pct: pct(k.reconciled_pct, 0) })} />
        <KpiCard tone="pink" label={t('treasury.overdue')} {...mp(k.receivables_31_plus)} sub={t('treasury.overdueNote')} />
      </div>

      {/* ---------- Cash flow ---------- */}
      <Card title={`${t('treasury.cashFlow')} · ${chosen}`}>
        <div className="legend">
          <span><i style={{ background: c.blue }} />{t('treasury.cashIn')}</span>
          <span><i style={{ background: c.pink }} />{t('treasury.cashOut')}</span>
          <span><i style={{ background: c.total }} />{t('treasury.balance')}</span>
        </div>
        <div className="chart-box tall" dir="ltr">
          <ResponsiveContainer>
            <ComposedChart data={cash} stackOffset="sign" margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={c.grid} vertical={false} />
              <XAxis dataKey="date" tickFormatter={shortDate} stroke={c.axis} tick={{ fontSize: 11 }} minTickGap={24} />
              <YAxis stroke={c.axis} tick={{ fontSize: 11 }} width={80} tickFormatter={num} />
              <ReferenceLine y={0} stroke={c.axis} />
              <Tooltip contentStyle={tip} labelFormatter={date}
                       formatter={(v, name) => [money(Math.abs(v), lang), t(`treasury.${name}`)]} />
              <Bar dataKey="cash_in" name="cashIn" stackId="c" fill={c.blue} />
              <Bar dataKey="cash_out" name="cashOut" stackId="c" fill={c.pink} />
              <Line dataKey="balance" name="balance" stroke={c.total} strokeWidth={2} dot={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </Card>

      {/* ---------- Aging + reconciliation status ---------- */}
      <div className="grid-2">
        <Card title={t('treasury.aging')}>
          <p className="muted">{t('treasury.agingHint')}</p>
          <div className="chart-box small" dir="ltr">
            <ResponsiveContainer>
              <BarChart data={aging} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={c.grid} vertical={false} />
                <XAxis dataKey="bucket" stroke={c.axis} tick={{ fontSize: 12 }} />
                <YAxis stroke={c.axis} tick={{ fontSize: 11 }} width={80} tickFormatter={num} />
                <Tooltip contentStyle={tip}
                         formatter={(v, _n, item) => [
                           `${money(v, lang)} · ${num(item.payload.invoices)} ${t('treasury.invoicesWord')}`,
                           t('treasury.outstanding'),
                         ]} />
                <Bar dataKey="outstanding" radius={6}>
                  {aging.map((a, i) => <Cell key={i} fill={a.bucket === '31+ days' ? c.pink : c.blue} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card title={t('treasury.status')}>
          <p className="muted">{t('treasury.statusHint', { pct: pct(k.reconciled_pct, 0) })}</p>
          <DataTable
            rows={data.status_counts}
            columns={[
              { key: 'reconciliation_status', label: t('treasury.statusCol'), format: humanize },
              { key: 'invoices', label: t('treasury.invoicesCol'), format: num },
              {
                key: 'explanation_ar', label: t('treasury.meaning'), text: true,
                format: (_v, r) => pickText(r, 'explanation', lang).text,
              },
            ]}
          />
        </Card>
      </div>

      {/* ---------- Open invoices + top debtors ---------- */}
      <div className="grid-2">
        <Card title={t('treasury.openInvoices')}>
          <DataTable
            rows={data.open_invoices}
            columns={[
              { key: 'invoice_number', label: t('treasury.invoice') },
              { key: 'invoice_date', label: t('treasury.date'), format: date },
              { key: 'remaining_amount', label: t('treasury.remaining'), format: (v) => money(v, lang) },
              { key: 'days_outstanding', label: t('treasury.daysOpen'), format: num },
            ]}
          />
        </Card>
        <Card title={t('treasury.debtors')}>
          <p className="muted">{t('treasury.debtorsHint')}</p>
          <DataTable
            rows={data.top_debtors}
            onRowClick={(r) => navigate(`/customers/${r.customer_key}`)}
            columns={[
              { key: 'customer_key', label: t('customers.customer'), format: (v) => `#${v}` },
              { key: 'outstanding', label: t('treasury.outstanding'), format: (v) => money(v, lang) },
              { key: 'oldest_days', label: t('treasury.oldest'), format: num },
            ]}
          />
        </Card>
      </div>

      {/* ---------- Compliance + alerts ---------- */}
      <div className="grid-2">
        <Card title={t('treasury.compliance')}>
          <p className="muted">{t('treasury.complianceHint', { n: num(k.rule_violations) })}</p>
          <DataTable
            rows={data.compliance}
            columns={[
              { key: 'rule', label: t('treasury.rule'), format: humanize },
              {
                key: 'status', label: t('treasury.statusCol'),
                format: (v) => <span className={`badge ${STATUS_BADGE[v] ?? 'info'}`}>{t(`treasury.compliance_${v}`)}</span>,
              },
              { key: 'affected', label: t('treasury.affected'), format: num },
            ]}
          />
        </Card>
        <Card title={t('treasury.alerts')}>
          <AlertList alerts={data.alerts} pick={(a) => pickText(a, 'title', lang)} />
        </Card>
      </div>
    </div>
  )
}
