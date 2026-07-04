import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  fetchRuns,
  fetchRunDetail,
  fetchRunEquity,
  fetchRunBlotter
} from '../api/client'
import './RunsExplorer.css'

const fmt = (value) => {
  if (value === null || value === undefined) {
    return '-'
  }
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value.toLocaleString(undefined, { maximumFractionDigits: 6 }) : String(value)
  }
  if (typeof value === 'object') {
    return JSON.stringify(value)
  }
  return String(value)
}

function KeyValueTable({ title, rows }) {
  const entries = Object.entries(rows || {})
  if (entries.length === 0) {
    return null
  }
  return (
    <div className="runs-detail__block">
      <h3 className="runs-detail__heading">{title}</h3>
      <table className="runs-kv">
        <tbody>
          {entries.map(([key, value]) => (
            <tr key={key}>
              <td className="runs-kv__key">{key}</td>
              <td className="runs-kv__val">{fmt(value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function equitySummary(rows) {
  if (!rows || rows.length === 0) {
    return null
  }
  const values = rows.map((row) => Number(row.equity)).filter((v) => Number.isFinite(v))
  if (values.length === 0) {
    return null
  }
  return {
    points: rows.length,
    start: values[0],
    end: values[values.length - 1],
    min: Math.min(...values),
    max: Math.max(...values)
  }
}

export default function RunsExplorer() {
  const [runs, setRuns] = useState([])
  const [selected, setSelected] = useState(null)
  const [detail, setDetail] = useState(null)
  const [equity, setEquity] = useState([])
  const [blotter, setBlotter] = useState([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const loadRuns = useCallback(async () => {
    setError('')
    try {
      setRuns(await fetchRuns())
    } catch (err) {
      setError(err?.message || 'Failed to load runs')
    }
  }, [])

  useEffect(() => {
    loadRuns()
  }, [loadRuns])

  const openRun = useCallback(async (runId) => {
    setSelected(runId)
    setLoading(true)
    setError('')
    try {
      const [runDetail, eq, bl] = await Promise.all([
        fetchRunDetail(runId),
        fetchRunEquity(runId).catch(() => ({ rows: [] })),
        fetchRunBlotter(runId).catch(() => [])
      ])
      setDetail(runDetail)
      setEquity(eq?.rows || [])
      setBlotter(Array.isArray(bl) ? bl : [])
    } catch (err) {
      setError(err?.message || 'Failed to load run')
      setDetail(null)
    } finally {
      setLoading(false)
    }
  }, [])

  const summary = equitySummary(equity)
  const config = detail?.config || {}

  return (
    <div className="runs-explorer">
      <div className="runs-nav">
        <Link className="runs-nav__button" to="/">TERM / Workspace</Link>
        <Link className="runs-nav__button" to="/backtest">BTST / Backtesting</Link>
        <button type="button" className="runs-nav__button" onClick={loadRuns}>
          Refresh
        </button>
      </div>

      <h2 className="runs-title">Run Registry &mdash; Provenance Explorer</h2>
      {error ? <div className="runs-error">{error}</div> : null}

      <div className="runs-layout">
        <div className="runs-list" role="list">
          <div className="runs-list__header">Runs ({runs.length})</div>
          {runs.length === 0 ? (
            <div className="runs-empty">No persisted runs yet.</div>
          ) : (
            runs.map((run) => (
              <button
                type="button"
                role="listitem"
                key={run.run_id}
                className={`runs-list__item${run.run_id === selected ? ' is-active' : ''}`}
                onClick={() => openRun(run.run_id)}
              >
                <span className="runs-list__id">{run.run_id}</span>
                <span className="runs-list__meta">
                  {(run.type || '?')} &middot; {(run.symbol || '-')} {(run.tf || '')}
                </span>
                <span className="runs-list__created">{run.created_at || ''}</span>
              </button>
            ))
          )}
        </div>

        <div className="runs-detail">
          {!selected ? (
            <div className="runs-empty">Select a run to view its provenance and metrics.</div>
          ) : loading ? (
            <div className="runs-empty">Loading&hellip;</div>
          ) : detail ? (
            <>
              <div className="runs-detail__block">
                <h3 className="runs-detail__heading">Run {detail.run_id}</h3>
                <code className="runs-replay">czt runs-show {detail.run_id}</code>
              </div>
              <KeyValueTable
                title="Provenance"
                rows={{
                  kind: config.kind,
                  strategy: config.strategy,
                  created_at: config.created_at,
                  code_version: config.code_version
                }}
              />
              <KeyValueTable title="Parameters" rows={config.params} />
              <KeyValueTable title="Data manifest" rows={config.data} />
              <KeyValueTable title="Metrics" rows={detail.metrics} />
              {summary ? <KeyValueTable title="Equity" rows={summary} /> : null}
              {blotter.length > 0 ? (
                <div className="runs-detail__block">
                  <h3 className="runs-detail__heading">Blotter ({blotter.length})</h3>
                  <table className="runs-blotter">
                    <thead>
                      <tr>
                        <th>ts</th>
                        <th>side</th>
                        <th>qty</th>
                        <th>price</th>
                        <th>fee</th>
                        <th>pnl</th>
                      </tr>
                    </thead>
                    <tbody>
                      {blotter.slice(0, 100).map((row, idx) => (
                        <tr key={`${row.ts}-${idx}`}>
                          <td>{fmt(row.ts)}</td>
                          <td>{fmt(row.side)}</td>
                          <td>{fmt(row.qty)}</td>
                          <td>{fmt(row.price)}</td>
                          <td>{fmt(row.fee)}</td>
                          <td>{fmt(row.pnl)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </>
          ) : (
            <div className="runs-empty">Run not found.</div>
          )}
        </div>
      </div>
    </div>
  )
}
