// Shared chart colors for recharts. SVG attributes cannot always read CSS
// variables, so each theme gets explicit values (same palette as styles.css).

export function chartColors(isDark) {
  return isDark
    ? {
        blue: '#A9D9F5', pink: '#F7C6D9', up: '#A9D9F5', down: '#F7A8C4', total: '#8CCBEF',
        grid: '#2C3A5E', axis: '#A7B3CC', tipBg: '#1B2540', tipText: '#E8EDF7',
        series: ['#A9D9F5', '#F7C6D9', '#7FD8B0', '#F2B1C8', '#8CCBEF', '#E8EDF7', '#A7B3CC', '#F7A8C4'],
      }
    : {
        blue: '#1E5A8C', pink: '#B03A6C', up: '#1E5A8C', down: '#B03A6C', total: '#0F2A42',
        grid: '#E4ECF5', axis: '#56627A', tipBg: '#FFFFFF', tipText: '#1F2A44',
        series: ['#1E5A8C', '#B03A6C', '#8CCBEF', '#F2B1C8', '#0F2A42', '#4A1530', '#56627A', '#A9D9F5'],
      }
}

export function tooltipStyle(c) {
  return { background: c.tipBg, color: c.tipText, border: `1px solid ${c.grid}`, borderRadius: 12 }
}

export const humanize = (s) => String(s ?? '').replace(/_/g, ' ')

/** English or Arabic version of a text field: row[base_en] / row[base_ar]. */
export function pickText(row, base, lang) {
  if (!row) return { text: '', isArabic: false }
  const en = row[`${base}_en`] ?? (base === 'title' ? row.title : null)
  const ar = row[`${base}_ar`]
  if (lang === 'en' && en) return { text: en, isArabic: false }
  return { text: ar ?? en ?? '', isArabic: Boolean(ar) }
}
