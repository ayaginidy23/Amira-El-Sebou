// App 3 - Customers & retention.
// The 8 detailed segments are grouped into 4 simple groups. The group filter
// (buttons or donut) drives the KPIs, the "what to do" list and the customer table.
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { Card, DataTable, ErrorBox, KpiCard, Loading, Segmented } from '../components/ui'
import { chartColors, pickText, tooltipStyle } from '../charts'
import { date, money, moneyParts, num, pct } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

// 8 segments from customers.py -> 4 groups a manager can act on
const GROUPS = [
  { key: 'key', segments: ['key_account'] },
  { key: 'active', segments: ['loyal_active', 'new_high_value', 'new'] },
  { key: 'risk', segments: ['loyal_at_risk', 'one_time_cooling'] },
  { key: 'lost', segments: ['lost_high_value', 'lost'] },
]
const groupOf = (segment) => GROUPS.find((g) => g.segments.includes(segment))?.key

export default function Customers() {
  const { t, lang, isDark } = useSettings()
  const navigate = useNavigate()
  const { data, loading, error } = useApi('/api/customers')
  const [group, setGroup] = useState('all')
  const c = chartColors(isDark)
  const groupColor = { key: c.total, active: c.blue, risk: c.pink, lost: c.axis }

  // Totals per group, built from the segment rows
  const groups = useMemo(() => {
    const segs = data?.segments ?? []
    return GROUPS.map((g) => {
      const rows = segs.filter((s) => g.segments.includes(s.segment))
      const customers = rows.reduce((s, r) => s + (r.customers ?? 0), 0)
      const weighted = (k) => (customers
        ? rows.reduce((s, r) => s + (r[k] ?? 0) * (r.customers ?? 0), 0) / customers
        : null)
      return {
        key: g.key,
        name: t(`customers.groups.${g.key}`),
        rows,
        customers,
        share: rows.reduce((s, r) => s + (r.share_pct ?? 0), 0),
        revenueShare: rows.reduce((s, r) => s + (r.revenue_share_pct ?? 0), 0),
        revenuePer: customers ? rows.reduce((s, r) => s + (r.total_revenue ?? 0), 0) / customers : null,
        ordersPer: weighted('avg_orders'),
        recency: weighted('avg_recency_days'),
      }
    }).filter((g) => g.customers > 0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, lang])
  const selected = groups.find((g) => g.key === group)

  const customers = useMemo(
    () => (data?.top_customers ?? []).filter((r) => group === 'all' || groupOf(r.segment) === group),
    [data, group],
  )

  if (loading) return <div className="page"><Loading /></div>
  if (error) return <div className="page"><ErrorBox error={error} /></div>

  const k = data.kpis[0] ?? {}
  const tip = tooltipStyle(c)
  const segName = (s) => (lang === 'ar' && s.segment_ar ? s.segment_ar : t(`segment.${s.segment}`))

  // KPI tiles: whole base when "all", the chosen group otherwise
  const tiles = selected
    ? [
        { tone: 'blue', label: t('customers.customers'), value: num(selected.customers), sub: selected.name },
        { tone: 'pink', label: t('customers.revenueShare'), value: pct(selected.revenueShare, 0), sub: t('customers.revenueShareNote') },
        { label: t('customers.share'), value: pct(selected.share, 0), sub: t('customers.shareNote') },
        { label: t('customers.avgRevenue'), ...moneyParts(selected.revenuePer, lang) },
        { label: t('customers.avgOrders'), value: selected.ordersPer?.toFixed(1) ?? '—' },
        { label: t('customers.recency'), value: num(selected.recency), unit: t('customers.days') },
      ]
    : [
        { tone: 'blue', label: t('customers.realCustomers'), value: num(k.real_customers), sub: t('customers.realNote') },
        { tone: 'pink', label: t('customers.repeatRate'), value: pct(k.repeat_rate_pct), sub: t('customers.repeatNote') },
        { label: t('customers.avgRevenue'), ...moneyParts(k.avg_revenue_per_customer, lang) },
        { label: t('customers.avgOrders'), value: k.avg_orders_per_customer?.toFixed(2) ?? '—' },
        { label: t('customers.keyAccounts'), value: num(k.key_accounts) },
        { label: t('customers.daysToSecond'), value: num(k.median_days_to_second_order), unit: t('customers.days'), sub: t('customers.daysToSecondNote') },
      ]

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{t('pages.customers')}</h1>
          {k.as_of_date && <p className="muted">{t('customers.asOf', { date: date(k.as_of_date) })}</p>}
        </div>
        <Segmented
          label={t('customers.group')}
          value={group}
          onChange={setGroup}
          options={[{ value: 'all', label: t('customers.all') }, ...groups.map((g) => ({ value: g.key, label: g.name }))]}
        />
      </div>

      {/* ---------- KPIs (follow the group) ---------- */}
      <div className="grid-3">
        {tiles.map((tile) => <KpiCard key={tile.label} {...tile} />)}
      </div>

      {/* ---------- Groups donut + what to do ---------- */}
      <div className="grid-2">
        <Card title={t('customers.mix')}>
          <p className="muted">{t('customers.mixHint')}</p>
          <div className="chart-box" dir="ltr">
            <ResponsiveContainer>
              <PieChart>
                <Pie data={groups} dataKey="customers" nameKey="name" innerRadius="55%" outerRadius="85%"
                     paddingAngle={2} cursor="pointer"
                     onClick={(entry) => {
                       const picked = entry?.key ?? entry?.payload?.key
                       setGroup(picked === group ? 'all' : picked)
                     }}>
                  {groups.map((g) => (
                    <Cell key={g.key} fill={groupColor[g.key]}
                          opacity={group === 'all' || group === g.key ? 1 : 0.3} />
                  ))}
                </Pie>
                <Tooltip contentStyle={tip}
                         formatter={(v, name, item) => [`${num(v)} (${pct(item.payload.share, 0)})`, name]} />
              </PieChart>
            </ResponsiveContainer>
          </div>
          <div className="legend">
            {groups.map((g) => (
              <span key={g.key}><i style={{ background: groupColor[g.key] }} />{g.name}</span>
            ))}
          </div>
        </Card>

        <Card title={selected ? t('customers.whatToDo', { name: selected.name }) : t('customers.whatToDoAll')}>
          {!selected && <p className="muted">{t('customers.pickGroup')}</p>}
          <ul className="alert-list">
            {(selected ? selected.rows : groups.flatMap((g) => g.rows.slice(0, 1))).map((s) => {
              const persona = pickText(s, 'persona', lang)
              const action = pickText(s, 'recommended_action', lang)
              return (
                <li key={s.segment}>
                  <span className="badge info">{num(s.customers)}</span>
                  <div className="persona">
                    <strong>{segName(s)}</strong>
                    {persona.text && <p dir={persona.isArabic ? 'rtl' : 'ltr'}>{persona.text}</p>}
                    {action.text && (
                      <p dir={action.isArabic ? 'rtl' : 'ltr'}>
                        <strong>{t('customers.action')}: </strong>{action.text}
                      </p>
                    )}
                  </div>
                </li>
              )
            })}
          </ul>
        </Card>
      </div>

      {/* ---------- Customer list -> Customer 360 ---------- */}
      <Card title={selected ? `${t('customers.list')} · ${selected.name}` : t('customers.list')}>
        <p className="muted">{t('customers.listHint')}</p>
        <DataTable
          rows={customers}
          onRowClick={(r) => navigate(`/customers/${r.customer_key}`)}
          columns={[
            { key: 'customer_key', label: t('customers.customer'), format: (v) => `#${v}` },
            { key: 'segment', label: t('customers.segment'), format: (_v, r) => segName(r) },
            { key: 'orders', label: t('customers.orders'), format: num },
            { key: 'revenue', label: t('customers.revenue'), format: (v) => money(v, lang) },
            { key: 'outstanding', label: t('customers.outstanding'), format: (v) => money(v, lang) },
            { key: 'recency_days', label: t('customers.recency'), format: num },
          ]}
        />
      </Card>

    </div>
  )
}