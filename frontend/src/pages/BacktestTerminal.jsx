import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import BacktestCharts from '../components/backtest/BacktestCharts'
import RunControls from '../components/backtest/RunControls'
import StrategyEditor from '../components/backtest/StrategyEditor'
import BacktestOutputs from '../components/backtest/BacktestOutputs'
import SweepPanel from '../components/backtest/SweepPanel'
import CommandLine from '../components/CommandLine'
import { useSettings } from '../state/settingsContext'
import { useRunContext } from '../state/runContext'
import { useStrategyContext } from '../state/strategyContext'
import { useLogs } from '../state/logContext'
import useDebouncedValue from '../hooks/useDebouncedValue'
import {
  fetchMarketBars,
  buildReplayStreamUrl,
  fetchReplayResults,
  postReplayAbort,
  postReplayRun,
  postStrategyParams,
} from '../api/client'
import './BacktestTerminal.css'

const defaultStrategy = {
  code: '',
  language: 'python'
}

const buildParamDefaults = (params = []) => {
  return params.reduce((acc, param) => {
    if (param.default !== undefined && param.default !== null) {
      acc[param.name] = param.default
    }
    return acc
  }, {})
}

export default function BacktestTerminal() {
  const { settings } = useSettings()
  const { setRunState, resetRunState } = useRunContext()
  const { schema, source, language, setSchema, setStatus } = useStrategyContext()
  const { logs, logInfo, logWarn, logError } = useLogs()

  // Default dates - will be replaced by actual data range from API in future
  const defaultStart = '2025-11-01'
  const defaultEnd = '2025-12-26'

  const [runConfig, setRunConfig] = useState({
    symbol: settings.symbol || 'BTCUSDT',
    start: defaultStart,
    end: defaultEnd,
    tf: settings.timeframe || '5m',
    decisionInterval: settings.timeframe || '5m',
    feesBps: 2,
    slippageModel: 'depth',
    slippageBps: 2,
    engineMode: 'full',
    maxLeverage: 1,
    positionMode: 'net',
    fillModel: 'conservative',
    queueAlpha: 0.6,
    latencyMs: 0,
    seed: 42,
    deterministic: true,
    makerFeeBps: undefined,
    takerFeeBps: undefined
  })
  const [strategy, setStrategy] = useState(defaultStrategy)
  const [equityRows, setEquityRows] = useState([])
  const [marketBars, setMarketBars] = useState([])
  const [marketMeta, setMarketMeta] = useState(null)
  const [marketStatus, setMarketStatus] = useState({ loading: false, error: '' })
  const [metrics, setMetrics] = useState({})
  const [blotter, setBlotter] = useState([])
  const [trades, setTrades] = useState([])
  const [signals, setSignals] = useState([])  // Buy/sell signals for chart markers
  const [positions, setPositions] = useState([])
  const [runId, setRunId] = useState(null)
  const [error, setError] = useState('')
  const [running, setRunning] = useState(false)
  const [focusMode, setFocusMode] = useState(false)
  const chartRef = useRef(null)
  const parseAbortRef = useRef(null)
  const runRequestIdRef = useRef(0)
  const eventSourceRef = useRef(null)
  const streamStateRef = useRef({ status: 'idle', runId: null })
  const progressRef = useRef({ ts: 0, events: 0 })
  const eventsTotalRef = useRef(null)

  const marketRequest = useMemo(
    () => ({
      symbol: runConfig.symbol,
      start: runConfig.start,
      end: runConfig.end,
      tf: runConfig.tf
    }),
    [runConfig.symbol, runConfig.start, runConfig.end, runConfig.tf]
  )
  const debouncedMarket = useDebouncedValue(marketRequest, 300)

  useEffect(() => {
    let active = true
    const load = async () => {
      setMarketStatus({ loading: true, error: '' })
      try {
        logInfo('Market bars request', {
          symbol: debouncedMarket.symbol,
          tf: debouncedMarket.tf,
          start: debouncedMarket.start,
          end: debouncedMarket.end
        })
        const response = await fetchMarketBars(debouncedMarket)
        if (!active) {
          return
        }
        setMarketBars(response.rows || [])
        setMarketMeta({
          source: response.source,
          start: response.start,
          end: response.end,
          count: response.count
        })
        setMarketStatus({ loading: false, error: '' })
        logInfo('Market bars loaded', {
          count: response.count,
          source: response.source,
          tf: debouncedMarket.tf
        })
        // Auto-fit chart when data loads
        setTimeout(() => {
          if (chartRef.current?.fit) {
            chartRef.current.fit()
          }
        }, 100)
      } catch (err) {
        if (active) {
          setMarketStatus({
            loading: false,
            error: err.message || 'Failed to load market data'
          })
          logError('Market bars failed', { message: err.message })
        }
      }
    }
    load()
    return () => {
      active = false
    }
  }, [debouncedMarket, logError, logInfo])


  const refreshStrategyParams = useCallback(async () => {
    if (!source) {
      return schema
    }
    if (parseAbortRef.current) {
      parseAbortRef.current.abort()
    }
    const controller = new AbortController()
    parseAbortRef.current = controller
    try {
      const response = await postStrategyParams(
        { language: language || 'python', code: source },
        { signal: controller.signal }
      )
      const payload = response
        ? { ...response.data, warnings: response.warnings }
        : null
      if (payload?.warnings?.length) {
        logWarn('Strategy params warnings', { warnings: payload.warnings })
      }
      setSchema(payload, source, language)
      return payload
    } catch (err) {
      if (err?.name === 'AbortError') {
        return null
      }
      logError('Strategy params parse failed', { message: err?.message })
      setStatus('error', err?.message || 'Failed to parse strategy')
      return null
    } finally {
      if (parseAbortRef.current === controller) {
        parseAbortRef.current = null
      }
    }
  }, [language, logError, logWarn, schema, setSchema, setStatus, source])

  const connectReplayStream = useCallback((nextRunId, requestId) => {
    const url = buildReplayStreamUrl(nextRunId)
    if (!url) {
      setError('Replay stream URL not available')
      setRunning(false)
      return
    }
    streamStateRef.current = { status: 'connecting', runId: nextRunId }
    const es = new EventSource(url)
    eventSourceRef.current = es

    const closeStream = () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close()
        eventSourceRef.current = null
      }
    }

    const applyResults = (results) => {
      setMetrics(results.metrics || {})
      setEquityRows(results.equity || [])
      setBlotter(results.blotter || [])
      setTrades(results.trades || [])
      setPositions(results.positions || [])
    }

    const fetchResultsWithRetry = async (attempts = 12) => {
      let lastError = null
      for (let attempt = 0; attempt < attempts; attempt += 1) {
        try {
          return await fetchReplayResults(nextRunId)
        } catch (err) {
          lastError = err
          const message = String(err?.message || '')
          if (!message.includes('Replay results not found') && !message.includes('404')) {
            throw err
          }
          await new Promise((resolve) => setTimeout(resolve, 250 * (attempt + 1)))
        }
      }
      if (lastError) {
        throw lastError
      }
      return null
    }

    const finalizeWithResults = async (label) => {
      if (requestId !== runRequestIdRef.current) {
        return
      }
      try {
        const results = await fetchResultsWithRetry()
        if (requestId !== runRequestIdRef.current) {
          return
        }
        applyResults(results || {})
        logInfo(label || 'Replay results loaded', { runId: nextRunId })
      } catch (err) {
        logError('Replay results fetch failed', { message: err?.message })
        setError(err?.message || 'Replay results unavailable')
      } finally {
        setRunning(false)
        setRunState({ active: false })
        closeStream()
      }
    }

    const handlePayload = (event) => {
      if (requestId !== runRequestIdRef.current) {
        return
      }
      let payload
      try {
        payload = JSON.parse(event.data)
      } catch {
        return
      }
      if (payload.run_id && payload.run_id !== nextRunId) {
        return
      }
      const type = payload.type || event.type
      if (type === 'progress') {
        const events = payload.processed_events ?? payload.events ?? 0
        const total = payload.total_events_est ?? payload.total ?? eventsTotalRef.current ?? 0
        const progress = payload.pct ?? (total ? Math.min(100, Math.round((events / total) * 100)) : 0)
        const eps = payload.ev_per_s ?? 0
        const stage = payload.stage || 'replay'
        eventsTotalRef.current = total
        progressRef.current = { ts: Date.now(), events }
        streamStateRef.current = { status: 'active', runId: nextRunId }
        setRunState({ active: true, id: nextRunId, progress, eventsPerSec: eps, stage })
        if (payload.stage === 'complete' && streamStateRef.current.status !== 'completed') {
          streamStateRef.current = { status: 'completed', runId: nextRunId }
          finalizeWithResults('Replay results loaded (progress complete)')
        }
        return
      }
      if (type === 'complete') {
        if (streamStateRef.current.status === 'completed') {
          return
        }
        streamStateRef.current = { status: 'completed', runId: nextRunId }
        if (payload.metrics) {
          setMetrics(payload.metrics)
        }
        logInfo('Replay completed', { runId: nextRunId })
        finalizeWithResults('Replay results loaded (complete)')
        return
      }
      if (type === 'error') {
        streamStateRef.current = { status: 'error', runId: nextRunId }
        setError(payload.message || 'Replay failed')
        setRunning(false)
        setRunState({ active: false })
        logError('Replay failed', { message: payload.message })
        closeStream()
        return
      }
      if (type === 'aborted') {
        streamStateRef.current = { status: 'aborted', runId: nextRunId }
        setRunning(false)
        setRunState({ active: false })
        logWarn('Replay aborted')
        if (eventSourceRef.current) {
          eventSourceRef.current.close()
          eventSourceRef.current = null
        }
      }
    }

    es.addEventListener('progress', handlePayload)
    es.addEventListener('complete', handlePayload)
    es.addEventListener('error', handlePayload)
    es.addEventListener('aborted', handlePayload)

    es.onerror = () => {
      if (requestId !== runRequestIdRef.current) {
        return
      }
      const state = streamStateRef.current
      if (state.runId !== nextRunId) {
        return
      }
      if (['completed', 'aborted', 'error', 'idle'].includes(state.status)) {
        return
      }
      streamStateRef.current = { status: 'error', runId: nextRunId }
      finalizeWithResults('Replay results loaded after stream disconnect')
        .catch(() => {
          setError('Replay stream disconnected')
          setRunning(false)
          setRunState({ active: false })
          logWarn('Replay stream disconnected', { runId: nextRunId })
          closeStream()
        })
    }
  }, [logError, logInfo, logWarn, setRunState])

  const executeRun = async (config, paramOverrides = null, modeOverride = null) => {
    const requestId = runRequestIdRef.current + 1
    runRequestIdRef.current = requestId
    if (!config.start || !config.end) {
      setError('Start and end dates are required for a run')
      setRunning(false)
      logError('Run blocked: missing date range', { start: config.start, end: config.end })
      return
    }
    if (eventSourceRef.current) {
      eventSourceRef.current.close()
      eventSourceRef.current = null
    }
    setError('')
    setRunning(true)
    logInfo('Starting replay backtest')
    logInfo('Run config', {
      symbol: config.symbol,
      tf: config.tf,
      start: config.start,
      end: config.end,
      feesBps: config.feesBps,
      fillModel: config.fillModel,
      queueAlpha: config.queueAlpha,
      latencyMs: config.latencyMs,
      seed: config.seed,
      deterministic: config.deterministic
    })
    setMetrics({})
    setBlotter([])
    setEquityRows([])
    setTrades([])
    setSignals([])
    setPositions([])

      const parsed = await refreshStrategyParams()
      const baseParams = buildParamDefaults(parsed?.params || schema?.params || [])
      const paramDefaults = {
        ...baseParams,
        ...(paramOverrides || {})
      }

    try {
      logInfo(`Starting replay for ${config.symbol}`)
      const slippageModel = (config.slippageModel || 'depth').toLowerCase()
    const marketFill =
      slippageModel === 'mid' ? 'mid' :
        (slippageModel === 'top' ? 'top' :
          (slippageModel === 'depth' ? 'depth' : 'top'))
      const response = await postReplayRun({
          symbol: config.symbol,
          start: config.start,
          end: config.end,
          bar_interval: config.decisionInterval || config.tf,
          fees_bps: Number(config.feesBps) || 2,
          max_leverage: Number(config.maxLeverage) || 1,
          position_mode: config.positionMode || 'net',
          market_fill: marketFill,
          slippage_bps: slippageModel === 'bps' ? Number(config.slippageBps) || 0 : 0,
        maker_fee_bps: config.makerFeeBps !== undefined ? Number(config.makerFeeBps) : undefined,
        taker_fee_bps: config.takerFeeBps !== undefined ? Number(config.takerFeeBps) : undefined,
        fill_model: config.fillModel || 'conservative',
        queue_alpha: Number(config.queueAlpha) || 0.6,
        latency_ms: Number(config.latencyMs) || 0,
        seed: Number(config.seed) || 42,
        deterministic: config.deterministic !== false,
        ...(modeOverride ? { mode: modeOverride } : {}),
        params: paramDefaults,
        strategy_source: source || strategy?.code || '',
        language: language || 'python'
      })
      if (requestId !== runRequestIdRef.current) {
        return
      }
      const nextId = response?.run_id
      if (!nextId) {
        throw new Error('Replay run id missing')
      }
      setRunId(nextId)
      streamStateRef.current = { status: 'connecting', runId: nextId }
      connectReplayStream(nextId, requestId)
    } catch (err) {
      setError(err.message || 'Failed to run replay')
      resetRunState()
      logError('Replay failed', { message: err.message })
      setRunning(false)
    }
  }

  const handleRun = (config) => {
    setRunConfig(config)
    executeRun(config)
  }

  const handleStrategyRun = (payload) => {
    const nextStrategy = { ...payload }
    setStrategy(nextStrategy)
    const defaults = buildParamDefaults(payload?.params || [])
    executeRun(runConfig, defaults)
  }

  const handleStop = async () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close()
      eventSourceRef.current = null
    }
    streamStateRef.current = { status: 'aborted', runId }
    if (runId) {
      try {
        await postReplayAbort(runId)
      } catch {
        // ignore
      }
    }
    setRunning(false)
    resetRunState()
    logWarn('Run stopped by user')
  }

  const handleSweepSelect = async (row) => {
    if (!row?.params) {
      return
    }
    setRunConfig((prev) => ({ ...prev }))
    const needsEvents = Boolean(source && (source.includes('on_trade') || source.includes('on_snapshot')))
    const mode = needsEvents ? 'replay' : 'auto'
    executeRun(runConfig, row.params, mode)
  }

  useEffect(() => () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close()
      eventSourceRef.current = null
    }
  }, [])

  const toggleFocusMode = () => setFocusMode((prev) => !prev)

  // Focus mode keyboard shortcut
  useEffect(() => {
    const handleKey = (e) => {
      if (e.key === 'f' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const target = e.target
        if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable) return
        toggleFocusMode()
      }
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [])

  const hasRun = Boolean(runId)

  return (
    <div className={`backtest-terminal ${focusMode ? 'backtest-terminal--focus' : ''}`}>
      <div className="backtest-nav">
        <Link className="backtest-nav__button" to="/">
          TERM / Workspace
        </Link>
        <Link className="backtest-nav__button" to="/info">
          Legacy Info
        </Link>
      </div>

      {marketStatus.error && (
        <div className="backtest-error">{marketStatus.error}</div>
      )}
      {marketStatus.loading && (
        <div className="backtest-loading">Loading market bars...</div>
      )}

      <div className="backtest-main-grid">
        <div className="backtest-chart-section">
          <BacktestCharts
            ref={chartRef}
            marketBars={marketBars}
            equityRows={equityRows}
            trades={trades}
            signals={signals}
            positions={positions}
            metrics={metrics}
            meta={{ ...marketMeta, count: marketBars?.length }}
            focusMode={focusMode}
            symbol={runConfig.symbol}
            tf={runConfig.tf}
          />
        </div>
        <div className="backtest-side-stack">
          <div className="backtest-run-panel">
            <RunControls
              value={runConfig}
              onChange={setRunConfig}
              onRun={handleRun}
              onStop={handleStop}
              running={running}
            />
          </div>
        </div>
      </div>

      {error && <div className="backtest-error">{error}</div>}

      <div className="backtest-editor-section">
        <StrategyEditor onRun={handleStrategyRun} onSave={setStrategy} />
      </div>

      <div className="backtest-optimization-section">
        <SweepPanel
          config={runConfig}
          onSelectRun={handleSweepSelect}
          mode="replay"
          fullWidth
        />
      </div>

      <div className="backtest-outputs-section">
        <BacktestOutputs blotter={blotter} metrics={metrics} logs={logs} />
      </div>

      <CommandLine />

      <button type="button" className="focus-mode-toggle" onClick={toggleFocusMode}>
        <span className="focus-mode-toggle__key">F</span>
        {focusMode ? 'Exit Focus' : 'Focus Mode'}
      </button>
    </div>
  )
}

