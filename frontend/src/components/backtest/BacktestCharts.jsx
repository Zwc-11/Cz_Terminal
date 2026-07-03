import { forwardRef, useEffect, useImperativeHandle, useRef, useState, useCallback, useMemo } from 'react'
import { createChart, CrosshairMode } from 'lightweight-charts'
import FootprintPanel from './FootprintPanel'
import './BacktestCharts.css'

// ============ UTILITIES ============

const toEpochSeconds = (value) => {
  if (value === null || value === undefined) return null
  if (typeof value === 'string') {
    const numeric = Number(value)
    if (Number.isFinite(numeric)) {
      return numeric < 1e11 ? Math.floor(numeric) : Math.floor(numeric / 1000)
    }
    const parsed = Date.parse(value)
    return Number.isNaN(parsed) ? null : Math.floor(parsed / 1000)
  }
  if (!Number.isFinite(value)) return null
  return value < 1e11 ? Math.floor(value) : Math.floor(value / 1000)
}

const dedupeByTime = (items) => {
  const deduped = []
  for (const item of items) {
    if (!item || item.time === null || item.time === undefined) {
      continue
    }
    const last = deduped[deduped.length - 1]
    if (last && last.time === item.time) {
      deduped[deduped.length - 1] = item
      continue
    }
    deduped.push(item)
  }
  return deduped
}

const normalizeBars = (bars) =>
  dedupeByTime(
    [...(bars || [])]
      .map((bar) => ({
        time: toEpochSeconds(bar.ts),
        open: Number(bar.open),
        high: Number(bar.high),
        low: Number(bar.low),
        close: Number(bar.close),
        volume: Number(bar.volume ?? 0),
        raw: bar
      }))
      .filter((bar) =>
        bar.time !== null &&
        Number.isFinite(bar.open) &&
        Number.isFinite(bar.high) &&
        Number.isFinite(bar.low) &&
        Number.isFinite(bar.close)
      )
      .sort((a, b) => a.time - b.time)
  )

const buildCandleData = (bars) =>
  normalizeBars(bars).map((bar) => ({
    time: bar.time,
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close
  }))

const buildVolumeData = (bars) =>
  normalizeBars(bars).map((bar) => ({
    time: bar.time,
    value: bar.volume,
    color: bar.close >= bar.open ? 'rgba(34, 197, 94, 0.6)' : 'rgba(239, 68, 68, 0.6)'
  }))

const buildMarkers = (trades) => {
  if (!trades || trades.length === 0) return []
  const markers = trades.flatMap((trade) => {
    const entryTime = toEpochSeconds(trade.ts_entry ?? trade.entry_ts)
    const exitTime = toEpochSeconds(trade.ts_exit ?? trade.exit_ts ?? trade.entry_ts)
    const isLong = trade.side === 'long'
    const entryPrice = trade.entry_price ?? trade.entry
    const exitPrice = trade.exit_price ?? trade.exit
    if (!entryTime || !exitTime) {
      return []
    }
    return [
      {
        time: entryTime,
        position: 'inBar',
        color: isLong ? '#22c55e' : '#ef4444',
        shape: isLong ? 'arrowUp' : 'arrowDown',
        text: `Entry ${trade.qty}@${entryPrice?.toFixed?.(2) ?? '--'}`
      },
      {
        time: exitTime,
        position: 'aboveBar',
        color: isLong ? '#16a34a' : '#dc2626',
        shape: 'circle',
        text: `Exit ${trade.qty}@${exitPrice?.toFixed?.(2) ?? '--'}`
      }
    ]
  })
  const positionOrder = { belowBar: 0, inBar: 1, aboveBar: 2 }
  return markers
    .filter((marker) => marker && marker.time !== null && marker.time !== undefined)
    .sort((a, b) => {
      if (a.time !== b.time) return a.time - b.time
      return (positionOrder[a.position] ?? 1) - (positionOrder[b.position] ?? 1)
    })
}

// Convert strategy signals to chart markers (green up arrow for BUY, red down arrow for SELL)
const buildSignalMarkers = (signals) => {
  if (!signals || signals.length === 0) return []
  return signals
    .map((signal) => {
      const time = toEpochSeconds(signal.ts)
      if (!time) {
        return null
      }
      const isBuy = signal.type === 'BUY'
      return {
        time,
        position: isBuy ? 'belowBar' : 'aboveBar',
        color: isBuy ? '#22c55e' : '#ef4444',
        shape: isBuy ? 'arrowUp' : 'arrowDown',
        text: isBuy ? 'BUY' : 'SELL'
      }
    })
    .filter(Boolean)
    .sort((a, b) => a.time - b.time)
}

