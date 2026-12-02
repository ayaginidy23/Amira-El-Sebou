// App 1 - Executive overview: AI brief, six big KPIs, daily revenue,
// revenue drivers (root cause), latest alerts and the data quality score.
import { useMemo, useState } from 'react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { Card, ErrorBox, KpiCard, Loading, Segmented, Severity } from '../components/ui'
import { date, formatMetric, money, moneyParts, num, pct, shortDate } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

// The six tiles, in order. 'forecast' comes from /api/forecast, the rest from executive KPIs.
const TILES = [
  { metric: 'revenue', tone: 'blue' },
  { metric: 'net_profit_estimate', tone: 'pink', note: 'overview.profitNote' },
  { metric: 'forecast', tone: 'plain' },
  { metric: 'collection_rate_pct', tone: 'plain' },
  { metric: 'active_customers', tone: 'plain' },
  { metric: 'cancellation_rate_pct', tone: 'pink', badWhenUp: true },
]

// Chart colors per theme (SVG attributes cannot always read CSS variables)
function chartColors(isDark) {
  return isDark
    ? { stroke: '#F7C6D9', fill: '#F7C6D9', up: '#A9D9F5', down: '#F7A8C4',
        grid: '#2C3A5E', axis: '#A7B3CC', tipBg: '#1B2540', tipText: '#E8EDF7' }
    : { stroke: '#B03A6C', fill: '#F7C6D9', up: '#1E5A8C', down: '#B03A6C',
        grid: '#E4ECF5', axis: '#56627A', tipBg: '#FFFFFF', tipText: '#1F2A44' }
}

const humanize = (s) => String(s ?? '').replace(/_/g, ' ')

/** Pick the English or Arabic version of a text field, with a fallback. */
function pickText(row, base, lang) {
  if (!row) return { text: '', isArabic: false }
  const en = row[`${base}_en`] ?? (base === 'title' ? row.title : null)
  const ar = row[`${base}_ar`]
  if (lang === 'en' && en) return { text: en, isArabic: false }
  return { text: ar ?? en ?? '', isArabic: Boolean(ar) }
}

