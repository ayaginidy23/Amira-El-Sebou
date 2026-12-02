// App 2 - Pricing & profitability.
// One filter (category) drives EVERYTHING on the page: the KPIs, the
// "top products" chart, the products table and the bundles.
// The category chart is itself the filter: click a bar to select it.
import { useMemo, useState } from 'react'
import {
  Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { AlertList, Card, DataTable, ErrorBox, KpiCard, Loading } from '../components/ui'
import { chartColors, humanize, pickText, tooltipStyle } from '../charts'
import { money, moneyParts, num, pct } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

/** price_vs_typical is stored as a ratio (1.0 = typical price); show it as a % */
const ratioPct = (v) => (v == null ? '—' : pct(v > 5 ? v : v * 100, 0))

const SORTS = {
  revenue: (a, b) => (b.revenue ?? 0) - (a.revenue ?? 0),
  margin: (a, b) => (a.margin_pct ?? Infinity) - (b.margin_pct ?? Infinity),
  below: (a, b) => (b.below_cost_lines ?? 0) - (a.below_cost_lines ?? 0),
  price: (a, b) => (a.price_vs_typical ?? Infinity) - (b.price_vs_typical ?? Infinity),
}

export default function Pricing() {
  const { t, lang, isDark } = useSettings()
  const { data, loading, error } = useApi('/api/pricing')
  const [category, setCategory] = useState('all')
  const [sortBy, setSortBy] = useState('revenue')
  const c = chartColors(isDark)

  const catName = (row) =>
    lang === 'ar' && row.product_category_ar ? row.product_category_ar : humanize(row.product_category)

  const categories = useMemo(
    () => (data?.categories ?? []).map((r) => ({ ...r, name: catName(r) })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [data, lang],
  )
  const selectedName = category === 'all'
    ? t('pricing.allCategories')
    : categories.find((r) => r.product_category === category)?.name ?? category

  // Products in the selected category
  const products = useMemo(
    () => (data?.products ?? []).filter((p) => category === 'all' || p.product_category === category),
    [data, category],
  )
  const sorted = useMemo(() => [...products].sort(SORTS[sortBy]), [products, sortBy])

  // KPIs from the filtered products, so they follow the filter
  const kpis = useMemo(() => {
    const sum = (k) => products.reduce((s, p) => s + (p[k] ?? 0), 0)
    const revenue = sum('revenue')
    const knownRevenue = sum('revenue_known_cost')
    return {
      revenue,
      margin: knownRevenue ? (sum('gross_profit') / knownRevenue) * 100 : null,
      coverage: revenue ? (knownRevenue / revenue) * 100 : null,
      products: products.length,
      below: sum('below_cost_lines'),
      suspicious: products.filter((p) => p.catalog_price_suspicious).length,
    }
  }, [products])

  // Top 8 products of the selection, for the second chart
  const topProducts = useMemo(
    () => [...products]
      .sort(SORTS.revenue)
      .slice(0, 8)
      .map((p) => ({ ...p, name: p.catalog_product_name })),
    [products],
  )

  // Bundles where at least one product is in the selected category
  const bundles = useMemo(() => {
    const all = data?.bundles ?? []
    if (category === 'all') return all
    const ids = new Set(products.map((p) => Number(p.product_id)))
    return all.filter((b) => ids.has(Number(b.product_a)) || ids.has(Number(b.product_b)))
  }, [data, products, category])

  if (loading) return <div className="page"><Loading /></div>
  if (error) return <div className="page"><ErrorBox error={error} /></div>

  const tip = tooltipStyle(c)
  const rev = moneyParts(kpis.revenue, lang)

  return (
    <div className="page">
      {/* ---------- Title + the one filter ---------- */}
      <div className="page-head">
        <div>
          <h1>{t('pages.pricing')}</h1>
          <p className="muted">{t('pricing.subtitle')}</p>
        </div>
        <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label={t('pricing.category')}>
          <option value="all">{t('pricing.allCategories')}</option>
          {categories.map((r) => (
            <option key={r.product_category} value={r.product_category}>{r.name}</option>
          ))}
        </select>
      </div>

      {/* ---------- KPIs (follow the filter) ---------- */}
      <div className="grid-3">
        <KpiCard tone="blue" label={t('pricing.kpiRevenue')} value={rev.value} unit={rev.unit}
                 sub={selectedName} />
        <KpiCard tone="pink" label={t('pricing.kpiMargin')} value={pct(kpis.margin)} sub={t('pricing.marginNote')} />
        <KpiCard label={t('pricing.kpiProducts')} value={num(kpis.products)} sub={selectedName} />
        <KpiCard label={t('pricing.kpiCoverage')} value={pct(kpis.coverage, 0)} sub={t('pricing.coverageNote')} />
        <KpiCard tone="pink" label={t('pricing.kpiBelowCost')} value={num(kpis.below)} sub={t('pricing.belowCostNote')} />
        <KpiCard label={t('pricing.kpiSuspicious')} value={num(kpis.suspicious)} sub={t('pricing.suspiciousNote')} />
      </div>

      {/* ---------- Category chart (= the filter) + top products of the selection ---------- */}
      <div className="grid-2">
        <Card
          title={t('pricing.byCategory')}
          actions={category !== 'all' && (
            <button type="button" className="link-btn" onClick={() => setCategory('all')}>
              {t('pricing.clear')}
            </button>
          )}
        >
          <p className="muted">{t('pricing.byCategoryHint')}</p>
          <div className="chart-box" dir="ltr">
            <ResponsiveContainer>
              <BarChart data={categories} layout="vertical" margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={c.grid} horizontal={false} />
                <XAxis type="number" stroke={c.axis} tick={{ fontSize: 11 }} tickFormatter={num} />
                <YAxis type="category" dataKey="name" stroke={c.axis} tick={{ fontSize: 12 }} width={120} />
                <Tooltip contentStyle={tip}
                         formatter={(v, _n, item) => [
                           `${money(v, lang)} · ${t('pricing.margin')} ${pct(item.payload.margin_pct)}`,
                           item.payload.name,
                         ]} />
                <Bar dataKey="revenue" radius={6} cursor="pointer"
                     onClick={(entry) => {
                       const picked = entry?.payload?.product_category ?? entry?.product_category
                       setCategory(picked === category ? 'all' : picked)
                     }}>
                  {categories.map((r, i) => (
                    <Cell key={i}
                          fill={category === 'all' || category === r.product_category ? c.blue : c.grid} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card title={t('pricing.topProducts', { name: selectedName })}>
          <p className="muted">{t('pricing.topProductsHint')}</p>
          <div className="chart-box" dir="ltr">
            <ResponsiveContainer>
              <BarChart data={topProducts} layout="vertical" margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={c.grid} horizontal={false} />
                <XAxis type="number" stroke={c.axis} tick={{ fontSize: 11 }} tickFormatter={num} />
                <YAxis type="category" dataKey="name" stroke={c.axis} tick={{ fontSize: 11 }} width={150}
                       tickFormatter={(v) => (String(v).length > 22 ? `${String(v).slice(0, 22)}…` : v)} />
                <Tooltip contentStyle={tip}
                         formatter={(v, _n, item) => [
                           `${money(v, lang)} · ${t('pricing.margin')} ${pct(item.payload.margin_pct)}`,
                           item.payload.name,
                         ]} />
                <Bar dataKey="revenue" radius={6}>
                  {topProducts.map((p, i) => (
                    <Cell key={i}
                          fill={(p.below_cost_lines ?? 0) > 0 || (p.margin_pct ?? 0) < 0 ? c.pink : c.blue} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>

      {/* ---------- Products table ---------- */}
      <Card
        title={`${t('pricing.products')} · ${selectedName}`}
        actions={
          <select value={sortBy} onChange={(e) => setSortBy(e.target.value)} aria-label={t('pricing.sortBy')}>
            <option value="revenue">{t('pricing.sortRevenue')}</option>
            <option value="margin">{t('pricing.sortMargin')}</option>
            <option value="below">{t('pricing.sortBelow')}</option>
            <option value="price">{t('pricing.sortPrice')}</option>
          </select>
        }
      >
        <DataTable
          rows={sorted}
          columns={[
            { key: 'catalog_product_name', label: t('pricing.product'), text: true },
            { key: 'revenue', label: t('pricing.revenue'), format: (v) => money(v, lang) },
            { key: 'margin_pct', label: t('pricing.margin'), format: (v) => pct(v) },
            { key: 'price_vs_typical', label: t('pricing.vsTypical'), format: ratioPct },
            { key: 'below_cost_lines', label: t('pricing.belowCost'), format: num },
            {
              key: 'catalog_price_suspicious', label: t('pricing.flags'),
              format: (v) => (v ? <span className="badge medium">{t('pricing.catalogSuspicious')}</span> : ''),
            },
          ]}
        />
      </Card>

      {/* ---------- Bundles + unmatched names ---------- */}
      <div className="grid-2">
        <Card title={`${t('pricing.bundles')} · ${selectedName}`}>
          <p className="muted">{t('pricing.bundlesHint')}</p>
          <DataTable
            rows={bundles}
            columns={[
              {
                key: 'product_a_name', label: t('pricing.pair'), text: true,
                format: (_v, r) => `${r.product_a_name} + ${r.product_b_name}`,
              },
              { key: 'invoices_together', label: t('pricing.together'), format: num },
              { key: 'lift', label: t('pricing.lift'), format: (v) => (v == null ? '—' : `×${Number(v).toFixed(1)}`) },
            ]}
          />
        </Card>

        <Card title={t('pricing.unlinked')}>
          <p className="muted">{t('pricing.unlinkedHint')}</p>
          <DataTable
            rows={data.unlinked}
            columns={[
              { key: 'written_product_name', label: t('pricing.writtenName'), text: true },
              { key: 'lines', label: t('pricing.lines'), format: num },
              { key: 'revenue', label: t('pricing.revenue'), format: (v) => money(v, lang) },
            ]}
          />
        </Card>
      </div>

      <Card title={t('pricing.alerts')}>
        <AlertList alerts={data.alerts} pick={(a) => pickText(a, 'title', lang)} />
      </Card>
    </div>
  )
}