// ============ CHART THEME ============

const chartTheme = {
  layout: {
    background: { type: 'solid', color: '#0d1117' },
    textColor: '#94a3b8',
    fontSize: 11,
    fontFamily: 'Space Grotesk, Segoe UI, sans-serif'
  },
  grid: {
    vertLines: { color: 'rgba(148, 163, 184, 0.06)' },
    horzLines: { color: 'rgba(148, 163, 184, 0.06)' }
  },
  rightPriceScale: {
    borderVisible: false,
    scaleMargins: { top: 0.08, bottom: 0.08 }
  },
  timeScale: {
    borderVisible: false,
    timeVisible: true,
    secondsVisible: false
  },
  crosshair: {
    mode: CrosshairMode.Normal,
    vertLine: { color: 'rgba(148, 163, 184, 0.3)', width: 1, style: 2 },
    horzLine: { color: 'rgba(148, 163, 184, 0.3)', width: 1, style: 2 }
  },
  watermark: { visible: false }
}

// ============ PRICE CHART PANE ============

const PricePane = forwardRef(function PricePane(
  { bars, trades, signals, onCrosshairMove, onTimeRangeChange, onCandleClick },
  ref
) {
  const containerRef = useRef(null)
  const chartRef = useRef(null)
  const candleRef = useRef(null)
  const [isReady, setIsReady] = useState(false)

  useImperativeHandle(ref, () => ({
    fit: () => chartRef.current?.timeScale().fitContent(),
    reset: () => chartRef.current?.timeScale().resetTimeScale(),
    getTimeScale: () => chartRef.current?.timeScale(),
    setVisibleRange: (range) => chartRef.current?.timeScale().setVisibleLogicalRange(range),
    scrollToTime: (ts, span = 3600) => {
      if (!chartRef.current) return
      const time = toEpochSeconds(ts)
      if (time) chartRef.current.timeScale().setVisibleRange({ from: time - span, to: time + span })
    }
  }))

  useEffect(() => {
    if (!containerRef.current) return

    const chart = createChart(containerRef.current, {
      ...chartTheme,
      height: containerRef.current.clientHeight,
      width: containerRef.current.clientWidth
    })

    chartRef.current = chart

    candleRef.current = chart.addCandlestickSeries({
      upColor: '#22c55e',
      downColor: '#ef4444',
      borderVisible: false,
      wickUpColor: '#22c55e',
      wickDownColor: '#ef4444'
    })

    // Crosshair sync
    chart.subscribeCrosshairMove((param) => {
      if (onCrosshairMove) onCrosshairMove(param)
    })

    chart.subscribeClick((param) => {
      if (!param?.time) {
        return
      }
      if (onCandleClick) {
        onCandleClick(param.time)
      }
    })

    // Time range sync
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (onTimeRangeChange) onTimeRangeChange(range)
    })

    // Resize observer
    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        chart.applyOptions({
          width: entry.contentRect.width,
          height: entry.contentRect.height
        })
      }
    })
    resizeObserver.observe(containerRef.current)

    setIsReady(true)

    return () => {
      setIsReady(false)
      resizeObserver.disconnect()
      chart.remove()
    }
  }, [])

  // Separate effect for data updates
  useEffect(() => {
    if (!isReady || !candleRef.current) return

    const candleData = buildCandleData(bars || [])
    candleRef.current.setData(candleData)

    if (candleData.length > 1 && chartRef.current) {
      const highs = candleData.map((bar) => bar.high)
      const lows = candleData.map((bar) => bar.low)
      const maxPrice = Math.max(...highs)
      const minPrice = Math.min(...lows)
      const range = Math.max(maxPrice - minPrice, 0)
      const rangePct = maxPrice > 0 ? range / maxPrice : 0
      const topMargin = Math.min(0.2, Math.max(0.1, 0.08 + rangePct * 0.4))
      const bottomMargin = Math.min(0.28, Math.max(0.16, 0.12 + rangePct * 0.6))
      chartRef.current.applyOptions({
        rightPriceScale: { scaleMargins: { top: topMargin, bottom: bottomMargin } }
      })
    }

    const markers = [
      ...buildMarkers(trades || []),
      ...(signals && signals.length > 0 ? buildSignalMarkers(signals) : [])
    ].sort((a, b) => {
      const positionOrder = { belowBar: 0, inBar: 1, aboveBar: 2 }
      if (a.time !== b.time) return a.time - b.time
      return (positionOrder[a.position] ?? 1) - (positionOrder[b.position] ?? 1)
    })
    candleRef.current.setMarkers(markers)

    if (candleData.length > 0) {
      chartRef.current?.timeScale().fitContent()
    }
  }, [isReady, bars, trades, signals])

  return (
    <div className="chart-pane chart-pane--price">
      <span className="chart-pane__label">PRICE</span>
      <div className="chart-pane__canvas" ref={containerRef} />
    </div>
  )
})

