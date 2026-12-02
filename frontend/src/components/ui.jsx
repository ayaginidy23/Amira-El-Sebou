// Reusable building blocks for every page.
import { useEffect, useState } from 'react'
import { useSettings } from '../settings'

export function Card({ title, actions, children, className = '' }) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-head">
          {title && <h3>{title}</h3>}
          {actions}
        </div>
      )}
      {children}
    </section>
  )
}

/**
 * Big KPI tile.
 * tone: 'blue' | 'pink' | 'plain'
 * change: % vs the previous period. null = "no comparison" chip; undefined = no chip at all.
 * badWhenUp: an increase is bad news (e.g. cancellations).
 */
export function KpiCard({ label, value, unit, change, badWhenUp = false, sub, tone = 'plain' }) {
  const { t } = useSettings()
  let chip = null
  if (change !== undefined) {
    let cls = 'neutral'
    let text = t('common.noComparison')
    if (change != null) {
      const up = change > 0
      const arrow = change > 0 ? '▲' : change < 0 ? '▼' : ''
      cls = change === 0 ? 'neutral' : (badWhenUp ? !up : up) ? 'good' : 'bad'
      text = `${arrow} ${Math.abs(change).toFixed(1)}%`
    }
    chip = <span className={`kpi-change ${cls}`}>{text}</span>
  }
  return (
    <div className={`kpi ${tone}`}>
      <div className="kpi-top">
        <span className="kpi-label">{label}</span>
        {chip}
      </div>
      <div className="kpi-value">
        {value} {unit && <span className="kpi-unit">{unit}</span>}
      </div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  )
}

export function Severity({ level }) {
  const { t } = useSettings()
  return <span className={`badge ${level}`}>{t(`severity.${level}`)}</span>
}

/** Pill buttons where one option is selected, e.g. week / month / all */
export function Segmented({ options, value, onChange, label, tone = '' }) {
  return (
    <div className={`segmented ${tone}`} role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value}
                onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

export function Loading() {
  const { t } = useSettings()
  return <div className="state">{t('common.loading')}</div>
}

export function ErrorBox({ error }) {
  const { t } = useSettings()
  return (
    <div className="state error">
      {t('common.error')}: {error}
      <br />
      <small>{t('common.errorHint')}</small>
    </div>
  )
}

/** Page arrows: ‹ 1–5 of 40 ›. The arrows flip in Arabic (CSS). */
export function Pager({ page, pages, total, pageSize, onChange }) {
  const { t } = useSettings()
  if (total <= pageSize) return null
  const from = page * pageSize + 1
  const to = Math.min(total, from + pageSize - 1)
  return (
    <div className="pager">
      <button type="button" className="btn icon-btn" disabled={page === 0}
              onClick={() => onChange(page - 1)} aria-label={t('common.prev')}>
        <span className="flip" aria-hidden="true">‹</span>
      </button>
      <span>{t('common.rangeOf', { from, to, total })}</span>
      <button type="button" className="btn icon-btn" disabled={page >= pages - 1}
              onClick={() => onChange(page + 1)} aria-label={t('common.next')}>
        <span className="flip" aria-hidden="true">›</span>
      </button>
    </div>
  )
}

/** Current page of a list; goes back to page 1 when the list changes (e.g. a filter). */
export function usePaged(rows, pageSize = 5) {
  const [page, setPage] = useState(0)
  useEffect(() => setPage(0), [rows])
  const list = rows ?? []
  const pages = Math.max(1, Math.ceil(list.length / pageSize))
  const safe = Math.min(page, pages - 1)
  return {
    shown: list.slice(safe * pageSize, safe * pageSize + pageSize),
    pager: { page: safe, pages, total: list.length, pageSize, onChange: setPage },
  }
}

/**
 * Table showing 5 rows at a time with arrows for the rest.
 * columns: [{ key, label, format?(value, row), text? }]
 * text: true -> the cell picks its own direction (Arabic names inside an English page and vice versa)
 */
export function DataTable({ columns, rows, pageSize = 5, onRowClick }) {
  const { t } = useSettings()
  const { shown, pager } = usePaged(rows, pageSize)
  if (!rows?.length) return <p className="muted">{t('common.noData')}</p>
  return (
    <>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>{columns.map((c) => <th key={c.key}>{c.label}</th>)}</tr>
          </thead>
          <tbody>
            {shown.map((row, i) => (
              <tr key={i} className={onRowClick ? 'clickable' : ''}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}>
                {columns.map((c) => (
                  <td key={c.key} dir={c.text ? 'auto' : undefined}>
                    {c.format ? c.format(row[c.key], row) : row[c.key] ?? '—'}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pager {...pager} />
    </>
  )
}

/** Alerts list shared by several pages. */
export function AlertList({ alerts, pick, sourceLabel, pageSize = 5 }) {
  const { t } = useSettings()
  const { shown, pager } = usePaged(alerts, pageSize)
  if (!alerts?.length) return <p className="muted">{t('common.noAlerts')}</p>
  return (
    <>
    <ul className="alert-list">
      {shown.map((a, i) => {
        const title = pick(a)
        return (
          <li key={i}>
            <Severity level={a.severity} />
            <div>
              <div dir={title.isArabic ? 'rtl' : 'ltr'}>{title.text}</div>
              {sourceLabel && <span className="chip">{sourceLabel(a)}</span>}
            </div>
          </li>
        )
      })}
    </ul>
    <Pager {...pager} />
    </>
  )
}
