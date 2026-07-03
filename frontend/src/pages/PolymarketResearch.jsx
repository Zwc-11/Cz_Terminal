import { useMemo, useState } from 'react'
import { postPolymarketOptimize, postPolymarketRun } from '../api/client'
import { useSettings } from '../state/settingsContext'
import { useToast } from '../state/toastContext'
import './PolymarketResearch.css'

const DEFAULT_K_VALUES = '0,1,2,3,4,5,6,7,8,9,10,11,12,13,14'

const parseList = (value, castFn) =>
  value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => castFn(item))
    .filter((item) => Number.isFinite(item))

const formatPercent = (value) =>
  Number.isFinite(value) ? `${(value * 100).toFixed(2)}%` : '--'

const formatNumber = (value, digits = 4) =>
  Number.isFinite(value) ? value.toFixed(digits) : '--'

const buildHeatmap = (ranked) => {
  const rows = ranked || []
  const grid = new Map()
  const ks = new Set()
  const thresholds = new Set()
  rows.forEach((row) => {
    if (typeof row?.k !== 'number') {
      return
    }
    const minBody = Number(row.min_body_bps)
    if (!Number.isFinite(minBody)) {
      return
    }
    const uplift = Number(row?.train?.accuracy_uplift)
    if (!Number.isFinite(uplift)) {
      return
    }
    const key = `${row.k}|${minBody}`
    const prev = grid.get(key)
    if (prev === undefined || uplift > prev) {
      grid.set(key, uplift)
    }
    ks.add(row.k)
    thresholds.add(minBody)
  })
  const kValues = Array.from(ks).sort((a, b) => a - b)
  const thresholdValues = Array.from(thresholds).sort((a, b) => a - b)
  return { grid, kValues, thresholdValues }
}

const colorForValue = (value, min, max) => {
  if (!Number.isFinite(value) || !Number.isFinite(min) || !Number.isFinite(max) || min === max) {
    return 'rgba(148, 163, 184, 0.2)'
  }
  const t = Math.min(1, Math.max(0, (value - min) / (max - min)))
  const hue = 210 - t * 120
  return `hsl(${hue}, 70%, 45%)`
}