// ============ VOLUME CHART PANE ============

const VolumePane = forwardRef(function VolumePane({ bars, timeRange }, ref) {
  const containerRef = useRef(null)
  const chartRef = useRef(null)
  const volumeRef = useRef(null)
  const [isReady, setIsReady] = useState(false)

  useImperativeHandle(ref, () => ({
    getTimeScale: () => chartRef.current?.timeScale()
  }))

  useEffect(() => {
    if (!containerRef.current) return

    const chart = createChart(containerRef.current, {
      ...chartTheme,
      height: containerRef.current.clientHeight,
      width: containerRef.current.clientWidth,
      rightPriceScale: {
        ...chartTheme.rightPriceScale,
        scaleMargins: { top: 0.1, bottom: 0 }
      }
    })

    chartRef.current = chart

    volumeRef.current = chart.addHistogramSeries({
      priceFormat: { type: 'volume' },
      priceScaleId: 'right'
    })

    // Resize observer
    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        chart.applyOptions({
          width: entry.contentRect.width,
          height: entry.contentRect.height
        })
      }
    })
    resizeObserver.observe(containerRef.current)

    setIsReady(true)

    return () => {
      setIsReady(false)
      resizeObserver.disconnect()
      chart.remove()
    }
  }, [])

  // Sync time range from price chart
  useEffect(() => {
    if (!isReady || !chartRef.current || !timeRange) return
    try {
      chartRef.current.timeScale().setVisibleLogicalRange(timeRange)
    } catch {
      // Ignore range errors during initial sync
    }
  }, [isReady, timeRange])

  // Data updates
  useEffect(() => {
    if (!isReady || !volumeRef.current) return

    const volumeData = buildVolumeData(bars || [])
    volumeRef.current.setData(volumeData)
    if (chartRef.current && volumeData.length > 0) {
      const values = volumeData.map((bar) => bar.value || 0)
      const maxVol = Math.max(...values)
      const avgVol = values.reduce((sum, val) => sum + val, 0) / values.length
      const spike = maxVol > 0 ? (maxVol - avgVol) / maxVol : 0
      const topMargin = Math.min(0.42, Math.max(0.2, 0.25 + spike * 0.2))
      chartRef.current.applyOptions({
        rightPriceScale: { scaleMargins: { top: topMargin, bottom: 0.05 } }
      })
    }
  }, [isReady, bars])

  return (
    <div className="chart-pane chart-pane--volume">
      <span className="chart-pane__label">VOLUME</span>
      <div className="chart-pane__canvas" ref={containerRef} />
    </div>
  )
})

// ============ EQUITY CHART ============

