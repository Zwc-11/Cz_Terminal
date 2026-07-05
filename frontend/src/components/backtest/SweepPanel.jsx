import { useEffect, useMemo, useState, useCallback, useRef } from 'react'
import Plot from 'react-plotly.js'
import { streamOptimizeGrid, streamReplaySweep } from '../../api/client'
import { optimizeStreamEventSchema } from '../../api/schemas'
import { useStrategyContext } from '../../state/strategyContext'
import VirtualizedResultsTable from './VirtualizedResultsTable'
import './SweepPanel.css'
import './VirtualizedResultsTable.css'

const METRICS = {
  sharpe: { label: 'Sharpe', direction: 'max' },
  total_return: { label: 'Total Return', direction: 'max' },
  max_drawdown: { label: 'Max Drawdown', direction: 'min' },
  profit_factor: { label: 'Profit Factor', direction: 'max' },
  win_rate: { label: 'Win Rate', direction: 'max' }
}

const formatMetricValue = (value) => {
  if (value === null || value === undefined || Number.isNaN(value)) return '--'
  return Number(value).toFixed(2)
}

const toValueString = (value) => {
  if (value === null || value === undefined) return ''
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  return String(value)
}

const normalizeBoolValue = (param, value) => {
  if (param?.type !== 'bool') return value
  if (value === 0) return false
  if (value === 1) return true
  return value
}

const normalizeBoolList = (param, values) => {
  if (param?.type !== 'bool') return values
  return values
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => {
      const lowered = item.toLowerCase()
      if (['1', 'true', 'yes'].includes(lowered)) return 'true'
      if (['0', 'false', 'no'].includes(lowered)) return 'false'
      return item
    })
    .join(',')
}

const buildDefaultValues = (param) => {
  if (Array.isArray(param?.sweep) && param.sweep.length > 0) {
    return param.sweep.map((value) => toValueString(normalizeBoolValue(param, value))).join(',')
  }
  if (param?.default !== undefined && param?.default !== null) {
    return toValueString(normalizeBoolValue(param, param.default))
  }
  return ''
}

const buildParamValues = (schemaParams, prevValues) => {
  const prevMap = new Map(prevValues.map((item) => [item.name, item.values]))
  return schemaParams.map((param) => ({
    name: param.name,
    type: param.type,
    values: normalizeBoolList(param, prevMap.get(param.name) ?? buildDefaultValues(param))
  }))
}

const parseInputValues = (values, type) => {
  return values
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => {
      if (type === 'bool') {
        const lowered = item.toLowerCase()
        if (['true', '1', 'yes'].includes(lowered)) return true
        if (['false', '0', 'no'].includes(lowered)) return false
        return null
      }
      if (type === 'int') {
        const parsed = Number.parseInt(item, 10)
        return Number.isNaN(parsed) ? null : parsed
      }
      if (type === 'float') {
        const parsed = Number.parseFloat(item)
        return Number.isNaN(parsed) ? null : parsed
      }
      return item
    })
    .filter((value) => value !== null)
}

// Downsample surface grid for large datasets
const downsampleSurface = (surface, maxPoints = 50) => {
  if (!surface?.z || surface.z.length <= maxPoints) return surface
  const zLen = surface.z.length
  const xLen = surface.x?.length || zLen
  const step = Math.ceil(Math.max(zLen, xLen) / maxPoints)

  const newZ = []
  const newY = []
  for (let i = 0; i < zLen; i += step) {
    const row = surface.z[i]
    if (Array.isArray(row)) {
      const newRow = []
      for (let j = 0; j < row.length; j += step) {
        newRow.push(row[j])
      }
      newZ.push(newRow)
    } else {
      newZ.push(row)
    }
    if (surface.y?.[i] !== undefined) newY.push(surface.y[i])
  }

  const newX = []
  if (surface.x) {
    for (let j = 0; j < surface.x.length; j += step) {
      newX.push(surface.x[j])
    }
  }

  return { ...surface, x: newX, y: newY, z: newZ }
}

const MAX_CLIENT_COMBOS = 20000
const LARGE_SWEEP_WARN = 5000

const sortAxisValues = (values) => {
  return [...values].sort((a, b) => {
    const aNum = Number(a)
    const bNum = Number(b)
    if (!Number.isNaN(aNum) && !Number.isNaN(bNum)) {
      return aNum - bNum
    }
    return String(a).localeCompare(String(b))
  })
}

