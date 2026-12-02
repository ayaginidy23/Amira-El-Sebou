// Admin only: what people asked the assistant, how it performed, and their feedback.
import { Card, DataTable, ErrorBox, KpiCard, Loading } from '../components/ui'
import { date, num, pct } from '../format'
import { useSettings } from '../settings'
import { useApi } from '../useApi'

export default function Admin() {
  const { t } = useSettings()
  const { data, loading, error } = useApi('/api/chat/log')
  if (loading) return <div className="page"><Loading /></div>
  if (error) return <div className="page"><ErrorBox error={error} /></div>

  const s = data.stats ?? {}
  const rated = (s.thumbs_up ?? 0) + (s.thumbs_down ?? 0)
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{t('pages.admin')}</h1>
          <p className="muted">{t('admin.subtitle')}</p>
        </div>
      </div>

      <div className="grid-3">
        <KpiCard tone="blue" label={t('admin.questions')} value={num(s.questions)}
                 sub={t('admin.users', { n: num(s.users) })} />
        <KpiCard tone="pink" label={t('admin.verified')} value={pct(s.verified_pct, 0)} sub={t('admin.verifiedNote')} />
        <KpiCard label={t('admin.median')} value={s.median_seconds ?? '—'} unit="s" sub={t('admin.medianNote')} />
        <KpiCard label={t('admin.cache')} value={pct(s.cache_hit_pct, 0)} sub={t('admin.cacheNote')} />
        <KpiCard label={t('admin.helpful')} value={rated ? pct((100 * (s.thumbs_up ?? 0)) / rated, 0) : '—'}
                 sub={t('admin.helpfulNote', { up: num(s.thumbs_up), down: num(s.thumbs_down) })} />
        <KpiCard label={t('admin.security')} value="read-only" sub={t('admin.securityNote')} />
      </div>

      <Card title={t('admin.log')}>
        <DataTable
          rows={data.recent}
          pageSize={10}
          columns={[
            { key: 'created_at', label: t('admin.when'), format: (v) => `${date(v)} ${String(v ?? '').slice(11, 16)}` },
            { key: 'username', label: t('admin.user') },
            { key: 'question', label: t('admin.question'), text: true },
            {
              key: 'verified', label: t('admin.check'),
              format: (v, r) => (
                <>
                  <span className={`badge ${v ? 'medium' : 'high'}`}>{v ? '✓' : '!'}</span>{' '}
                  {r.cached && <span className="badge info">{t('admin.cachedShort')}</span>}
                </>
              ),
            },
            { key: 'seconds', label: 's' },
            { key: 'feedback', label: '👍/👎', format: (v) => (v === 1 ? '👍' : v === -1 ? '👎' : '') },
          ]}
        />
      </Card>
    </div>
  )
}