const EquityPane = forwardRef(function EquityPane({ equity }, ref) {
  const containerRef = useRef(null)
  const chartRef = useRef(null)
  const equityRef = useRef(null)
  const drawdownRef = useRef(null)
  const [isReady, setIsReady] = useState(false)

  useImperativeHandle(ref, () => ({
    fit: () => chartRef.current?.timeScale().fitContent()
  }))

  useEffect(() => {
    if (!containerRef.current) return

    const chart = createChart(containerRef.current, {
      ...chartTheme,
      height: containerRef.current.clientHeight,
      width: containerRef.current.clientWidth
    })

    chartRef.current = chart

    equityRef.current = chart.addAreaSeries({
      lineColor: '#3b82f6',
      topColor: 'rgba(59, 130, 246, 0.3)',
      bottomColor: 'rgba(59, 130, 246, 0.02)',
      lineWidth: 2,
      priceScaleId: 'right'
    })

    drawdownRef.current = chart.addHistogramSeries({
      color: 'rgba(239, 68, 68, 0.5)',
      priceScaleId: 'left',
      priceFormat: { type: 'percent' }
    })

    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        chart.applyOptions({
          width: entry.contentRect.width,
          height: entry.contentRect.height
        })
      }
    })
    resizeObserver.observe(containerRef.current)

    setIsReady(true)

    return () => {
      setIsReady(false)
      resizeObserver.disconnect()
      chart.remove()
    }
  }, [])

  useEffect(() => {
    if (!isReady || !equityRef.current || !equity?.length) return

    const equityData = dedupeByTime(
      equity
        .map((row) => ({
          time: toEpochSeconds(row.ts),
          value: row.equity
        }))
        .filter((d) => d.time !== null)
        .sort((a, b) => a.time - b.time)
    )

    const ddData = dedupeByTime(
      equity
        .map((row) => ({
          time: toEpochSeconds(row.ts),
          value: row.drawdown_pct !== undefined
            ? row.drawdown_pct
            : Math.abs((row.drawdown || 0) * 100),
          color: 'rgba(239, 68, 68, 0.4)'
        }))
        .filter((d) => d.time !== null)
        .sort((a, b) => a.time - b.time)
    )

    equityRef.current.setData(equityData)
    drawdownRef.current.setData(ddData)

    chartRef.current?.timeScale().fitContent()
  }, [isReady, equity])

  return (
    <div className="chart-pane chart-pane--price">
      <span className="chart-pane__label">EQUITY & DRAWDOWN</span>
      <div className="chart-pane__canvas" ref={containerRef} />
    </div>
  )
})

// ============ MAIN COMPONENT ============