export default function PolymarketResearch() {
  const { settings } = useSettings()
  const { notify } = useToast()
  const [runConfig, setRunConfig] = useState({
    symbol: settings.symbol || 'BTCUSDT',
    start: '2025-11-01',
    end: '2025-12-26',
    k: 0,
    min_body_bps: 0,
    min_volume_quantile: 0,
    weekday_mode: 'utc_weekend',
    require_full_window: true
  })
  const [optConfig, setOptConfig] = useState({
    symbol: settings.symbol || 'BTCUSDT',
    start: '2025-11-01',
    end: '2025-12-26',
    k_values: DEFAULT_K_VALUES,
    min_body_bps_values: '0',
    min_volume_quantile_values: '0',
    weekday_mode: 'utc_weekend',
    require_full_window: true,
    train_end: ''
  })
  const [runResult, setRunResult] = useState(null)
  const [optResult, setOptResult] = useState(null)
  const [runBusy, setRunBusy] = useState(false)
  const [optBusy, setOptBusy] = useState(false)

  const heatmap = useMemo(() => buildHeatmap(optResult?.ranked || []), [optResult])

  const heatmapRange = useMemo(() => {
    const values = Array.from(heatmap.grid.values())
    if (!values.length) {
      return { min: 0, max: 1 }
    }
    return {
      min: Math.min(...values),
      max: Math.max(...values)
    }
  }, [heatmap])

  const handleRun = async () => {
    setRunBusy(true)
    try {
      const payload = {
        ...runConfig,
        k: Number(runConfig.k),
        min_body_bps: Number(runConfig.min_body_bps),
        min_volume_quantile: Number(runConfig.min_volume_quantile)
      }
      const result = await postPolymarketRun(payload)
      setRunResult(result)
    } catch (error) {
      notify(error?.message || 'Failed to run research backtest')
    } finally {
      setRunBusy(false)
    }
  }

  const handleOptimize = async () => {
    setOptBusy(true)
    try {
      const payload = {
        symbol: optConfig.symbol,
        start: optConfig.start,
        end: optConfig.end,
        k_values: parseList(optConfig.k_values, Number),
        min_body_bps_values: parseList(optConfig.min_body_bps_values, Number),
        min_volume_quantile_values: parseList(optConfig.min_volume_quantile_values, Number),
        weekday_mode: optConfig.weekday_mode,
        require_full_window: Boolean(optConfig.require_full_window),
        train_end: optConfig.train_end || undefined
      }
      const result = await postPolymarketOptimize(payload)
      setOptResult(result)
    } catch (error) {
      notify(error?.message || 'Failed to run optimizer')
    } finally {
      setOptBusy(false)
    }
  }

  const runSegments = runResult?.segments || {}
  const segmentKeys = Object.keys(runSegments)
  const probabilitySegment = runSegments.ALL || runSegments.WEEKEND_ONLY || null

  return (
    <div className="research-page">
      <header className="research-header">
        <div>
          <h1>Polymarket 15m Research</h1>
          <p className="research-subtitle">
            Conditional probability study for 15-minute direction using k-th 1m candle.
          </p>
        </div>
        <div className="research-header__meta monospace">
          <div>Backend: {settings.backendUrl}</div>
          <div>Symbol: {runConfig.symbol}</div>
        </div>
      </header>

      <section className="research-grid">
        <div className="research-card">
          <h2>Single Run</h2>
          <div className="research-form">
            <label>
              Symbol
              <input
                value={runConfig.symbol}
                onChange={(event) => setRunConfig({ ...runConfig, symbol: event.target.value })}
              />
            </label>
            <label>
              Start
              <input
                value={runConfig.start}
                onChange={(event) => setRunConfig({ ...runConfig, start: event.target.value })}
              />
            </label>
            <label>
              End
              <input
                value={runConfig.end}
                onChange={(event) => setRunConfig({ ...runConfig, end: event.target.value })}
              />
            </label>
            <label>
              k (0-14)
              <input
                type="number"
                min="0"
                max="14"
                value={runConfig.k}
                onChange={(event) => setRunConfig({ ...runConfig, k: event.target.value })}
              />
            </label>
            <label>
              Min Body (bps)
              <input
                type="number"
                step="0.1"
                value={runConfig.min_body_bps}
                onChange={(event) => setRunConfig({ ...runConfig, min_body_bps: event.target.value })}
              />
            </label>
            <label>
              Min Volume Quantile
              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                value={runConfig.min_volume_quantile}
                onChange={(event) => setRunConfig({ ...runConfig, min_volume_quantile: event.target.value })}
              />
            </label>
            <label>
              Weekday Mode
              <select
                value={runConfig.weekday_mode}
                onChange={(event) => setRunConfig({ ...runConfig, weekday_mode: event.target.value })}
              >
                <option value="utc_weekend">UTC Weekend</option>
                <option value="ny_weekend">NY Weekend</option>
                <option value="cme_closed">CME Closed</option>
              </select>
            </label>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={runConfig.require_full_window}
                onChange={(event) =>
                  setRunConfig({ ...runConfig, require_full_window: event.target.checked })
                }
              />
              Require full 15m window
            </label>
          </div>
          <button type="button" className="research-button" onClick={handleRun} disabled={runBusy}>
            {runBusy ? 'Running…' : 'Run Backtest'}
          </button>
        </div>

        <div className="research-card">
          <h2>Probability Snapshot</h2>
          {probabilitySegment ? (
            <div className="research-prob">
              <div className="prob-row">
                <span>Baseline 15m green</span>
                <span>{formatPercent(probabilitySegment.baseline_green)}</span>
              </div>
              <div className="prob-row">
                <span>P(15m green | k green)</span>
                <span>{formatPercent(probabilitySegment.p_green_given_green)}</span>
              </div>
              <div className="prob-row">
                <span>P(15m red | k red)</span>
                <span>{formatPercent(probabilitySegment.p_red_given_red)}</span>
              </div>
              <div className="prob-row">
                <span>Accuracy uplift</span>
                <span>{formatPercent(probabilitySegment.accuracy_uplift)}</span>
              </div>
              <div className="prob-row">
                <span>p-value</span>
                <span>{formatNumber(probabilitySegment.uplift_p_value, 4)}</span>
              </div>
            </div>
          ) : (
            <div className="empty">Run a backtest to see probabilities.</div>
          )}
        </div>
      </section>

      <section className="research-card">
        <h2>Segments</h2>
        {segmentKeys.length ? (
          <div className="research-table">
            <div className="research-table__row header">
              <span>Segment</span>
              <span>N</span>
              <span>Accuracy</span>
              <span>Balanced Acc</span>
              <span>P(green|green)</span>
              <span>P(red|red)</span>
              <span>Baseline</span>
              <span>Uplift</span>
              <span>p-value</span>
            </div>
            {segmentKeys.map((key) => {
              const seg = runSegments[key] || {}
              return (
                <div key={key} className="research-table__row">
                  <span>{key}</span>
                  <span>{seg.n ?? 0}</span>
                  <span>{formatPercent(seg.accuracy)}</span>
                  <span>{formatPercent(seg.balanced_accuracy)}</span>
                  <span>{formatPercent(seg.p_green_given_green)}</span>
                  <span>{formatPercent(seg.p_red_given_red)}</span>
                  <span>{formatPercent(seg.baseline_green)}</span>
                  <span>{formatPercent(seg.accuracy_uplift)}</span>
                  <span>{formatNumber(seg.uplift_p_value, 4)}</span>
                </div>
              )
            })}
          </div>
        ) : (
          <div className="empty">No segments computed yet.</div>
        )}
      </section>

      <section className="research-card">
        <div className="research-card__header">
          <h2>Optimizer</h2>
          <button type="button" className="research-button" onClick={handleOptimize} disabled={optBusy}>
            {optBusy ? 'Optimizing…' : 'Run Optimize'}
          </button>
        </div>
        <div className="research-form research-form--optimizer">
          <label>
            Symbol
            <input
              value={optConfig.symbol}
              onChange={(event) => setOptConfig({ ...optConfig, symbol: event.target.value })}
            />
          </label>
          <label>
            Start
            <input
              value={optConfig.start}
              onChange={(event) => setOptConfig({ ...optConfig, start: event.target.value })}
            />
          </label>
          <label>
            End
            <input
              value={optConfig.end}
              onChange={(event) => setOptConfig({ ...optConfig, end: event.target.value })}
            />
          </label>
          <label>
            k values
            <input
              value={optConfig.k_values}
              onChange={(event) => setOptConfig({ ...optConfig, k_values: event.target.value })}
            />
          </label>
          <label>
            Min body bps values
            <input
              value={optConfig.min_body_bps_values}
              onChange={(event) => setOptConfig({ ...optConfig, min_body_bps_values: event.target.value })}
            />
          </label>
          <label>
            Min volume quantile values
            <input
              value={optConfig.min_volume_quantile_values}
              onChange={(event) =>
                setOptConfig({ ...optConfig, min_volume_quantile_values: event.target.value })
              }
            />
          </label>
          <label>
            Weekday Mode
            <select
              value={optConfig.weekday_mode}
              onChange={(event) => setOptConfig({ ...optConfig, weekday_mode: event.target.value })}
            >
              <option value="utc_weekend">UTC Weekend</option>
              <option value="ny_weekend">NY Weekend</option>
              <option value="cme_closed">CME Closed</option>
            </select>
          </label>
          <label>
            Train end (optional)
            <input
              placeholder="YYYY-MM-DD"
              value={optConfig.train_end}
              onChange={(event) => setOptConfig({ ...optConfig, train_end: event.target.value })}
            />
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={optConfig.require_full_window}
              onChange={(event) =>
                setOptConfig({ ...optConfig, require_full_window: event.target.checked })
              }
            />
            Require full 15m window
          </label>
        </div>

        <div className="research-heatmap">
          {heatmap.kValues.length ? (
            <>
              <div className="heatmap-grid" style={{ gridTemplateColumns: `repeat(${heatmap.kValues.length + 1}, 1fr)` }}>
                <div className="heatmap-cell header">min_body_bps \\ k</div>
                {heatmap.kValues.map((k) => (
                  <div key={`k-${k}`} className="heatmap-cell header">
                    {k}
                  </div>
                ))}
                {heatmap.thresholdValues.map((threshold) => (
                  <div
                    key={`row-${threshold}`}
                    className="heatmap-row"
                    style={{ display: 'contents' }}
                  >
                    <div className="heatmap-cell header">{threshold}</div>
                    {heatmap.kValues.map((k) => {
                      const value = heatmap.grid.get(`${k}|${threshold}`)
                      return (
                        <div
                          key={`cell-${k}-${threshold}`}
                          className="heatmap-cell"
                          style={{ background: colorForValue(value, heatmapRange.min, heatmapRange.max) }}
                          title={Number.isFinite(value) ? value.toFixed(4) : 'n/a'}
                        >
                          {Number.isFinite(value) ? value.toFixed(3) : '--'}
                        </div>
                      )
                    })}
                  </div>
                ))}
              </div>
              <p className="heatmap-note">
                Heatmap shows max train accuracy uplift for each (k, min_body_bps) across volume quantiles.
              </p>
            </>
          ) : (
            <div className="empty">Run optimizer to see heatmap.</div>
          )}
        </div>

        <div className="research-table research-table--optimizer">
          <div className="research-table__row header">
            <span>k</span>
            <span>Min Body</span>
            <span>Min Vol Q</span>
            <span>Train Acc</span>
            <span>Train Uplift</span>
            <span>Test Acc</span>
            <span>Test Uplift</span>
          </div>
          {(optResult?.ranked || []).slice(0, 12).map((row, idx) => (
            <div key={`${row.k}-${idx}`} className="research-table__row">
              <span>{row.k}</span>
              <span>{row.min_body_bps}</span>
              <span>{row.min_volume_quantile}</span>
              <span>{formatPercent(row?.train?.accuracy)}</span>
              <span>{formatPercent(row?.train?.accuracy_uplift)}</span>
              <span>{formatPercent(row?.test?.accuracy)}</span>
              <span>{formatPercent(row?.test?.accuracy_uplift)}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
