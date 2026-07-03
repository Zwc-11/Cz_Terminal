import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  fetchTradingMemoryAnalytics,
  fetchTradingMemoryDay,
  fetchTradingMemoryDays,
  fetchTradingMemorySummary,
  fetchTradingMemoryTrade,
  postTradingMemoryDeepcoinSync,
  postTradingMemoryAttachment,
  postTradingMemoryAutoReview,
  postTradingMemorySnapshotBackfill,
  postTradingMemorySnapshot,
  putTradingMemoryDay,
  putTradingMemoryJournal
} from '../api/client'
import './JournalWorkspace.css'

const emptyDayForm = {
  market_regime: '',
  session_tags: '',
  pre_market_plan: '',
  post_market_reflection: '',
  lessons_learned: ''
}

const emptyTradeForm = {
  setup_tag: '',
  thesis: '',
  invalidation: '',
  stop_price: '',
  target_price: '',
  confidence: '',
  emotion: '',
  followed_plan: '',
  session_tag: '',
  mistake_tags: '',
  notes: '',
  screenshot_path: ''
}

const emptyAttachmentForm = {
  kind: 'chart',
  label: '',
  timeframe: '5m',
  uri: '',
  note: ''
}

const compactDateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit'
})

const fmtCurrency = (value) =>
  Number.isFinite(value)
    ? `${value >= 0 ? '+' : '-'}$${Math.abs(value).toLocaleString(undefined, { maximumFractionDigits: 2 })}`
    : '$0'

const fmtUnsignedCurrency = (value) =>
  Number.isFinite(value) ? `$${value.toLocaleString(undefined, { maximumFractionDigits: 2 })}` : '$0'

const fmtPercent = (value) =>
  Number.isFinite(value) ? `${(value * 100).toLocaleString(undefined, { maximumFractionDigits: 1 })}%` : '0%'

const fmtNumber = (value) =>
  Number.isFinite(value) ? value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : '0'

const fmtDateTime = (value) => {
  if (!value) return '--'
  return new Date(value).toLocaleString()
}

const fmtDateTimeCompact = (value) => {
  if (!value) return '--'
  return compactDateTimeFormatter.format(new Date(value))
}

const fmtDuration = (seconds) => {
  if (!Number.isFinite(seconds) || seconds <= 0) return '--'
  if (seconds < 3600) {
    return `${Math.round(seconds / 60)}m`
  }
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.round((seconds % 3600) / 60)
  return minutes > 0 ? `${hours}h ${minutes}m` : `${hours}h`
}

const pnlClass = (value) => (value >= 0 ? 'is-positive' : 'is-negative')

function dayFormFromJournal(journal) {
  if (!journal) {
    return emptyDayForm
  }
  return {
    market_regime: journal.market_regime || '',
    session_tags: (journal.session_tags || []).join(', '),
    pre_market_plan: journal.pre_market_plan || '',
    post_market_reflection: journal.post_market_reflection || '',
    lessons_learned: journal.lessons_learned || ''
  }
}

function tradeFormFromJournal(journal) {
  if (!journal) {
    return emptyTradeForm
  }
  return {
    setup_tag: journal.setup_tag || '',
    thesis: journal.thesis || '',
    invalidation: journal.invalidation || '',
    stop_price: journal.stop_price ? String(journal.stop_price) : '',
    target_price: journal.target_price ? String(journal.target_price) : '',
    confidence: journal.confidence ? String(journal.confidence) : '',
    emotion: journal.emotion || '',
    followed_plan:
      typeof journal.followed_plan === 'boolean' ? (journal.followed_plan ? 'yes' : 'no') : '',
    session_tag: journal.session_tag || '',
    mistake_tags: (journal.mistake_tags || []).join(', '),
    notes: journal.notes || '',
    screenshot_path: journal.screenshot_path || ''
  }
}