const BacktestCharts = forwardRef(function BacktestCharts(
  { marketBars, equityRows, trades, signals, meta, focusMode = false, symbol = 'BTCUSDT', tf = '5m' },
  ref
) {
  const priceRef = useRef(null)
  const volumeRef = useRef(null)
  const equityRef = useRef(null)
  const [activeTab, setActiveTab] = useState('price')
  const [timeRange, setTimeRange] = useState(null)
  const [tooltip, setTooltip] = useState(null)
  const [signalDetail, setSignalDetail] = useState(null) // { signal, trade?, position }
  const [pinnedCandle, setPinnedCandle] = useState(null) // { ts, bar }
  const [hoverCandle, setHoverCandle] = useState(null) // For temporary footprint on hover
  const [footprintEnabled, setFootprintEnabled] = useState(false)
  const [footprintBinSize, setFootprintBinSize] = useState(25)
  const candleDuration = useMemo(() => {
    const match = String(tf || '').match(/^(\d+)([smhd])$/)
    if (!match) {
      return 300
    }
    const value = Number(match[1])
    const unit = match[2]
    if (unit === 's') return value
    if (unit === 'm') return value * 60
    if (unit === 'h') return value * 3600
    if (unit === 'd') return value * 86400
    return 300
  }, [tf])

  // Use refs for signals and trades to avoid stale closure in chart click handler
  const signalsRef = useRef(signals)
  const tradesRef = useRef(trades)

  useEffect(() => {
    signalsRef.current = signals
    tradesRef.current = trades
  }, [signals, trades])

  const hasRun = equityRows && equityRows.length > 0



  useImperativeHandle(ref, () => ({
    fit: () => {
      priceRef.current?.fit()
      equityRef.current?.fit()
    },
    scrollToTime: (ts, span) => priceRef.current?.scrollToTime(ts, span)
  }))

  const handleAutoFit = useCallback(() => {
    priceRef.current?.fit()
  }, [])

  const handleReset = useCallback(() => {
    priceRef.current?.reset()
  }, [])

  const handleCrosshairMove = useCallback((param) => {
    if (!param.time || !param.seriesData || param.seriesData.size === 0) {
      setTooltip(null)
      if (!pinnedCandle) setHoverCandle(null)
      return
    }
    // Get candle data for tooltip
    const bars = normalizeBars(marketBars || [])
    const bar = bars.find((b) => b.time === param.time)
    if (bar) {
      setTooltip({
        time: new Date(bar.time * 1000).toLocaleString(),
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
        volume: bar.volume,
        isUp: bar.close >= bar.open
      })
      // Set hover candle for footprint (only if not pinned)
      if (!pinnedCandle && footprintEnabled) {
        setHoverCandle({ ts: bar.time, bar })
      }
    }
  }, [marketBars, pinnedCandle, footprintEnabled])

  const handleCandleClick = useCallback((ts) => {
    // Use refs to get current values (avoids stale closure)
    const currentSignals = signalsRef.current || []
    const currentTrades = tradesRef.current || []



    // First check if there's a signal on this bar
    // For 5m candles, signal could be anywhere in that 300s window
    const signalAtTime = currentSignals.find((s) => {
      const signalTs = toEpochSeconds(s.ts)
      // Signal is on this candle if it falls within the candle's time range
      return signalTs >= ts && signalTs < ts + candleDuration
    })



    if (signalAtTime) {
      // Find corresponding trade (if this is an entry signal)
      const matchingTrade = currentTrades.find((t) => {
        const entryTime = toEpochSeconds(t.ts_entry ?? t.entry_ts)
        const exitTime = toEpochSeconds(t.ts_exit ?? t.exit_ts ?? t.entry_ts)
        return entryTime === ts || exitTime === ts
      })
      // Get bar data for price context
      const bars = normalizeBars(marketBars || [])
      const bar = bars.find((b) => b.time === ts)

      setSignalDetail({
        signal: signalAtTime,
        trade: matchingTrade,
        bar,
        time: new Date(ts * 1000).toLocaleString()
      })
      return
    }

    // If no signal, handle footprint if enabled
    if (!footprintEnabled) {
      // Clear signal detail if clicking elsewhere
      setSignalDetail(null)
      return
    }
    setSignalDetail(null)
    if (pinnedCandle && pinnedCandle.ts === ts) {
      // Unpin if clicking same candle
      setPinnedCandle(null)
    } else {
      // Pin this candle
      const bars = normalizeBars(marketBars || [])
      const bar = bars.find((b) => b.time === ts)
      if (bar) {
        setPinnedCandle({ ts, bar })
      }
    }
  }, [marketBars, pinnedCandle, footprintEnabled, candleDuration])

  const handleFootprintClose = useCallback(() => {
    setPinnedCandle(null)
    setHoverCandle(null)
  }, [])

  useEffect(() => {
    if (!footprintEnabled || activeTab !== 'price') {
      setPinnedCandle(null)
      setHoverCandle(null)
    }
  }, [footprintEnabled, activeTab])

  const handleTimeRangeChange = useCallback((range) => {
    setTimeRange(range)
  }, [])

  return (
    <div className={`backtest-charts ${focusMode ? 'backtest-charts--focus' : ''}`}>
      {/* Header */}
      <div className="backtest-charts__header">
        <div className="backtest-charts__title">
          <span className="backtest-charts__title-text">MARKET + STRATEGY</span>
          {meta && (
            <span className="backtest-charts__meta">
              {meta.count?.toLocaleString()} bars ({meta.source})
            </span>
          )}
        </div>

        <div className="backtest-charts__tabs">
          <button
            type="button"
            className={activeTab === 'price' ? 'active' : ''}
            onClick={() => setActiveTab('price')}
          >
            Price + Volume
          </button>
          <button
            type="button"
            className={activeTab === 'equity' ? 'active' : ''}
            onClick={() => setActiveTab('equity')}
            disabled={!hasRun}
          >
            Equity + Drawdown
          </button>
          <button
            type="button"
            className={`footprint-toggle ${footprintEnabled ? 'active' : ''}`}
            onClick={() => setFootprintEnabled((prev) => !prev)}
            disabled={activeTab !== 'price'}
          >
            Footprint
          </button>
          {activeTab === 'price' && footprintEnabled && (
            <select
              className="footprint-bin-select"
              value={footprintBinSize}
              onChange={(event) => setFootprintBinSize(Number(event.target.value))}
            >
              <option value={10}>$10</option>
              <option value={25}>$25</option>
              <option value={50}>$50</option>
              <option value={100}>$100</option>
            </select>
          )}
        </div>

        <div className="backtest-charts__actions">
          <button type="button" onClick={handleAutoFit}>Auto-fit</button>
          <button type="button" className="ghost" onClick={handleReset}>Reset</button>
        </div>
      </div>

      {/* Tooltip */}
      {tooltip && (
        <div className="chart-pane__tooltip visible">
          <div className="chart-pane__tooltip-row">
            <span className="chart-pane__tooltip-item">
              <span className="chart-pane__tooltip-label">O</span>
              <span className={`chart-pane__tooltip-value ${tooltip.isUp ? 'chart-pane__tooltip-value--up' : 'chart-pane__tooltip-value--down'}`}>
                {tooltip.open?.toFixed(2)}
              </span>
            </span>
            <span className="chart-pane__tooltip-item">
              <span className="chart-pane__tooltip-label">H</span>
              <span className="chart-pane__tooltip-value">{tooltip.high?.toFixed(2)}</span>
            </span>
            <span className="chart-pane__tooltip-item">
              <span className="chart-pane__tooltip-label">L</span>
              <span className="chart-pane__tooltip-value">{tooltip.low?.toFixed(2)}</span>
            </span>
            <span className="chart-pane__tooltip-item">
              <span className="chart-pane__tooltip-label">C</span>
              <span className={`chart-pane__tooltip-value ${tooltip.isUp ? 'chart-pane__tooltip-value--up' : 'chart-pane__tooltip-value--down'}`}>
                {tooltip.close?.toFixed(2)}
              </span>
            </span>
            <span className="chart-pane__tooltip-item">
              <span className="chart-pane__tooltip-label">Vol</span>
              <span className="chart-pane__tooltip-value">{tooltip.volume?.toFixed(2)}</span>
            </span>
          </div>
        </div>
      )}

      {/* Signal Detail Popup */}
      {signalDetail && (
        <div className="chart-pane__signal-detail">
          <div className="chart-pane__signal-detail-header">
            <span className={signalDetail.signal.type === 'BUY' ? 'signal-buy' : 'signal-sell'}>
              {signalDetail.signal.type}
            </span>
            <button
              type="button"
              className="chart-pane__signal-close"
              onClick={() => setSignalDetail(null)}
            >
              ×
            </button>
          </div>
          <div className="chart-pane__signal-detail-row">
            <span>Time:</span>
            <span>{signalDetail.time}</span>
          </div>
          <div className="chart-pane__signal-detail-row">
            <span>Price:</span>
            <span>{signalDetail.signal.price?.toFixed(2) || signalDetail.bar?.close?.toFixed(2) || '--'}</span>
          </div>
          {signalDetail.trade && (
            <>
              <div className="chart-pane__signal-detail-row">
                <span>Qty:</span>
                <span>{signalDetail.trade.qty?.toFixed(4) || '--'}</span>
              </div>
              <div className="chart-pane__signal-detail-row">
                <span>PnL:</span>
                <span className={signalDetail.trade.pnl > 0 ? 'pnl-pos' : 'pnl-neg'}>
                  ${signalDetail.trade.pnl?.toFixed(2) || '--'}
                </span>
              </div>
              <div className="chart-pane__signal-detail-row">
                <span>Fees:</span>
                <span>${signalDetail.trade.fee?.toFixed(2) || '--'}</span>
              </div>
            </>
          )}
        </div>
      )}

      {/* Chart Panes */}
      {activeTab === 'price' ? (
        <div className="chart-panes">
          <PricePane
            ref={priceRef}
            bars={marketBars}
            trades={trades}
            signals={signals}
            onCrosshairMove={handleCrosshairMove}
            onTimeRangeChange={handleTimeRangeChange}
            onCandleClick={handleCandleClick}
          />
          <VolumePane
            ref={volumeRef}
            bars={marketBars}
            timeRange={timeRange}
          />
        </div>
      ) : (
        <div className="chart-panes">
          <EquityPane ref={equityRef} equity={equityRows} />
        </div>
      )}

      {!hasRun && (
        <div className="backtest-charts__placeholder">
          No backtest run yet. Showing live dataset bars.
        </div>
      )}

      {/* Footprint Panel */}
      {footprintEnabled && activeTab === 'price' && (pinnedCandle || hoverCandle) && (
        <FootprintPanel
          symbol={symbol}
          ts={pinnedCandle?.ts || hoverCandle?.ts}
          tf={tf}
          binSize={footprintBinSize}
          isPinned={!!pinnedCandle}
          onClose={handleFootprintClose}
        />
      )}
    </div>
  )
})

export default BacktestCharts
