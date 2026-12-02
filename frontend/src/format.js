// Number formatting, aware of the current language.
const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })

const MONEY_METRICS = new Set([
  'revenue', 'average_order_value', 'discount_total', 'expenses', 'net_cash_flow',
  'net_profit_estimate', 'outstanding', 'item_revenue', 'gross_profit_known',
])

export const num = (v) => (v == null ? '—' : whole.format(v))
export const pct = (v, digits = 1) => (v == null ? '—' : `${Number(v).toFixed(digits)}%`)
export const date = (s) => (s ? String(s).slice(0, 10) : '—')
export const shortDate = (s) => (s ? String(s).slice(5, 10) : '')

/** { value: '1,234', unit: 'EGP' } so the unit can be styled smaller */
export function moneyParts(v, lang) {
  return { value: v == null ? '—' : whole.format(v), unit: lang === 'ar' ? 'ج.م' : 'EGP' }
}

export const money = (v, lang) => {
  const { value, unit } = moneyParts(v, lang)
  return lang === 'ar' ? `${value} ${unit}` : `${unit} ${value}`
}

export function formatMetric(metric, value, lang) {
  if (metric.endsWith('_pct')) return { value: pct(value), unit: '' }
  if (MONEY_METRICS.has(metric)) return moneyParts(value, lang)
  return { value: num(value), unit: '' }
}