function parseCommaList(value) {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

function buildCurvePoints(points, width = 320, height = 110) {
  if (!points?.length) {
    return ''
  }
  const values = points.map((point) => point.cumulative_pnl || 0)
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = Math.max(max - min, 1)
  return points
    .map((point, index) => {
      const x = points.length === 1 ? width / 2 : (index / (points.length - 1)) * width
      const y = height - (((point.cumulative_pnl || 0) - min) / span) * height
      return `${x},${y}`
    })
    .join(' ')
}

function hasFocusedEditor() {
  if (typeof document === 'undefined') {
    return false
  }
  const element = document.activeElement
  if (!element) {
    return false
  }
  const tag = element.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || element.isContentEditable
}

export default function JournalWorkspace() {
  const [summary, setSummary] = useState(null)
  const [daysData, setDaysData] = useState([])
  const [analytics, setAnalytics] = useState(null)
  const [dayDetail, setDayDetail] = useState(null)
  const [tradeDetail, setTradeDetail] = useState(null)
  const [selectedDate, setSelectedDate] = useState('')
  const [selectedTradeId, setSelectedTradeId] = useState('')
  const [dayForm, setDayForm] = useState(emptyDayForm)
  const [tradeForm, setTradeForm] = useState(emptyTradeForm)
  const [attachmentForm, setAttachmentForm] = useState(emptyAttachmentForm)
  const [syncReport, setSyncReport] = useState(null)
  const [snapshotBackfillReport, setSnapshotBackfillReport] = useState(null)
  const [loading, setLoading] = useState({
    summary: false,
    days: false,
    analytics: false,
    day: false,
    trade: false,
    syncing: false,
    savingDay: false,
    savingTrade: false,
    savingAttachment: false,
    autoReview: false,
    snapshot: false,
    backfillingSnapshots: false,
    backgroundSync: false
  })
  const [error, setError] = useState('')

  const loadIndex = async () => {
    setLoading((prev) => ({ ...prev, summary: true, days: true, analytics: true }))
    try {
      const [summaryPayload, daysPayload, analyticsPayload] = await Promise.all([
        fetchTradingMemorySummary(),
        fetchTradingMemoryDays({ limit: 120 }),
        fetchTradingMemoryAnalytics()
      ])
      setSummary(summaryPayload)
      setDaysData(daysPayload.rows || [])
      setAnalytics(analyticsPayload)
      const nextRows = daysPayload.rows || []
      if (nextRows.length) {
        const selectedStillExists = selectedDate && nextRows.some((row) => row.session_date === selectedDate)
        if (!selectedStillExists) {
          setSelectedDate(nextRows[0].session_date)
        }
      } else if (selectedDate) {
        setSelectedDate('')
      }
      setError('')
      return {
        summary: summaryPayload,
        days: daysPayload,
        analytics: analyticsPayload
      }
    } catch (err) {
      setError(err.message || 'Failed to load journal workspace')
    } finally {
      setLoading((prev) => ({ ...prev, summary: false, days: false, analytics: false }))
    }
  }

  const applyDayDetail = (payload) => {
    setDayDetail(payload)
    setDayForm(dayFormFromJournal(payload.journal))
    const firstTradeId = payload.trades?.[0]?.trade?.trade_id || ''
    setSelectedTradeId((current) => {
      if (current && payload.trades.some((row) => row.trade.trade_id === current)) {
        return current
      }
      return firstTradeId
    })
  }

  const loadDayDetail = async (sessionDate) => {
    if (!sessionDate) {
      setDayDetail(null)
      return null
    }
    setLoading((prev) => ({ ...prev, day: true }))
    try {
      const payload = await fetchTradingMemoryDay(sessionDate)
      applyDayDetail(payload)
      return payload
    } catch (err) {
      setError(err.message || 'Failed to load trading day')
      return null
    } finally {
      setLoading((prev) => ({ ...prev, day: false }))
    }
  }

  const loadTradeDetail = async (tradeId) => {
    if (!tradeId) {
      setTradeDetail(null)
      return null
    }
    setLoading((prev) => ({ ...prev, trade: true }))
    try {
      const payload = await fetchTradingMemoryTrade(tradeId)
      setTradeDetail(payload)
      setTradeForm(tradeFormFromJournal(payload.journal))
      return payload
    } catch (err) {
      setError(err.message || 'Failed to load trade detail')
      return null
    } finally {
      setLoading((prev) => ({ ...prev, trade: false }))
    }
  }

  useEffect(() => {
    loadIndex()
  }, [])

  useEffect(() => {
    if (!selectedDate) {
      setDayDetail(null)
      return
    }
    let cancelled = false
    const loadDay = async () => {
      const payload = await loadDayDetail(selectedDate)
      if (cancelled || !payload) return
    }
    loadDay()
    return () => {
      cancelled = true
    }
  }, [selectedDate])

  useEffect(() => {
    if (!selectedTradeId) {
      setTradeDetail(null)
      return
    }
    let cancelled = false
    const loadTrade = async () => {
      const payload = await loadTradeDetail(selectedTradeId)
      if (cancelled || !payload) return
    }
    loadTrade()
    return () => {
      cancelled = true
    }
  }, [selectedTradeId])

  const selectedDayCard = useMemo(
    () => daysData.find((row) => row.session_date === selectedDate) || null,
    [daysData, selectedDate]
  )

  const equityCurvePolyline = useMemo(
    () => buildCurvePoints(analytics?.equity_curve || []),
    [analytics]
  )

  const handleSaveDay = async () => {
    if (!selectedDate) return
    setLoading((prev) => ({ ...prev, savingDay: true }))
    try {
      const saved = await putTradingMemoryDay(selectedDate, {
        market_regime: dayForm.market_regime || null,
        session_tags: parseCommaList(dayForm.session_tags),
        pre_market_plan: dayForm.pre_market_plan || null,
        post_market_reflection: dayForm.post_market_reflection || null,
        lessons_learned: dayForm.lessons_learned || null
      })
      setDayDetail((prev) => (prev ? { ...prev, journal: saved } : prev))
      setDaysData((prev) =>
        prev.map((row) => (row.session_date === selectedDate ? { ...row, journal: saved } : row))
      )
      setError('')
    } catch (err) {
      setError(err.message || 'Failed to save daily journal')
    } finally {
      setLoading((prev) => ({ ...prev, savingDay: false }))
    }
  }

  const handleSaveTrade = async () => {
    if (!selectedTradeId) return
    setLoading((prev) => ({ ...prev, savingTrade: true }))
    try {
      const saved = await putTradingMemoryJournal(selectedTradeId, {
        setup_tag: tradeForm.setup_tag || null,
        thesis: tradeForm.thesis || null,
        invalidation: tradeForm.invalidation || null,
        stop_price: tradeForm.stop_price ? Number(tradeForm.stop_price) : null,
        target_price: tradeForm.target_price ? Number(tradeForm.target_price) : null,
        confidence: tradeForm.confidence ? Number(tradeForm.confidence) : null,
        emotion: tradeForm.emotion || null,
        followed_plan:
          tradeForm.followed_plan === 'yes'
            ? true
            : tradeForm.followed_plan === 'no'
              ? false
              : null,
        session_tag: tradeForm.session_tag || null,
        mistake_tags: parseCommaList(tradeForm.mistake_tags),
        notes: tradeForm.notes || null,
        screenshot_path: tradeForm.screenshot_path || null
      })
      setTradeDetail(saved)
      setDayDetail((prev) =>
        prev
          ? {
              ...prev,
              trades: prev.trades.map((row) =>
                row.trade.trade_id === selectedTradeId ? { ...row, journal: saved.journal, review_count: saved.reviews.length } : row
              )
            }
          : prev
      )
      const canGenerateSnapshot =
        saved.trade.entry_price != null &&
        ((saved.journal?.stop_price != null) || (saved.journal?.target_price != null) || (saved.trade.exit_price != null))
      let snapshotFailed = false
      if (canGenerateSnapshot) {
        setLoading((prev) => ({ ...prev, snapshot: true }))
        try {
          const snapshotSaved = await postTradingMemorySnapshot(selectedTradeId, {
            timeframe: '5m',
            limit: 180,
            attach: true,
            force: true
          })
          setTradeDetail(snapshotSaved)
          setDayDetail((prev) =>
            prev
              ? {
                  ...prev,
                  trades: prev.trades.map((row) =>
                    row.trade.trade_id === selectedTradeId
                      ? { ...row, journal: snapshotSaved.journal, review_count: snapshotSaved.reviews.length }
                      : row
                  )
                }
              : prev
          )
        } catch (snapshotErr) {
          snapshotFailed = true
          setError(snapshotErr.message || 'Trade notes saved, but snapshot generation failed')
        } finally {
          setLoading((prev) => ({ ...prev, snapshot: false }))
        }
      }
      if (!snapshotFailed) {
        setError('')
      }
    } catch (err) {
      setError(err.message || 'Failed to save trade journal')
    } finally {
      setLoading((prev) => ({ ...prev, savingTrade: false }))
    }
  }

  const handleAddAttachment = async () => {
    if (!selectedTradeId) return
    setLoading((prev) => ({ ...prev, savingAttachment: true }))
    try {
      const saved = await postTradingMemoryAttachment(selectedTradeId, {
        ...attachmentForm,
        label: attachmentForm.label || null,
        timeframe: attachmentForm.timeframe || null,
        uri: attachmentForm.uri || null,
        note: attachmentForm.note || null
      })
      setTradeDetail(saved)
      setAttachmentForm(emptyAttachmentForm)
      setError('')
    } catch (err) {
      setError(err.message || 'Failed to add attachment')
    } finally {
      setLoading((prev) => ({ ...prev, savingAttachment: false }))
    }
  }

  const handleAutoReview = async () => {
    if (!selectedTradeId) return
    setLoading((prev) => ({ ...prev, autoReview: true }))
    try {
      const saved = await postTradingMemoryAutoReview(selectedTradeId)
      setTradeDetail(saved)
      setDayDetail((prev) =>
        prev
          ? {
              ...prev,
              trades: prev.trades.map((row) =>
                row.trade.trade_id === selectedTradeId ? { ...row, review_count: saved.reviews.length } : row
              )
            }
          : prev
      )
      setError('')
    } catch (err) {
      setError(err.message || 'Failed to generate review')
    } finally {
      setLoading((prev) => ({ ...prev, autoReview: false }))
    }
  }

  const handleGenerateSnapshot = async () => {
    if (!selectedTradeId) return
    setLoading((prev) => ({ ...prev, snapshot: true }))
    try {
      const saved = await postTradingMemorySnapshot(selectedTradeId, {
        timeframe: '5m',
        limit: 180,
        attach: true,
        force: true
      })
      setTradeDetail(saved)
      setError('')
    } catch (err) {
      setError(err.message || 'Failed to generate trade snapshot')
    } finally {
      setLoading((prev) => ({ ...prev, snapshot: false }))
    }
  }

  const handleDeepcoinSync = async ({
    background = false,
    limit = 100,
    withSnapshots = true
  } = {}) => {
    setLoading((prev) => ({ ...prev, syncing: background ? prev.syncing : true, backgroundSync: background }))
    try {
      const report = await postTradingMemoryDeepcoinSync({ limit })
      setSyncReport(report)
      if (withSnapshots && report.closed_trade_count > 0) {
        const snapshotReport = await postTradingMemorySnapshotBackfill({
          timeframe: '5m',
          trade_limit: Math.min(Math.max(report.upserted_trade_count, report.closed_trade_count), 120),
          bar_limit: 180,
          status: 'closed',
          only_missing: true,
          attach: true,
          force: false
        })
        setSnapshotBackfillReport(snapshotReport)
      }
      const index = await loadIndex()
      const nextRows = index?.days?.rows || []
      const nextDate =
        (selectedDate && nextRows.some((row) => row.session_date === selectedDate) ? selectedDate : '') ||
        nextRows[0]?.session_date ||
        ''
      if (nextDate) {
        setSelectedDate(nextDate)
        const dayPayload = await loadDayDetail(nextDate)
        const nextTradeId =
          (selectedTradeId &&
          dayPayload?.trades?.some((row) => row.trade.trade_id === selectedTradeId)
            ? selectedTradeId
            : '') || dayPayload?.trades?.[0]?.trade?.trade_id || ''
        if (nextTradeId) {
          setSelectedTradeId(nextTradeId)
          await loadTradeDetail(nextTradeId)
        }
      }
      setError('')
    } catch (err) {
      if (!background) {
        setError(err.message || 'Failed to sync Deepcoin executions')
      }
    } finally {
      setLoading((prev) => ({ ...prev, syncing: false, backgroundSync: false }))
    }
  }

  const handleBackfillSnapshots = async () => {
    setLoading((prev) => ({ ...prev, backfillingSnapshots: true }))
    try {
      const report = await postTradingMemorySnapshotBackfill({
        timeframe: '5m',
        trade_limit: 120,
        bar_limit: 180,
        status: 'closed',
        only_missing: true,
        attach: true,
        force: false
      })
      setSnapshotBackfillReport(report)
      if (selectedTradeId) {
        await loadTradeDetail(selectedTradeId)
      }
      setError('')
    } catch (err) {
      setError(err.message || 'Failed to render missing snapshots')
    } finally {
      setLoading((prev) => ({ ...prev, backfillingSnapshots: false }))
    }
  }

  useEffect(() => {
    const maybeBackgroundSync = () => {
      if (typeof document !== 'undefined' && document.visibilityState !== 'visible') {
        return
      }
      if (
        hasFocusedEditor() ||
        loading.syncing ||
        loading.backgroundSync ||
        loading.savingDay ||
        loading.savingTrade ||
        loading.savingAttachment ||
        loading.autoReview ||
        loading.snapshot
      ) {
        return
      }
      handleDeepcoinSync({ background: true, limit: 50, withSnapshots: false })
    }

    const intervalId = window.setInterval(maybeBackgroundSync, 15000)
    const initialId = window.setTimeout(maybeBackgroundSync, 1200)
    window.addEventListener('focus', maybeBackgroundSync)
    document.addEventListener('visibilitychange', maybeBackgroundSync)

    return () => {
      window.clearInterval(intervalId)
      window.clearTimeout(initialId)
      window.removeEventListener('focus', maybeBackgroundSync)
      document.removeEventListener('visibilitychange', maybeBackgroundSync)
    }
  }, [
    loading.autoReview,
    loading.backgroundSync,
    loading.savingAttachment,
    loading.savingDay,
    loading.savingTrade,
    loading.snapshot,
    loading.syncing,
    selectedDate,
    selectedTradeId
  ])

  return (
    <div className="journal-workspace">
      <header className="journal-workspace__hero">
        <div>
          <div className="journal-workspace__eyebrow">Trading Journal</div>
          <h1>Your account-linked trading memory, organized by day and explained trade by trade.</h1>
          <p>
            Import executions from Deepcoin, review each session in plain language, and keep your best patterns visible
            without turning the journal into a cluttered dashboard.
          </p>
        </div>
        <div className="journal-workspace__hero-actions">
          <button
            type="button"
            className="journal-link-pill journal-link-pill--action"
            onClick={handleDeepcoinSync}
            disabled={loading.syncing}
          >
            {loading.syncing ? 'Syncing...' : 'Sync Deepcoin'}
          </button>
          <button
            type="button"
            className="journal-link-pill journal-link-pill--action"
            onClick={handleBackfillSnapshots}
            disabled={loading.backfillingSnapshots}
          >
            {loading.backfillingSnapshots ? 'Rendering...' : 'Render Missing Snapshots'}
          </button>
          <Link className="journal-link-pill" to="/">
            Market Terminal
          </Link>
          <Link className="journal-link-pill" to="/backtest">
            Backtest
          </Link>
          <Link className="journal-link-pill" to="/info">
            Legacy Info
          </Link>
        </div>
      </header>

      {error ? <div className="journal-workspace__error">{error}</div> : null}

      {syncReport ? (
        <section className="journal-sync-banner">
          <div>
            <div className="journal-workspace__eyebrow">Latest Sync</div>
            <strong>
              {syncReport.upserted_trade_count} trades refreshed from {syncReport.connector}
            </strong>
            <p>
              Scanned {syncReport.orders_scanned} orders and {syncReport.fills_scanned} fills for account {syncReport.account_label}.
            </p>
            {syncReport.warnings?.length ? (
              <div className="journal-chip-row journal-chip-row--compact">
                {syncReport.warnings.slice(0, 3).map((warning) => (
                  <span key={warning} className="journal-chip journal-chip--warning">
                    {warning}
                  </span>
                ))}
              </div>
            ) : null}
          </div>
          <div className="journal-sync-banner__stats">
            <span>{syncReport.closed_trade_count} closed</span>
            <span>{syncReport.open_trade_count} open</span>
            <span>{fmtDateTime(syncReport.synced_at)}</span>
          </div>
        </section>
      ) : null}

      {snapshotBackfillReport ? (
        <section className="journal-sync-banner">
          <div>
            <div className="journal-workspace__eyebrow">Snapshot Backfill</div>
            <strong>{snapshotBackfillReport.generated_count} annotated snapshots rendered</strong>
            <p>
              Processed {snapshotBackfillReport.processed_count} trades on the {snapshotBackfillReport.timeframe} view and
              skipped {snapshotBackfillReport.skipped_count}.
            </p>
            {snapshotBackfillReport.warnings?.length ? (
              <div className="journal-chip-row journal-chip-row--compact">
                {snapshotBackfillReport.warnings.slice(0, 3).map((warning) => (
                  <span key={warning} className="journal-chip journal-chip--warning">
                    {warning}
                  </span>
                ))}
              </div>
            ) : null}
          </div>
          <div className="journal-sync-banner__stats">
            <span>{snapshotBackfillReport.failed_count} failed</span>
            <span>{snapshotBackfillReport.generated_count} generated</span>
            <span>{fmtDateTime(snapshotBackfillReport.generated_at)}</span>
          </div>
        </section>
      ) : null}

      <section className="journal-overview-grid">
        <div className="journal-stat-card">
          <span>Closed Trades</span>
          <strong>{summary?.closed_trade_count ?? 0}</strong>
        </div>
        <div className="journal-stat-card">
          <span>Net Realized</span>
          <strong className={pnlClass(summary?.net_realized_pnl ?? 0)}>{fmtCurrency(summary?.net_realized_pnl ?? 0)}</strong>
        </div>
        <div className="journal-stat-card">
          <span>Win Rate</span>
          <strong>{fmtPercent(summary?.win_rate ?? 0)}</strong>
        </div>
        <div className="journal-stat-card">
          <span>Followed Plan</span>
          <strong>{summary?.followed_plan_rate != null ? fmtPercent(summary.followed_plan_rate) : '--'}</strong>
        </div>
        <div className="journal-stat-card">
          <span>Tracked Days</span>
          <strong>{daysData.length}</strong>
        </div>
      </section>

      <main className="journal-layout">
        <aside className="journal-sidebar">
          <div className="journal-panel">
            <div className="journal-panel__header">
              <span>Daily Folders</span>
              <span>{loading.days ? 'syncing...' : `${daysData.length} days`}</span>
            </div>
            <div className="journal-day-list">
              {daysData.length ? (
                daysData.map((day) => (
                  <button
                    key={day.session_date}
                    type="button"
                    className={`journal-day-card ${day.session_date === selectedDate ? 'is-active' : ''}`}
                    onClick={() => setSelectedDate(day.session_date)}
                  >
                    <div className="journal-day-card__head">
                      <strong>{day.label}</strong>
                      <span className={pnlClass(day.metrics.net_realized_pnl)}>{fmtCurrency(day.metrics.net_realized_pnl)}</span>
                    </div>
                    <div className="journal-day-card__meta">
                      <span>{day.metrics.trade_count} trades</span>
                      <span>{fmtPercent(day.metrics.win_rate)}</span>
                      <span>{day.journal?.market_regime || 'unlabeled regime'}</span>
                    </div>
                  </button>
                ))
              ) : (
                <div className="journal-empty-state">
                  No journal days yet. Once trades are written into trading memory, they will appear here as daily folders.
                  <div className="journal-empty-state__actions">
                    <button type="button" onClick={handleDeepcoinSync} disabled={loading.syncing}>
                      {loading.syncing ? 'Syncing...' : 'Import Deepcoin Executions'}
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </aside>

        <section className="journal-main">
          <div className="journal-session-banner">
            <div>
              <div className="journal-workspace__eyebrow">Daily Folder</div>
              <h2>{selectedDayCard?.label || 'Select a day'}</h2>
            </div>
            <div className="journal-session-banner__stats">
              <div>
                <span>PnL</span>
                <strong className={pnlClass(dayDetail?.metrics?.net_realized_pnl ?? 0)}>
                  {fmtCurrency(dayDetail?.metrics?.net_realized_pnl ?? 0)}
                </strong>
              </div>
              <div>
                <span>PnL DD</span>
                <strong>{fmtUnsignedCurrency(dayDetail?.metrics?.max_drawdown ?? 0)}</strong>
              </div>
              <div>
                <span>Trades</span>
                <strong>{dayDetail?.metrics?.trade_count ?? 0}</strong>
              </div>
              <div>
                <span>Notional</span>
                <strong>{fmtUnsignedCurrency(dayDetail?.metrics?.gross_notional ?? 0)}</strong>
              </div>
            </div>
          </div>

          <div className="journal-main__grid">
            <section className="journal-panel">
              <div className="journal-panel__header">
                <span>Day Notes</span>
                <span>{loading.day ? 'loading...' : selectedDate || '--'}</span>
              </div>
              <div className="journal-panel__content journal-session-grid">
                <div className="journal-field journal-field--wide">
                  <span>Daily Read</span>
                  <div className="journal-chip-row">
                    <span className="journal-chip">
                      Best trade {fmtCurrency(dayDetail?.metrics?.best_trade_pnl ?? 0)}
                    </span>
                    <span className="journal-chip">
                      Worst trade {fmtCurrency(dayDetail?.metrics?.worst_trade_pnl ?? 0)}
                    </span>
                    <span className="journal-chip">
                      Top setup {dayDetail?.top_setup_tags?.[0]?.tag || 'unlabeled'}
                    </span>
                    <span className="journal-chip">
                      Top mistake {dayDetail?.top_mistake_tags?.[0]?.tag || 'none tagged'}
                    </span>
                  </div>
                </div>
                <label className="journal-field">
                  <span>Market Regime</span>
                  <input
                    value={dayForm.market_regime}
                    onChange={(event) => setDayForm((prev) => ({ ...prev, market_regime: event.target.value }))}
                    placeholder="trend day, chop, expansion..."
                  />
                </label>
                <label className="journal-field journal-field--wide">
                  <span>Session Tags</span>
                  <input
                    value={dayForm.session_tags}
                    onChange={(event) => setDayForm((prev) => ({ ...prev, session_tags: event.target.value }))}
                    placeholder="us-open, cpi, high-vol"
                  />
                </label>
                <label className="journal-field journal-field--wide">
                  <span>Pre-Market Plan</span>
                  <textarea
                    value={dayForm.pre_market_plan}
                    onChange={(event) => setDayForm((prev) => ({ ...prev, pre_market_plan: event.target.value }))}
                    placeholder="What was the thesis before the session started?"
                  />
                </label>
                <label className="journal-field journal-field--wide">
                  <span>Post-Market Reflection</span>
                  <textarea
                    value={dayForm.post_market_reflection}
                    onChange={(event) => setDayForm((prev) => ({ ...prev, post_market_reflection: event.target.value }))}
                    placeholder="How did execution compare with the plan?"
                  />
                </label>
                <label className="journal-field journal-field--wide">
                  <span>Lessons Learned</span>
                  <textarea
                    value={dayForm.lessons_learned}
                    onChange={(event) => setDayForm((prev) => ({ ...prev, lessons_learned: event.target.value }))}
                    placeholder="What rule should your future self remember?"
                  />
                </label>
                <div className="journal-actions">
                  <button type="button" onClick={handleSaveDay} disabled={loading.savingDay || !selectedDate}>
                    {loading.savingDay ? 'Saving...' : 'Save Day Notes'}
                  </button>
                </div>
              </div>
            </section>

            <section className="journal-panel">
              <div className="journal-panel__header">
                <span>Trades</span>
                <span>{dayDetail?.trades?.length ?? 0} entries</span>
              </div>
              <div className="journal-trade-list">
                {dayDetail?.trades?.length ? (
                  dayDetail.trades.map((row) => (
                    <button
                      key={row.trade.trade_id}
                      type="button"
                      className={`journal-trade-card ${row.trade.trade_id === selectedTradeId ? 'is-active' : ''}`}
                      onClick={() => setSelectedTradeId(row.trade.trade_id)}
                    >
                      <div className="journal-trade-card__head">
                        <strong>{row.trade.symbol}</strong>
                        <span className={pnlClass(row.trade.realized_pnl)}>{fmtCurrency(row.trade.realized_pnl)}</span>
                      </div>
                      <div className="journal-trade-card__subline">
                        <span>{fmtDateTimeCompact(row.trade.opened_at)}</span>
                        <span>{fmtNumber(row.trade.qty)} size</span>
                      </div>
                      <div className="journal-trade-card__meta">
                        <span>{row.trade.side}</span>
                        <span>{row.trade.status}</span>
                        <span>{row.journal?.setup_tag || 'unlabeled'}</span>
                        <span>{row.review_count} reviews</span>
                      </div>
                    </button>
                  ))
                ) : (
                  <div className="journal-empty-state">No trades recorded for this day yet.</div>
                )}
              </div>
            </section>
          </div>

          <section className="journal-panel">
            <div className="journal-panel__header">
              <span>Trade Review</span>
              <span>{selectedTradeId || '--'}</span>
            </div>
            {tradeDetail ? (
              <div className="journal-trade-detail">
                <div className="journal-trade-detail__stats">
                  <div>
                    <span>Symbol</span>
                    <strong>{tradeDetail.trade.symbol}</strong>
                  </div>
                  <div>
                    <span>Side</span>
                    <strong>{tradeDetail.trade.side}</strong>
                  </div>
                  <div>
                    <span>Entry</span>
                    <strong>{fmtNumber(tradeDetail.trade.entry_price ?? 0)}</strong>
                  </div>
                  <div>
                    <span>Exit</span>
                    <strong>{fmtNumber(tradeDetail.trade.exit_price ?? 0)}</strong>
                  </div>
                  <div>
                    <span>PnL</span>
                    <strong className={pnlClass(tradeDetail.trade.realized_pnl)}>{fmtCurrency(tradeDetail.trade.realized_pnl)}</strong>
                  </div>
                  <div>
                    <span>Opened</span>
                    <strong>{fmtDateTime(tradeDetail.trade.opened_at)}</strong>
                  </div>
                  <div>
                    <span>Closed</span>
                    <strong>{fmtDateTime(tradeDetail.trade.closed_at)}</strong>
                  </div>
                  <div>
                    <span>Hold</span>
                    <strong>{fmtDuration(tradeDetail.trade.holding_seconds)}</strong>
                  </div>
                </div>

                <div className="journal-trade-detail__grid">
                  <div className="journal-panel journal-panel--nested">
                    <div className="journal-panel__header">
                      <span>Trade Notes</span>
                      <span>{loading.trade ? 'loading...' : 'editable'}</span>
                    </div>
                    <div className="journal-panel__content journal-session-grid">
                      <label className="journal-field">
                        <span>Setup Tag</span>
                        <input value={tradeForm.setup_tag} onChange={(event) => setTradeForm((prev) => ({ ...prev, setup_tag: event.target.value }))} />
                      </label>
                      <label className="journal-field">
                        <span>Confidence (1-5)</span>
                        <input value={tradeForm.confidence} onChange={(event) => setTradeForm((prev) => ({ ...prev, confidence: event.target.value }))} />
                      </label>
                      <label className="journal-field">
                        <span>Emotion</span>
                        <input value={tradeForm.emotion} onChange={(event) => setTradeForm((prev) => ({ ...prev, emotion: event.target.value }))} />
                      </label>
                      <label className="journal-field">
                        <span>Session Tag</span>
                        <input value={tradeForm.session_tag} onChange={(event) => setTradeForm((prev) => ({ ...prev, session_tag: event.target.value }))} />
                      </label>
                      <label className="journal-field">
                        <span>Followed Plan</span>
                        <select value={tradeForm.followed_plan} onChange={(event) => setTradeForm((prev) => ({ ...prev, followed_plan: event.target.value }))}>
                          <option value="">Unspecified</option>
                          <option value="yes">Yes</option>
                          <option value="no">No</option>
                        </select>
                      </label>
                      <label className="journal-field journal-field--wide">
                        <span>Mistake Tags</span>
                        <input
                          value={tradeForm.mistake_tags}
                          onChange={(event) => setTradeForm((prev) => ({ ...prev, mistake_tags: event.target.value }))}
                          placeholder="late-entry, revenge-trade"
                        />
                      </label>
                      <label className="journal-field journal-field--wide">
                        <span>Thesis</span>
                        <textarea value={tradeForm.thesis} onChange={(event) => setTradeForm((prev) => ({ ...prev, thesis: event.target.value }))} />
                      </label>
                      <label className="journal-field journal-field--wide">
                        <span>Invalidation</span>
                        <textarea value={tradeForm.invalidation} onChange={(event) => setTradeForm((prev) => ({ ...prev, invalidation: event.target.value }))} />
                      </label>
                      <label className="journal-field">
                        <span>Stop Price</span>
                        <input
                          value={tradeForm.stop_price}
                          onChange={(event) => setTradeForm((prev) => ({ ...prev, stop_price: event.target.value }))}
                          placeholder="70850"
                        />
                      </label>
                      <label className="journal-field">
                        <span>Target Price</span>
                        <input
                          value={tradeForm.target_price}
                          onChange={(event) => setTradeForm((prev) => ({ ...prev, target_price: event.target.value }))}
                          placeholder="72300"
                        />
                      </label>
                      <label className="journal-field journal-field--wide">
                        <span>Execution Notes</span>
                        <textarea value={tradeForm.notes} onChange={(event) => setTradeForm((prev) => ({ ...prev, notes: event.target.value }))} />
                      </label>
                      <label className="journal-field journal-field--wide">
                        <span>Primary Screenshot Path</span>
                        <input
                          value={tradeForm.screenshot_path}
                          onChange={(event) => setTradeForm((prev) => ({ ...prev, screenshot_path: event.target.value }))}
                          placeholder="captures/2026-03-18/btc-trade-01.png"
                        />
                      </label>
                      <div className="journal-actions">
                        <button type="button" onClick={handleSaveTrade} disabled={loading.savingTrade}>
                          {loading.savingTrade ? 'Saving...' : 'Save Trade Notes'}
                        </button>
                        <button type="button" onClick={handleGenerateSnapshot} disabled={loading.snapshot}>
                          {loading.snapshot ? 'Rendering...' : 'Generate Snapshot'}
                        </button>
                        <button type="button" onClick={handleAutoReview} disabled={loading.autoReview}>
                          {loading.autoReview ? 'Reviewing...' : 'Generate Auto Review'}
                        </button>
                      </div>
                    </div>
                  </div>

                  <div className="journal-panel journal-panel--nested">
                    <div className="journal-panel__header">
                      <span>Attachments & Reviews</span>
                      <span>{tradeDetail.attachments.length} assets / {tradeDetail.reviews.length} reviews</span>
                    </div>
                    <div className="journal-panel__content journal-side-stack">
                      <div className="journal-subsection">
                        <h3>Multi-Timeframe Assets</h3>
                        <div className="journal-attachment-form">
                          <select value={attachmentForm.kind} onChange={(event) => setAttachmentForm((prev) => ({ ...prev, kind: event.target.value }))}>
                            <option value="chart">Chart</option>
                            <option value="snapshot">Snapshot</option>
                            <option value="link">Link</option>
                            <option value="note">Note</option>
                          </select>
                          <input value={attachmentForm.label} onChange={(event) => setAttachmentForm((prev) => ({ ...prev, label: event.target.value }))} placeholder="Label" />
                          <input value={attachmentForm.timeframe} onChange={(event) => setAttachmentForm((prev) => ({ ...prev, timeframe: event.target.value }))} placeholder="Timeframe" />
                          <input value={attachmentForm.uri} onChange={(event) => setAttachmentForm((prev) => ({ ...prev, uri: event.target.value }))} placeholder="Path or URL" />
                          <textarea value={attachmentForm.note} onChange={(event) => setAttachmentForm((prev) => ({ ...prev, note: event.target.value }))} placeholder="Annotation" />
                          <button type="button" onClick={handleAddAttachment} disabled={loading.savingAttachment}>
                            {loading.savingAttachment ? 'Adding...' : 'Add Attachment'}
                          </button>
                        </div>
                        <div className="journal-stack-list">
                          {tradeDetail.attachments.length ? (
                            tradeDetail.attachments.map((attachment) => (
                              <div key={attachment.attachment_id} className="journal-stack-card">
                                <div className="journal-stack-card__head">
                                  <strong>{attachment.label || attachment.kind}</strong>
                                  <span>{attachment.timeframe || '--'}</span>
                                </div>
                                <div className="journal-stack-card__body">
                                  {attachment.uri?.startsWith('data:image/') ? (
                                    <img
                                      className="journal-attachment-preview"
                                      src={attachment.uri}
                                      alt={attachment.label || attachment.kind}
                                    />
                                  ) : (
                                    <span>{attachment.uri || 'No path yet'}</span>
                                  )}
                                  <p>{attachment.note || 'No annotation yet.'}</p>
                                </div>
                              </div>
                            ))
                          ) : (
                            <div className="journal-empty-state">No attachments yet. Add chart paths or annotated snapshots here.</div>
                          )}
                        </div>
                      </div>

                      <div className="journal-subsection">
                        <h3>Automated Reviews</h3>
                        <div className="journal-stack-list">
                          {tradeDetail.reviews.length ? (
                            tradeDetail.reviews.map((review) => (
                              <div key={review.review_id} className="journal-stack-card">
                                <div className="journal-stack-card__head">
                                  <strong>{review.model_name}</strong>
                                  <span>{fmtDateTime(review.created_at)}</span>
                                </div>
                                <div className="journal-stack-card__body">
                                  <p>{review.summary}</p>
                                  <ul className="journal-evidence-list">
                                    {review.evidence.map((evidence, idx) => (
                                      <li key={`${review.review_id}-${evidence.key}-${idx}`}>
                                        <strong>{evidence.key}</strong>: {String(evidence.value ?? '--')}
                                        {evidence.detail ? ` • ${evidence.detail}` : ''}
                                      </li>
                                    ))}
                                  </ul>
                                </div>
                              </div>
                            ))
                          ) : (
                            <div className="journal-empty-state">No generated reviews yet. Run the auto-review to compare this trade against your own baseline.</div>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <div className="journal-empty-state">Select a trade to drill into notes, screenshots, and automated review.</div>
            )}
          </section>
        </section>

        <aside className="journal-analytics">
          <section className="journal-panel">
            <div className="journal-panel__header">
              <span>Equity Curve</span>
              <span>{analytics?.equity_curve?.length ?? 0} days</span>
            </div>
            <div className="journal-panel__content journal-curve-panel">
              {analytics?.equity_curve?.length ? (
                <>
                  <svg className="journal-curve" viewBox="0 0 320 120" preserveAspectRatio="none" aria-label="Equity curve">
                    <defs>
                      <linearGradient id="journalEquityFill" x1="0" x2="0" y1="0" y2="1">
                        <stop offset="0%" stopColor="rgba(59, 130, 246, 0.35)" />
                        <stop offset="100%" stopColor="rgba(59, 130, 246, 0.03)" />
                      </linearGradient>
                    </defs>
                    <polyline
                      fill="none"
                      stroke="rgba(125, 211, 252, 0.95)"
                      strokeWidth="3"
                      points={equityCurvePolyline}
                    />
                  </svg>
                  <div className="journal-curve-panel__footer">
                    <span>Latest cumulative</span>
                    <strong className={pnlClass(analytics.equity_curve[analytics.equity_curve.length - 1]?.cumulative_pnl ?? 0)}>
                      {fmtCurrency(analytics.equity_curve[analytics.equity_curve.length - 1]?.cumulative_pnl ?? 0)}
                    </strong>
                  </div>
                </>
              ) : (
                <div className="journal-empty-state">Closed trades will start plotting here once the journal has history.</div>
              )}
            </div>
          </section>

          <section className="journal-panel">
            <div className="journal-panel__header">
              <span>Playbook Insights</span>
              <span>{analytics?.playbook_insights?.length ?? 0}</span>
            </div>
            <div className="journal-stack-list">
              {analytics?.playbook_insights?.length ? (
                analytics.playbook_insights.map((insight) => (
                  <div key={insight.title} className={`journal-insight-card journal-insight-card--${insight.tone}`}>
                    <strong>{insight.title}</strong>
                    <p>{insight.detail}</p>
                    <div className="journal-chip-row">
                      {insight.evidence.map((item) => (
                        <span key={item} className="journal-chip">
                          {item}
                        </span>
                      ))}
                    </div>
                  </div>
                ))
              ) : (
                <div className="journal-empty-state">Add more labeled trades to unlock playbook mining.</div>
              )}
            </div>
          </section>

          <section className="journal-panel">
            <div className="journal-panel__header">
              <span>Setup Performance</span>
              <span>{analytics?.setup_expectancy?.length ?? 0}</span>
            </div>
            <div className="journal-table">
              {analytics?.setup_expectancy?.length ? (
                analytics.setup_expectancy.map((row) => (
                  <div key={row.label} className="journal-table__row">
                    <span>{row.label}</span>
                    <span>{row.trade_count}</span>
                    <span>{fmtPercent(row.win_rate)}</span>
                    <span className={pnlClass(row.avg_realized_pnl)}>{fmtCurrency(row.avg_realized_pnl)}</span>
                  </div>
                ))
              ) : (
                <div className="journal-empty-state">Setup expectancy appears here once trades have tags and closed outcomes.</div>
              )}
            </div>
          </section>

          <section className="journal-panel">
            <div className="journal-panel__header">
              <span>Best Days</span>
              <span>{analytics?.weekday_heatmap?.length ?? 0}</span>
            </div>
            <div className="journal-heatmap">
              {analytics?.weekday_heatmap?.length ? (
                analytics.weekday_heatmap.map((row) => (
                  <div key={row.label} className="journal-heatmap__cell">
                    <strong>{row.label}</strong>
                    <span>{row.trade_count} trades</span>
                    <span>{fmtPercent(row.win_rate)}</span>
                    <span className={pnlClass(row.net_realized_pnl)}>{fmtCurrency(row.net_realized_pnl)}</span>
                  </div>
                ))
              ) : (
                <div className="journal-empty-state">Weekday strength will populate as the journal history grows.</div>
              )}
            </div>
          </section>
        </aside>
      </main>
    </div>
  )
}