export default function Overview() {
  const { t, lang, isDark } = useSettings()
  const [range, setRange] = useState('7')
  const exec = useApi('/api/executive')
  const fc = useApi('/api/forecast')
  // Tiles for the chosen period (semantic layer). 'all' = whole history, no comparison.
  const tiles = useApi(range === 'all' ? '/api/overview_kpis' : `/api/overview_kpis?days=${range}`)
  const [dimension, setDimension] = useState('product_category')
  const [briefOpen, setBriefOpen] = useState(false)
  const [allAlerts, setAllAlerts] = useState(false)
  const colors = chartColors(isDark)

  const data = exec.data
  const period = tiles.data?.period
  const kpiByMetric = tiles.data?.kpis ?? {}
  const forecastKpi = useMemo(() => {
    const list = fc.data?.kpis ?? []
    return list.find((k) => k.series === 'revenue') ?? list[0]
  }, [fc.data])

  const daily = useMemo(() => {
    const all = data?.daily ?? []
    return range === 'all' ? all : all.slice(-Number(range))
  }, [data, range])

  const dimensions = useMemo(
    () => [...new Set((data?.root_cause ?? []).map((r) => r.dimension))],
    [data],
  )
  const drivers = useMemo(
    () => (data?.root_cause ?? [])
      .filter((r) => r.dimension === dimension)
      .sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta))
      .slice(0, 6)
      .map((r) => ({
        ...r,
        name: r.dimension === 'sales_person_id' ? `#${r.value}` : humanize(r.value),
      })),
    [data, dimension],
  )

  if (exec.loading) return <div className="page"><Loading /></div>
  if (exec.error) return <div className="page"><ErrorBox error={exec.error} /></div>

  const brief = data.brief ?? {}
  const headline = pickText(brief, 'headline', lang)
  const summary = pickText(brief, 'summary', lang)
  const actions = lang === 'en' && brief.actions_en?.length ? brief.actions_en : brief.actions ?? []
  const actionsArabic = !(lang === 'en' && brief.actions_en?.length)
  const englishMissing = lang === 'en' && !brief.headline_en

  const dq = data.data_quality ?? []
  const overallDq = dq[0]?.overall_score
  const alerts = allAlerts ? data.alerts : data.alerts.slice(0, 6)
  const tooltipStyle = {
    background: colors.tipBg, color: colors.tipText,
    border: `1px solid ${colors.grid}`, borderRadius: 12,
  }

  /** Build the props of one KPI tile */
  function tileProps(tile) {
    if (tile.metric === 'forecast') {
      const parts = moneyParts(forecastKpi?.next_7_days_forecast, lang)
      return {
        label: t('overview.forecastLabel'),
        value: parts.value,
        unit: parts.unit,
        change: forecastKpi?.next_7_days_change_pct ?? null,
        // The forecast is about the future, so it does not follow the period buttons
        sub: forecastKpi
          ? t('overview.forecastSub', {
              model: humanize(forecastKpi.winner_model),
              wape: pct(forecastKpi.wape_pct, 0),
            })
          : null,
      }
    }
    const k = kpiByMetric[tile.metric]
    const { value, unit } = tiles.loading
      ? { value: '…', unit: '' }
      : formatMetric(tile.metric, k?.current, lang)
    const notes = [
      period?.days ? t('overview.vsPrevious', { days: period.days }) : null,
      tile.note ? t(tile.note) : null,
    ].filter(Boolean)
    return {
      label: t(`kpi.${tile.metric}`),
      value,
      unit,
      change: k?.change_pct ?? null,
      badWhenUp: tile.badWhenUp,
      sub: notes.join(' · ') || null,
    }
  }

  return (
    <div className="page">
      {/* ---------- Title (small) + chart range ---------- */}
      <div className="page-head">
        <div>
          <h1>{t('pages.overview')}</h1>
          {period && (
            <p className="muted">
              {period.start
                ? t('overview.periodRange', { start: date(period.start), end: date(period.end) })
                : t('overview.periodAll', { end: date(period.end) })}
            </p>
          )}
        </div>
        <Segmented
          label={t('overview.period')}
          value={range}
          onChange={setRange}
          options={[
            { value: '7', label: t('overview.range7') },
            { value: '28', label: t('overview.range28') },
            { value: 'all', label: t('overview.rangeAll') },
          ]}
        />
      </div>

      {/* ---------- AI brief: one line, details on demand ---------- */}
      <section className="brief" aria-label={t('overview.aiBrief')}>
        <span className="brief-tag">{t('overview.aiBrief')}</span>
        <div className="brief-body">
          <p className="brief-headline" dir={headline.isArabic ? 'rtl' : 'ltr'}>{headline.text}</p>
          {englishMissing && <p className="muted">{t('overview.arabicOnly')}</p>}
          {briefOpen && (
            <div className="brief-details">
              <p dir={summary.isArabic ? 'rtl' : 'ltr'}>{summary.text}</p>
              {actions.length > 0 && (
                <>
                  <strong>{t('overview.actions')}</strong>
                  <ol dir={actionsArabic ? 'rtl' : 'ltr'}>
                    {actions.map((a, i) => <li key={i}>{a}</li>)}
                  </ol>
                </>
              )}
            </div>
          )}
        </div>
        <button type="button" className="link-btn" onClick={() => setBriefOpen((x) => !x)}
                aria-expanded={briefOpen}>
          {briefOpen ? t('overview.hideDetails') : t('overview.showDetails')}
        </button>
      </section>

      {/* ---------- Six big KPI tiles (follow the period) ---------- */}
      {tiles.error && <ErrorBox error={tiles.error} />}
      <div className="grid-3">
        {TILES.map((tile) => (
          <KpiCard key={tile.metric} tone={tile.tone} {...tileProps(tile)} />
        ))}
      </div>

      {/* ---------- Daily revenue + revenue drivers ---------- */}
      <div className="grid-main">
        <Card title={t('overview.dailyRevenue')}>
          <div className="chart-box" dir="ltr">
            <ResponsiveContainer>
              <AreaChart data={daily} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <defs>
                  <linearGradient id="revFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={colors.fill} stopOpacity={0.7} />
                    <stop offset="100%" stopColor={colors.fill} stopOpacity={0.05} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke={colors.grid} vertical={false} />
                <XAxis dataKey="date_day" tickFormatter={shortDate} stroke={colors.axis}
                       tick={{ fontSize: 12 }} minTickGap={24} />
                <YAxis stroke={colors.axis} tick={{ fontSize: 12 }} width={70}
                       tickFormatter={(v) => num(v)} />
                <Tooltip contentStyle={tooltipStyle}
                         labelFormatter={(d) => date(d)}
                         formatter={(v) => [money(v, lang), t('kpi.revenue')]} />
                <Area type="monotone" dataKey="revenue" stroke={colors.stroke}
                      strokeWidth={2} fill="url(#revFill)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card
          title={`${t('overview.drivers')} · ${t('overview.thisWeek')}`}
          actions={
            <select value={dimension} onChange={(e) => setDimension(e.target.value)}
                    aria-label={t('overview.driversBy')}>
              {dimensions.map((d) => (
                <option key={d} value={d}>{t(`dimension.${d}`)}</option>
              ))}
            </select>
          }
        >
          <p className="muted">{t('overview.driversHint')}</p>
          <div className="chart-box" dir="ltr">
            <ResponsiveContainer>
              <BarChart data={drivers} layout="vertical" margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={colors.grid} horizontal={false} />
                <XAxis type="number" stroke={colors.axis} tick={{ fontSize: 11 }}
                       tickFormatter={(v) => num(v)} />
                <YAxis type="category" dataKey="name" stroke={colors.axis}
                       tick={{ fontSize: 12 }} width={110} />
                <ReferenceLine x={0} stroke={colors.axis} />
                <Tooltip contentStyle={tooltipStyle}
                         formatter={(v, _n, item) => [
                           `${money(v, lang)} (${pct(item.payload.share_of_change_pct, 0)})`,
                           t('overview.change'),
                         ]} />
                <Bar dataKey="delta" radius={6}>
                  {drivers.map((d, i) => (
                    <Cell key={i} fill={d.delta >= 0 ? colors.up : colors.down} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>

      {/* ---------- Alerts + data quality ---------- */}
      <div className="grid-main">
        <Card
          title={t('overview.alerts')}
          actions={
            data.alerts.length > 6 && (
              <button type="button" className="link-btn" onClick={() => setAllAlerts((x) => !x)}>
                {allAlerts ? t('overview.showLess') : t('common.viewAll')}
              </button>
            )
          }
        >
          {alerts.length === 0 ? (
            <p className="muted">{t('overview.noAlerts')}</p>
          ) : (
            <ul className="alert-list">
              {alerts.map((a, i) => {
                const title = pickText(a, 'title', lang)
                return (
                  <li key={i}>
                    <Severity level={a.severity} />
                    <div>
                      <div dir={title.isArabic ? 'rtl' : 'ltr'}>{title.text}</div>
                      <span className="chip">{t(`source.${a.source}`)}</span>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </Card>

        <Card title={t('overview.dataQuality')}>
          <div className="big-score">{pct(overallDq, 0)}</div>
          <p className="muted">{t('overview.dataQualityHint')}</p>
          {dq.map((c) => (
            <div className="dq-row" key={c.component}>
              <span>{lang === 'ar' && c.label_ar ? c.label_ar : humanize(c.component)}</span>
              <div className="meter" role="img" aria-label={pct(c.score, 0)}>
                <span style={{ width: `${Math.max(0, Math.min(100, c.score ?? 0))}%` }} />
              </div>
              <span>{pct(c.score, 0)}</span>
            </div>
          ))}
        </Card>
      </div>
    </div>
  )
}