const buildGridFromResults = (rows, axisA, axisB, metricKey) => {
  if (!axisA || !axisB || axisA === axisB) return null
  const xSet = new Set()
  const ySet = new Set()
  const lookup = new Map()

  rows.forEach((row) => {
    const x = row[axisA]
    const y = row[axisB]
    const z = row[metricKey]
    if (x !== undefined && y !== undefined) {
      xSet.add(x)
      ySet.add(y)
      lookup.set(`${x}|${y}`, z)
    }
  })

  const xValues = sortAxisValues(Array.from(xSet))
  const yValues = sortAxisValues(Array.from(ySet))
  const z = yValues.map((y) => (
    xValues.map((x) => {
      const value = lookup.get(`${x}|${y}`)
      return value !== undefined ? Number(value) : null
    })
  ))

  return {
    kind: 'surface',
    x: xValues,
    y: yValues,
    z,
    axis: { x: axisA, y: axisB }
  }
}

// Loading Spinner Component
function LoadingSpinner({ message = 'Running optimization...' }) {
  return (
    <div className="sweep-panel__loading">
      <div className="sweep-panel__spinner" />
      <div className="sweep-panel__loading-text">{message}</div>
    </div>
  )
}

export default function SweepPanel({ config, onSelectRun, fullWidth = false, mode = 'bar' }) {
  const { schema, source, language } = useStrategyContext()

  // Memoize schemaParams to prevent infinite loop - the || [] fallback creates new array each render
  const schemaParams = useMemo(() => schema?.params || [], [schema?.params])
  const [paramList, setParamList] = useState(() => buildParamValues(schemaParams, []))
  const [axisA, setAxisA] = useState('')
  const [axisB, setAxisB] = useState('')
  const [metricKey, setMetricKey] = useState('sharpe')
  const [viewMode, setViewMode] = useState('heatmap')
  const [quality, setQuality] = useState('med')
  const [engineMode, setEngineMode] = useState('fast')
  const [results, setResults] = useState([])
  const [best, setBest] = useState(null)
  const [mostRobust, setMostRobust] = useState(null)
  const [isLoading, setIsLoading] = useState(false)
  const [status, setStatus] = useState('')
  const [progressState, setProgressState] = useState({
    total: 0,
    completed: 0,
    pct: 0,
    startedAt: null,
    lastUpdateAt: null
  })
  const [nowTs, setNowTs] = useState(Date.now())
  const [searchTerm, setSearchTerm] = useState('')
  const [sortKey, setSortKey] = useState('sharpe')
  const [sortDir, setSortDir] = useState('desc')
  const [surfaceWarning, setSurfaceWarning] = useState('')

  const abortRef = useRef(null)
  const requestIdRef = useRef(0)
  const pendingRunsRef = useRef([])
  const flushTimeoutRef = useRef(null)

  const flushPendingRuns = useCallback(() => {
    if (!pendingRunsRef.current.length) {
      return
    }
    const batch = pendingRunsRef.current
    pendingRunsRef.current = []
    setResults((prev) => [...prev, ...batch])
  }, [])

  const scheduleFlush = useCallback(() => {
    if (flushTimeoutRef.current) {
      return
    }
    flushTimeoutRef.current = setTimeout(() => {
      flushTimeoutRef.current = null
      flushPendingRuns()
    }, 150)
  }, [flushPendingRuns])

  useEffect(() => {
    if (!isLoading) {
      return
    }
    const interval = setInterval(() => {
      setNowTs(Date.now())
    }, 1000)
    return () => clearInterval(interval)
  }, [isLoading])

  const formatEta = useCallback((completed, total, startedAt) => {
    if (!startedAt || !total || !completed) return '--'
    const elapsed = (nowTs - startedAt) / 1000
    if (!Number.isFinite(elapsed) || elapsed <= 0) return '--'
    const rate = completed / elapsed
    if (!Number.isFinite(rate) || rate <= 0) return '--'
    const remaining = Math.max((total - completed) / rate, 0)
    const hours = Math.floor(remaining / 3600)
    const minutes = Math.floor((remaining % 3600) / 60)
    const seconds = Math.floor(remaining % 60)
    if (hours > 0) {
      return `${hours}h ${String(minutes).padStart(2, '0')}m`
    }
    return `${minutes}m ${String(seconds).padStart(2, '0')}s`
  }, [nowTs])

  const progressMeta = useMemo(() => {
    const { total, completed, pct, startedAt, lastUpdateAt } = progressState
    const ageSec = lastUpdateAt ? Math.max(0, Math.floor((nowTs - lastUpdateAt) / 1000)) : null
    const eta = formatEta(completed, total, startedAt)
    return {
      total,
      completed,
      pct: Number.isFinite(pct) ? pct : 0,
      ageSec,
      eta
    }
  }, [formatEta, nowTs, progressState])

  useEffect(() => {
    setParamList((prev) => buildParamValues(schemaParams, prev))
  }, [schemaParams])

  useEffect(() => {
    return () => {
      if (flushTimeoutRef.current) {
        clearTimeout(flushTimeoutRef.current)
        flushTimeoutRef.current = null
      }
    }
  }, [])

  const axisOptions = useMemo(
    () => schemaParams.map((param) => param.name),
    [schemaParams]
  )

  useEffect(() => {
    if (!axisOptions.length) {
      if (axisA !== '') setAxisA('')
      if (axisB !== '') setAxisB('')
      return
    }
    const nextAxisA = axisOptions.includes(axisA) ? axisA : axisOptions[0]
    let nextAxisB = axisOptions.includes(axisB) ? axisB : ''
    if (axisOptions.length < 2) {
      nextAxisB = ''
    } else if (!nextAxisB || nextAxisB === nextAxisA) {
      nextAxisB = axisOptions.find((name) => name !== nextAxisA) || ''
    }
    if (nextAxisA !== axisA) setAxisA(nextAxisA)
    if (nextAxisB !== axisB) setAxisB(nextAxisB)
  }, [axisOptions, axisA, axisB])

  useEffect(() => {
    setBest(null)
    setMostRobust(null)
  }, [metricKey])

  useEffect(() => {
    if (viewMode === 'surface' && results.length > 250) {
      setSurfaceWarning('Large sweep detected. 3D view is downsampled for performance.')
    } else {
      setSurfaceWarning('')
    }
  }, [viewMode, results.length])

  const metricMeta = METRICS[metricKey]

  const bestRow = useMemo(() => {
    if (!results.length) return null
    if (best) return best
    const direction = metricMeta?.direction || 'max'
    return results.reduce((acc, row) => {
      if (!acc) return row
      const value = Number(row[metricKey])
      const bestValue = Number(acc[metricKey])
      if (Number.isNaN(value)) return acc
      if (Number.isNaN(bestValue)) return row
      if (direction === 'min') return value < bestValue ? row : acc
      return value > bestValue ? row : acc
    }, null)
  }, [results, metricKey, metricMeta, best])

  const displayResults = useMemo(() => {
    let filtered = results
    if (searchTerm.trim()) {
      const term = searchTerm.toLowerCase()
      filtered = results.filter((row) =>
        schemaParams.some((p) => String(row[p.name]).toLowerCase().includes(term)) ||
        String(row.combo_id ?? '').toLowerCase().includes(term)
      )
    }
    const sorted = [...filtered].sort((a, b) => {
      const aVal = Number(a[sortKey]) || 0
      const bVal = Number(b[sortKey]) || 0
      return sortDir === 'desc' ? bVal - aVal : aVal - bVal
    })
    return sorted
  }, [results, searchTerm, sortKey, sortDir, schemaParams])

  const updateParamValues = useCallback((name, values) => {
    setParamList((prev) => prev.map((param) => (param.name === name ? { ...param, values } : param)))
  }, [])

  const handleSort = useCallback((key) => {
    setSortKey((prevKey) => {
      if (prevKey === key) {
        setSortDir((prevDir) => (prevDir === 'desc' ? 'asc' : 'desc'))
        return key
      }
      const metric = METRICS[key]
      setSortDir(metric?.direction === 'min' ? 'asc' : 'desc')
      return key
    })
  }, [])

  const handleRun = async () => {
    if (!config.start || !config.end) {
      setStatus('Set start/end before running sweep')
      return
    }
    if (!schemaParams.length) {
      setStatus('No params detected. Add @param annotations.')
      return
    }

    if (axisOptions.length >= 2 && (!axisA || !axisB || axisA === axisB)) {
      setStatus('Select two different parameters for Axis A and B')
      return
    }

    const paramsPayload = paramList.map((param) => ({
      name: param.name,
      values: parseInputValues(param.values, param.type)
    }))
    if (paramsPayload.some((param) => param.values.length === 0)) {
      setStatus('Provide value lists for all parameters')
      return
    }

    const totalCombos = paramsPayload.reduce((acc, p) => acc * p.values.length, 1)
    if (totalCombos > MAX_CLIENT_COMBOS) {
      setStatus(`Sweep too large (${totalCombos} combos). Reduce grid size.`)
      return
    }
    if (totalCombos > LARGE_SWEEP_WARN) {
      const proceed = window.confirm(`Run ${totalCombos} combos? This may take a while.`)
      if (!proceed) {
        return
      }
    }
    if (viewMode === 'surface' && totalCombos > 2500) {
      setViewMode('heatmap')
      setSurfaceWarning('3D view disabled for large sweeps. Switch to Heatmap.')
    }

    if (abortRef.current) {
      abortRef.current.abort()
    }
    const controller = new AbortController()
    abortRef.current = controller
    const requestId = requestIdRef.current + 1
    requestIdRef.current = requestId

      setIsLoading(true)
      setStatus(`Running ${totalCombos} combinations...`)
      setBest(null)
      setMostRobust(null)
      setResults([])
      pendingRunsRef.current = []
      setProgressState({
        total: totalCombos,
        completed: 0,
        pct: 0,
        startedAt: Date.now(),
        lastUpdateAt: Date.now()
      })

    try {
      const isReplay = mode === 'replay'
          const payload = isReplay
        ? {
          strategy_source: source || '',
          language: language || 'python',
          dataset: {
            symbol: config.symbol,
            start: config.start,
            end: config.end,
            timeframe: config.decisionInterval || config.tf || config.barInterval || '1m'
          },
          mode: 'auto',
          metric: metricKey,
          params: paramsPayload,
          bar_interval: config.barInterval || config.tf || '1m',
          fees_bps: Number(config.feesBps) || 2,
          max_leverage: Number(config.maxLeverage) || 1,
          position_mode: config.positionMode || 'net',
          maker_fee_bps: config.makerFeeBps !== undefined ? Number(config.makerFeeBps) : undefined,
          taker_fee_bps: config.takerFeeBps !== undefined ? Number(config.takerFeeBps) : undefined,
          fill_model: config.fillModel || 'conservative',
          queue_alpha: Number(config.queueAlpha) || 0.6,
          latency_ms: Number(config.latencyMs) || 0,
          seed: Number(config.seed) || 42,
          deterministic: config.deterministic !== false
        }
        : {
          strategy_source: source || '',
          language: language || 'python',
          dataset: {
            symbol: config.symbol,
            start: config.start,
            end: config.end,
            timeframe: config.tf
          },
          metric: metricKey,
          params: paramsPayload,
          axis: axisOptions.length >= 2 ? { x: axisA, y: axisB } : null,
          engine_mode: engineMode
        }

      const response = await (isReplay ? streamReplaySweep : streamOptimizeGrid)(payload, { signal: controller.signal })
      const reader = response.body?.getReader()
      if (!reader) {
        throw new Error('Optimization stream unavailable')
      }

      const decoder = new TextDecoder()
      let buffer = ''

      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let newlineIndex = buffer.indexOf('\n')
        while (newlineIndex >= 0) {
          const line = buffer.slice(0, newlineIndex).trim()
          buffer = buffer.slice(newlineIndex + 1)
          if (line) {
            let event
            try {
              event = JSON.parse(line)
            } catch {
              event = null
            }
            if (!event || requestId !== requestIdRef.current) {
              newlineIndex = buffer.indexOf('\n')
              continue
            }
            const parsed = optimizeStreamEventSchema.safeParse(event)
            if (!parsed.success) {
              newlineIndex = buffer.indexOf('\n')
              continue
            }
              const payload = parsed.data
              if (payload.type === 'meta') {
                setProgressState({
                  total: payload.total || totalCombos,
                  completed: 0,
                  pct: 0,
                  startedAt: Date.now(),
                  lastUpdateAt: Date.now()
                })
                setStatus(`Running ${payload.total || totalCombos} combinations...`)
              } else if (payload.type === 'heartbeat') {
                if (payload.progress !== undefined) {
                  const activeText = payload.active ? ` | active ${payload.active}` : ''
                  const elapsedText = payload.elapsed_s ? ` | ${payload.elapsed_s}s` : ''
                  setStatus(`Running... ${payload.progress}% (${payload.completed || 0}/${payload.total || 0})${activeText}${elapsedText}`)
                }
                setProgressState((prev) => ({
                  total: payload.total ?? prev.total,
                  completed: payload.completed ?? prev.completed,
                  pct: payload.progress ?? prev.pct,
                  startedAt: prev.startedAt || Date.now(),
                  lastUpdateAt: Date.now()
                }))
              } else if (payload.type === 'batch') {
                if (payload.runs?.length) {
                  pendingRunsRef.current.push(...payload.runs)
                  scheduleFlush()
                }
                if (payload.best) {
                  setBest(payload.best)
                }
                if (payload.progress !== undefined) {
                  setStatus(`Running... ${payload.progress}% (${payload.completed}/${payload.total})`)
                  setProgressState((prev) => ({
                    total: payload.total ?? prev.total,
                    completed: payload.completed ?? prev.completed,
                    pct: payload.progress ?? prev.pct,
                    startedAt: prev.startedAt || Date.now(),
                    lastUpdateAt: Date.now()
                  }))
                }
              } else if (payload.type === 'complete') {
                flushPendingRuns()
                if (payload.best) {
                  setBest(payload.best)
                }
                if (payload.most_robust) {
                  setMostRobust(payload.most_robust)
                }
                setStatus(`Completed (${payload.completed || 0} runs)`)
                setProgressState((prev) => ({
                  total: payload.total ?? prev.total,
                  completed: payload.completed ?? prev.completed,
                  pct: 100,
                  startedAt: prev.startedAt,
                  lastUpdateAt: Date.now()
                }))
              } else if (payload.type === 'error') {
                flushPendingRuns()
                setStatus(payload.message || 'Sweep failed')
              }
          }
          newlineIndex = buffer.indexOf('\n')
        }
      }
    } catch (err) {
      if (err?.name === 'AbortError') {
        setStatus('Sweep aborted')
      } else {
        setStatus(err?.message || 'Sweep failed')
      }
    } finally {
      if (requestId === requestIdRef.current) {
        flushPendingRuns()
        setIsLoading(false)
      }
    }
  }

  const canRender3d = typeof window !== 'undefined' && !!window.WebGLRenderingContext
  const gridData = useMemo(() => buildGridFromResults(results, axisA, axisB, metricKey), [results, axisA, axisB, metricKey])
  const surfaceData = useMemo(() => {
    if (!gridData || viewMode !== 'surface') return null
    const qualityMaxPoints = { low: 25, med: 50, high: 100 }
    return downsampleSurface(gridData, qualityMaxPoints[quality])
  }, [gridData, viewMode, quality])

  const showSurface = viewMode === 'surface' && surfaceData?.kind === 'surface' && canRender3d

  const tableColumns = useMemo(() => [
    ...schemaParams.slice(0, 3).map((p) => ({ key: p.name, label: p.name, width: 70 })),
    { key: 'sharpe', label: 'Sharpe', width: 60 },
    { key: 'total_return', label: 'Return', width: 60 },
    { key: 'max_drawdown', label: 'MaxDD', width: 60 }
  ], [schemaParams])

  return (
    <div className={`sweep-panel card ${fullWidth ? 'sweep-panel--full-width' : ''}`}>
        <div className="sweep-panel__header">
          <div>
            <div className="sweep-panel__title">Optimization Sweep</div>
            <div className="sweep-panel__subtitle">Grid search over the built-in MA-crossover template</div>
          </div>
          <div className="sweep-panel__header-actions">
            <span className="sweep-panel__status">{status || 'Idle'}</span>
            <button type="button" onClick={handleRun} disabled={isLoading}>
              {isLoading ? 'Running...' : 'Run Sweep'}
            </button>
          </div>
        </div>
        {isLoading && progressMeta.total > 0 && (
          <div className="sweep-panel__progress">
            <div className="sweep-panel__progress-meta">
              <span>Progress: {progressMeta.pct.toFixed(1)}% ({progressMeta.completed}/{progressMeta.total})</span>
              <span>ETA: {progressMeta.eta}</span>
              <span>
                {progressMeta.ageSec !== null
                  ? `Last update: ${progressMeta.ageSec}s ago${progressMeta.ageSec > 10 ? ' (stalled?)' : ''}`
                  : 'Last update: --'}
              </span>
            </div>
            <div className="sweep-panel__progress-bar">
              <div className="sweep-panel__progress-fill" style={{ width: `${progressMeta.pct}%` }} />
            </div>
          </div>
        )}

      <div className="sweep-panel__body">
        <div className="sweep-panel__controls">
          <div className="sweep-panel__param-list">
            {schemaParams.length === 0 ? (
              <div className="sweep-panel__empty">
                No params detected. Add @param annotations.
              </div>
            ) : (
              paramList.map((param) => (
                <div className="sweep-panel__param" key={param.name}>
                  <span className="sweep-panel__param-name">{param.name}</span>
                  <input
                    value={param.values}
                    onChange={(e) => updateParamValues(param.name, e.target.value)}
                    placeholder="e.g. 10,20,30"
                  />
                </div>
              ))
            )}
          </div>
          <div className="sweep-panel__axis-controls">
            <label>
              Axis A
              <select value={axisA} onChange={(e) => setAxisA(e.target.value)} disabled={axisOptions.length < 2}>
                {axisOptions.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
            </label>
            <label>
              Axis B
              <select value={axisB} onChange={(e) => setAxisB(e.target.value)} disabled={axisOptions.length < 2}>
                {axisOptions.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
            </label>
          </div>
          <div className="sweep-panel__axis-controls">
            <label>
              Metric
              <select value={metricKey} onChange={(e) => setMetricKey(e.target.value)}>
                {Object.entries(METRICS).map(([key, meta]) => (
                  <option key={key} value={key}>{meta.label}</option>
                ))}
              </select>
            </label>
            {mode !== 'replay' && (
              <label>
                Engine
                <select value={engineMode} onChange={(e) => setEngineMode(e.target.value)}>
                  <option value="fast">Fast</option>
                  <option value="full">Full</option>
                </select>
              </label>
            )}
          </div>
          <div className="sweep-panel__axis-controls">
            <label>
              View
              <select value={viewMode} onChange={(e) => setViewMode(e.target.value)} disabled={!gridData}>
                <option value="heatmap">Heatmap</option>
                <option value="surface">3D Surface</option>
              </select>
            </label>
            <label>
              Quality
              <select value={quality} onChange={(e) => setQuality(e.target.value)} disabled={viewMode !== 'surface'}>
                <option value="low">Low</option>
                <option value="med">Medium</option>
                <option value="high">High</option>
              </select>
            </label>
          </div>
          <div className="sweep-panel__summary">
            <div>
              <span>Best by {metricMeta?.label || metricKey}:</span>
              <strong>
                {bestRow && axisA && axisB ? `${axisA}=${bestRow[axisA]} | ${axisB}=${bestRow[axisB]}` : '--'}
              </strong>
            </div>
            <div>
              <span>Metric:</span>
              <strong>{bestRow ? formatMetricValue(bestRow[metricKey]) : '--'}</strong>
            </div>
            <div title="Neighbour-median across the parameter grid: favours stable regions over in-sample spikes">
              <span>Most robust:</span>
              <strong>
                {mostRobust && axisA && axisB
                  ? `${axisA}=${mostRobust[axisA]} | ${axisB}=${mostRobust[axisB]}`
                  : '--'}
              </strong>
            </div>
            <div>
              <span>Robust {metricMeta?.label || metricKey}:</span>
              <strong>
                {mostRobust ? formatMetricValue(mostRobust[`robust_${metricKey}`]) : '--'}
              </strong>
            </div>
          </div>
        </div>

        <div className="sweep-panel__plot">
          {gridData ? (
            <>
              <Plot
                data={showSurface ? [{
                  type: 'surface',
                  x: surfaceData?.x,
                  y: surfaceData?.y,
                  z: surfaceData?.z,
                  colorscale: 'Viridis',
                  showscale: true
                }] : [{
                  type: 'heatmap',
                  x: gridData.x,
                  y: gridData.y,
                  z: gridData.z,
                  colorscale: 'Viridis'
                }]}
                layout={{
                  autosize: true,
                  margin: { l: 50, r: 30, t: 40, b: 50 },
                  paper_bgcolor: 'rgba(0,0,0,0)',
                  plot_bgcolor: 'rgba(0,0,0,0)',
                  scene: {
                    xaxis: { title: axisA, color: '#cbd5f5' },
                    yaxis: { title: axisB, color: '#cbd5f5' },
                    zaxis: { title: metricMeta?.label || metricKey, color: '#cbd5f5' }
                  },
                  xaxis: { title: axisA, color: '#cbd5f5' },
                  yaxis: { title: axisB, color: '#cbd5f5' },
                  font: { color: '#cbd5f5', size: 11 }
                }}
                config={{ displayModeBar: false, responsive: true }}
                style={{ width: '100%', height: '100%' }}
              />
              {isLoading && (
                <div className="sweep-panel__plot-overlay">Running... {progressMeta.pct.toFixed(1)}%</div>
              )}
              {!canRender3d && viewMode === 'surface' && (
                <div className="sweep-panel__fallback">WebGL not available. Showing heatmap.</div>
              )}
              {surfaceWarning && viewMode === 'surface' && (
                <div className="sweep-panel__warning">{surfaceWarning}</div>
              )}
            </>
          ) : isLoading ? (
            <LoadingSpinner message={status} />
          ) : (
            <div className="sweep-panel__plot-empty">Run a sweep to visualize results</div>
          )}
        </div>

        <div className="sweep-panel__results-column">
          {bestRow && (
            <div className="sweep-panel__best-run">
              <div className="sweep-panel__best-run-header">
                <span className="sweep-panel__best-run-title">Best Run</span>
                <span className="sweep-panel__results-count">{results.length} runs</span>
              </div>
              <div className="sweep-panel__best-run-value">
                {metricMeta?.label}: {formatMetricValue(bestRow[metricKey])}
              </div>
              <div className="sweep-panel__best-run-params">
                {schemaParams.slice(0, 4).map((p) => (
                  <span key={p.name} className="sweep-panel__best-run-param">
                    {p.name}={bestRow[p.name]}
                  </span>
                ))}
              </div>
            </div>
          )}

          <div className="sweep-panel__table-controls">
            <input
              type="text"
              className="sweep-panel__search"
              placeholder="Search..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
            />
          </div>

          <div className="sweep-panel__table">
            {displayResults.length > 200 ? (
              <VirtualizedResultsTable
                results={displayResults}
                columns={tableColumns}
                bestRow={bestRow}
                onSelectRun={onSelectRun}
                sortKey={sortKey}
                sortDir={sortDir}
                onSort={handleSort}
                height={300}
              />
            ) : displayResults.length > 0 ? (
              <div className="sweep-panel__table-scroll">
                <table>
                  <thead>
                    <tr>
                      {schemaParams.slice(0, 3).map((param) => (
                        <th key={param.name}>{param.name}</th>
                      ))}
                      <th className={sortKey === 'sharpe' ? 'sorted' : ''} onClick={() => handleSort('sharpe')}>
                        Sharpe {sortKey === 'sharpe' && <span className="sort-icon">{sortDir === 'desc' ? 'v' : '^'}</span>}
                      </th>
                      <th className={sortKey === 'total_return' ? 'sorted' : ''} onClick={() => handleSort('total_return')}>
                        Return {sortKey === 'total_return' && <span className="sort-icon">{sortDir === 'desc' ? 'v' : '^'}</span>}
                      </th>
                      <th className={sortKey === 'max_drawdown' ? 'sorted' : ''} onClick={() => handleSort('max_drawdown')}>
                        MaxDD {sortKey === 'max_drawdown' && <span className="sort-icon">{sortDir === 'asc' ? '^' : 'v'}</span>}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {displayResults.map((row) => {
                      const isBest = bestRow && row.combo_id === bestRow.combo_id
                      return (
                        <tr
                          key={row.combo_id}
                          className={isBest ? 'highlight' : ''}
                          onClick={() => onSelectRun && onSelectRun(row)}
                        >
                          {schemaParams.slice(0, 3).map((param) => (
                            <td key={`${row.combo_id}-${param.name}`}>{row[param.name]}</td>
                          ))}
                          <td>{formatMetricValue(row.sharpe)}</td>
                          <td>{formatMetricValue(row.total_return)}</td>
                          <td>{formatMetricValue(row.max_drawdown)}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="sweep-panel__table-empty">
                {results.length === 0 ? (isLoading ? 'Running sweep...' : 'No results yet') : 'No results match filter'}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}


