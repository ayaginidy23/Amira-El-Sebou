// App 5 - Forecasting & anomalies: series selector, forecast KPIs, actual vs
// forecast with the 80% interval and anomaly days marked, the model tournament
// (backtest leaderboard), anomaly days with AI explanations, unusual invoices
// and unusual expenses.
import { useMemo, useState } from 'react'
import {
  Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Line, ReferenceDot,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { Card, DataTable, ErrorBox, KpiCard, Loading, Segmented } from '../components/ui'
import { chartColors, humanize, pickText, tooltipStyle } from '../charts'
import { date, money, moneyParts, num, pct, shortDate } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

const z = (v) => (v == null ? '—' : Number(v).toFixed(1))

export default function Forecast() {
  const { t, lang, isDark } = useSettings()
  const { data, loading, error } = useApi('/api/forecast')
  const [series, setSeries] = useState(null)
  const c = chartColors(isDark)

  const seriesList = useMemo(() => (data?.kpis ?? []).map((k) => k.series), [data])
  const current = series ?? seriesList[0]
  const isMoney = current === 'revenue'
  const fmt = (v) => (isMoney ? money(v, lang) : num(v))
  const seriesLabel = (s) => {
    const key = `forecast.series.${s}`
    return t(key) === key ? humanize(s) : t(key)
  }

  // Actual + forecast + interval merged by date; the forecast line starts at the last actual point
  const chart = useMemo(() => {
    const rows = (data?.daily ?? []).filter((r) => r.series === current)
    const byDate = new Map()
    for (const r of rows) {
      const d = String(r.date).slice(0, 10)
      const row = byDate.get(d) ?? { date: d }
      if (r.kind === 'actual') row.actual = r.value
      else {
        row.forecast = r.value
        if (r.lower != null && r.upper != null) row.band = [r.lower, r.upper]
      }
      byDate.set(d, row)
    }
    const list = [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date))
    const lastActual = [...list].reverse().find((r) => r.actual != null)
    if (lastActual && lastActual.forecast == null) {
      lastActual.forecast = lastActual.actual
      lastActual.band = [lastActual.actual, lastActual.actual]
    }
    return list
  }, [data, current])

  // Anomaly days drawn on the chart (only meaningful for the revenue series)
  const anomalyDots = useMemo(() => {
    if (!isMoney) return []
    const actualByDate = Object.fromEntries(chart.map((r) => [r.date, r.actual]))
    return (data?.anomaly_days ?? [])
      .map((a) => ({ ...a, d: String(a.date_day).slice(0, 10) }))
      .filter((a) => actualByDate[a.d] != null)
      .map((a) => ({ ...a, y: actualByDate[a.d] }))
  }, [data, chart, isMoney])

  const backtest = useMemo(
    () => (data?.backtest ?? [])
      .filter((b) => b.series === current)
      .sort((a, b) => (a.wape_pct ?? Infinity) - (b.wape_pct ?? Infinity))
      .map((b) => ({ ...b, name: humanize(b.model) })),
    [data, current],
  )

  if (loading) return <div className="page"><Loading /></div>
  if (error) return <div className="page"><ErrorBox error={error} /></div>

  const k = (data.kpis ?? []).find((x) => x.series === current) ?? {}
  const tip = tooltipStyle(c)
  const nextParts = isMoney ? moneyParts(k.next_7_days_forecast, lang) : { value: num(k.next_7_days_forecast), unit: '' }
  const lastParts = isMoney ? moneyParts(k.last_7_days, lang) : { value: num(k.last_7_days), unit: '' }
  const anomalyCount =
    (data.anomaly_days?.length ?? 0) + (data.anomaly_invoices?.length ?? 0) + (data.anomaly_expenses?.length ?? 0)

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{t('pages.forecast')}</h1>
          <p className="muted">{t('forecast.subtitle')}</p>
        </div>
        {seriesList.length > 1 && (
          <Segmented
            label={t('forecast.seriesLabel')}
            value={current}
            onChange={setSeries}
            options={seriesList.map((s) => ({ value: s, label: seriesLabel(s) }))}
          />
        )}
      </div>

      {/* ---------- KPIs ---------- */}
      <div className="grid-3">
        <KpiCard tone="blue" label={t('forecast.next7')} value={nextParts.value} unit={nextParts.unit}
                 change={k.next_7_days_change_pct ?? null}
                 sub={t('forecast.next7Note', { level: pct(k.interval_level_pct, 0) })} />
        <KpiCard label={t('forecast.last7')} value={lastParts.value} unit={lastParts.unit}
                 sub={t('forecast.last7Note')} />
        <KpiCard tone="pink" label={t('forecast.error')} value={pct(k.wape_pct)}
                 sub={t('forecast.errorNote')} />
        <KpiCard label={t('forecast.winner')} value={humanize(k.winner_model)}
                 sub={t('forecast.winnerNote', { n: backtest.length })} />
        <KpiCard label={t('forecast.improvement')} value={pct(k.improvement_vs_baseline_pct)}
                 sub={t('forecast.improvementNote')} />
        <KpiCard tone="pink" label={t('forecast.anomalies')} value={num(anomalyCount)}
                 sub={t('forecast.anomaliesNote')} />
      </div>

      {/* ---------- Actual vs forecast ---------- */}
      <Card title={t('forecast.chart', { series: seriesLabel(current) })}>
        <p className="muted">{t('forecast.chartHint', { level: pct(k.interval_level_pct, 0) })}</p>
        <div className="legend">
          <span><i style={{ background: c.blue }} />{t('forecast.actual')}</span>
          <span><i style={{ background: c.pink }} />{t('forecast.forecastWord')}</span>
          {isMoney && <span><i style={{ background: c.total }} />{t('forecast.anomalyDay')}</span>}
        </div>
        <div className="chart-box tall" dir="ltr">
          <ResponsiveContainer>
            <ComposedChart data={chart} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={c.grid} vertical={false} />
              <XAxis dataKey="date" tickFormatter={shortDate} stroke={c.axis} tick={{ fontSize: 11 }} minTickGap={24} />
              <YAxis stroke={c.axis} tick={{ fontSize: 11 }} width={80} tickFormatter={num} />
              <Tooltip contentStyle={tip} labelFormatter={date}
                       formatter={(v, name) => [
                         Array.isArray(v) ? `${fmt(v[0])} – ${fmt(v[1])}` : fmt(v),
                         t(`forecast.legend.${name}`),
                       ]} />
              <Area dataKey="band" name="band" stroke="none" fill={c.pink} fillOpacity={0.25} />
              <Line dataKey="actual" name="actual" stroke={c.blue} strokeWidth={2} dot={false} />
              <Line dataKey="forecast" name="forecast" stroke={c.pink} strokeWidth={2}
                    strokeDasharray="6 4" dot={false} />
              {anomalyDots.map((a) => (
                <ReferenceDot key={a.d} x={a.d} y={a.y} r={6} fill={c.total} stroke={c.tipBg} strokeWidth={2} />
              ))}
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </Card>

      {/* ---------- Model tournament + anomaly days ---------- */}
      <div className="grid-2">
        <Card title={t('forecast.tournament')}>
          <p className="muted">{t('forecast.tournamentHint')}</p>
          <div className="chart-box" dir="ltr">
            <ResponsiveContainer>
              <BarChart data={backtest} layout="vertical" margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={c.grid} horizontal={false} />
                <XAxis type="number" stroke={c.axis} tick={{ fontSize: 11 }} tickFormatter={(v) => `${v}%`} />
                <YAxis type="category" dataKey="name" stroke={c.axis} tick={{ fontSize: 12 }} width={130} />
                <Tooltip contentStyle={tip} formatter={(v) => [pct(v), 'WAPE']} />
                <Bar dataKey="wape_pct" radius={6}>
                  {backtest.map((b) => (
                    <Cell key={b.model} fill={b.model === k.winner_model ? c.pink : c.blue} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card title={t('forecast.anomalyDays')}>
          <p className="muted">{t('forecast.anomalyDaysHint')}</p>
          {(data.anomaly_days ?? []).length === 0 ? (
            <p className="muted">{t('common.noData')}</p>
          ) : (
            <ul className="alert-list">
              {data.anomaly_days.map((a) => {
                const e = pickText(a, 'explanation', lang)
                return (
                  <li key={a.date_day}>
                    <span className={`badge ${a.robust_z < 0 ? 'high' : 'medium'}`}>z {z(a.robust_z)}</span>
                    <div>
                      <strong>{date(a.date_day)}</strong>
                      <div className="chip">
                        {t('forecast.actualVsExpected', { a: money(a.revenue, lang), e: money(a.expected_revenue, lang) })}
                      </div>
                      <div dir={e.isArabic ? 'rtl' : 'ltr'}>{e.text}</div>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </Card>
      </div>

      {/* ---------- Unusual invoices + expenses ---------- */}
      <div className="grid-main">
        <Card title={t('forecast.unusualInvoices')}>
          <p className="muted">{t('forecast.unusualInvoicesHint')}</p>
          <DataTable
            rows={data.anomaly_invoices}
           
            columns={[
              { key: 'invoice_id', label: '#' },
              { key: 'invoice_date', label: t('treasury.date'), format: date },
              { key: 'total_amount', label: t('treasury.total'), format: (v) => money(v, lang) },
              { key: 'discount_pct', label: t('forecast.discount'), format: (v) => pct(v) },
              { key: 'items_count', label: t('forecast.items'), format: num },
              { key: 'max_abs_z', label: 'z', format: z },
              { key: 'reasons', label: t('forecast.reasons'), format: humanize },
            ]}
          />
        </Card>
        <Card title={t('forecast.unusualExpenses')}>
          <DataTable
            rows={data.anomaly_expenses}
            columns={[
              { key: 'expense_date', label: t('treasury.date'), format: date },
              { key: 'expense_category', label: t('forecast.category'), format: humanize },
              { key: 'expense_amount', label: t('treasury.amount'), format: (v) => money(v, lang) },
              { key: 'robust_z', label: 'z', format: z },
            ]}
          />
        </Card>
      </div>
    </div>
  )
}
