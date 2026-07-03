import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  fetchDeepcoinAccountOverview,
  fetchTerminalDepth,
  fetchTerminalHistory,
  fetchTerminalOverview,
  fetchTerminalSymbols
} from '../api/client'
import { useSettings } from '../state/settingsContext'
import './TerminalWorkspace.css'

const TIMEFRAMES = ['1m', '5m', '15m', '1h', '4h', '1d']
const compactDateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit'
})

const fmtPrice = (v) => (Number.isFinite(v) ? v.toLocaleString(undefined, { maximumFractionDigits: 4 }) : '-')
const fmtPct = (v) =>
  Number.isFinite(v) ? `${v > 0 ? '+' : ''}${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}%` : '-'
const fmtCompact = (v) =>
  Number.isFinite(v) ? Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 2 }).format(v) : '-'
const fmtFunding = (v) =>
  Number.isFinite(v)
    ? `${v > 0 ? '+' : ''}${(v * 100).toLocaleString(undefined, { maximumFractionDigits: 4 })}%`
    : '-'
const fmtMoney = (v) =>
  Number.isFinite(v) ? `$${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}` : '-'
const fmtSignedMoney = (v) =>
  Number.isFinite(v)
    ? `${v > 0 ? '+' : v < 0 ? '-' : ''}$${Math.abs(v).toLocaleString(undefined, { maximumFractionDigits: 2 })}`
    : '-'
const fmtQty = (v) =>
  Number.isFinite(v) ? v.toLocaleString(undefined, { maximumFractionDigits: 4 }) : '-'
const fmtTimestamp = (value) => {
  if (!Number.isFinite(value)) {
    return '--'
  }
  return compactDateTimeFormatter.format(new Date(value))
}
const toDeepcoinInstrumentId = (symbol) => {
  const raw = `${symbol || ''}`.trim().toUpperCase()
  if (!raw) {
    return ''
  }
  if (raw.includes('-')) {
    return raw
  }
  if (raw.endsWith('USDT')) {
    return `${raw.slice(0, -4)}-USDT-SWAP`
  }
  return raw
}

function MarketChart({ bars, indicators }) {
  const width = 980
  const height = 360
  const padLeft = 8
  const padRight = 8
  const priceTop = 8
  const priceBottom = 255
  const volTop = 268
  const volBottom = 350

  const sliced = useMemo(() => bars.slice(Math.max(0, bars.length - 220)), [bars])
  const ema20 = useMemo(() => (indicators?.ema20 || []).slice(Math.max(0, bars.length - 220)), [bars.length, indicators?.ema20])
  const ema50 = useMemo(() => (indicators?.ema50 || []).slice(Math.max(0, bars.length - 220)), [bars.length, indicators?.ema50])

  const priceMin = useMemo(
    () => (sliced.length ? Math.min(...sliced.map((b) => b.low)) : 0),
    [sliced]
  )
  const priceMax = useMemo(
    () => (sliced.length ? Math.max(...sliced.map((b) => b.high)) : 1),
    [sliced]
  )
  const volMax = useMemo(
    () => (sliced.length ? Math.max(...sliced.map((b) => b.volume), 1) : 1),
    [sliced]
  )
  const usableW = width - padLeft - padRight
  const xStep = sliced.length > 1 ? usableW / (sliced.length - 1) : usableW
  const yPrice = (p) =>
    priceBottom - ((p - priceMin) / Math.max(priceMax - priceMin, 1e-9)) * (priceBottom - priceTop)
  const yVol = (v) => volBottom - (v / Math.max(volMax, 1e-9)) * (volBottom - volTop)

  const linePath = (arr) =>
    arr
      .map((v, i) => `${i === 0 ? 'M' : 'L'} ${padLeft + i * xStep} ${yPrice(v)}`)
      .join(' ')

  return (
    <svg className="terminal-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Market chart">
      <rect x={0} y={0} width={width} height={height} fill="url(#terminalChartBg)" />
      <defs>
        <linearGradient id="terminalChartBg" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="rgba(17, 28, 44, 0.65)" />
          <stop offset="100%" stopColor="rgba(7, 12, 20, 0.92)" />
        </linearGradient>
      </defs>

      <line x1={0} y1={priceBottom + 6} x2={width} y2={priceBottom + 6} className="terminal-chart__divider" />

      {sliced.map((b, i) => {
        const x = padLeft + i * xStep
        const openY = yPrice(b.open)
        const closeY = yPrice(b.close)
        const highY = yPrice(b.high)
        const lowY = yPrice(b.low)
        const up = b.close >= b.open
        const bodyTop = Math.min(openY, closeY)
        const bodyH = Math.max(Math.abs(closeY - openY), 1.2)
        const bodyW = Math.max(1.4, xStep * 0.62)
        return (
          <g key={`${b.ts}-${i}`}>
            <line x1={x} y1={highY} x2={x} y2={lowY} className={up ? 'terminal-chart__wick-up' : 'terminal-chart__wick-down'} />
            <rect
              x={x - bodyW / 2}
              y={bodyTop}
              width={bodyW}
              height={bodyH}
              className={up ? 'terminal-chart__candle-up' : 'terminal-chart__candle-down'}
            />
            <rect
              x={x - Math.max(1, xStep * 0.28)}
              y={yVol(b.volume)}
              width={Math.max(1.4, xStep * 0.52)}
              height={Math.max(1, volBottom - yVol(b.volume))}
              className={up ? 'terminal-chart__volume-up' : 'terminal-chart__volume-down'}
            />
          </g>
        )
      })}

      {ema20.length > 1 && <path d={linePath(ema20)} className="terminal-chart__ema20" />}
      {ema50.length > 1 && <path d={linePath(ema50)} className="terminal-chart__ema50" />}
    </svg>
  )
}

function DepthLadder({ bids, asks }) {
  const maxNotional = Math.max(
    1,
    ...bids.slice(0, 15).map((b) => b.notional),
    ...asks.slice(0, 15).map((a) => a.notional)
  )
  const renderSide = (rows, side) =>
    rows.slice(0, 15).map((row) => {
      const width = `${Math.min((row.notional / maxNotional) * 100, 100)}%`
      return (
        <div key={`${side}-${row.price}`} className="terminal-depth__row">
          <div className={`terminal-depth__bar terminal-depth__bar--${side}`} style={{ width }} />
          <span className={`terminal-depth__price terminal-depth__price--${side}`}>{fmtPrice(row.price)}</span>
          <span className="terminal-depth__qty">{row.qty.toLocaleString(undefined, { maximumFractionDigits: 2 })}</span>
        </div>
      )
    })
  return (
    <div className="terminal-depth">
      <div className="terminal-depth__side">
        <div className="terminal-panel__subhead">Asks</div>
        {renderSide(asks, 'ask')}
      </div>
      <div className="terminal-depth__side">
        <div className="terminal-panel__subhead">Bids</div>
        {renderSide(bids, 'bid')}
      </div>
    </div>
  )
}

export default function TerminalWorkspace() {
  const { settings, updateSettings } = useSettings()
  const searchRef = useRef(null)
  const [symbol, setSymbol] = useState(settings.symbol || 'BTCUSDT')
  const [timeframe, setTimeframe] = useState(TIMEFRAMES.includes(settings.timeframe) ? settings.timeframe : '1m')
  const [search, setSearch] = useState('')
  const [account, setAccount] = useState(null)
  const [overview, setOverview] = useState(null)
  const [depth, setDepth] = useState(null)
  const [history, setHistory] = useState(null)
  const [symbols, setSymbols] = useState([])
  const [loading, setLoading] = useState({ account: false, overview: false, depth: false, history: false })
  const [marketError, setMarketError] = useState('')
  const [accountError, setAccountError] = useState('')

  const selectedInstId = useMemo(() => toDeepcoinInstrumentId(symbol), [symbol])

  const loadAccount = useCallback(async () => {
    setLoading((prev) => ({ ...prev, account: true }))
    try {
      const payload = await fetchDeepcoinAccountOverview({
        instId: selectedInstId,
        ordersLimit: 12,
        fillsLimit: 12
      })
      setAccount(payload)
      setAccountError(payload?.error || '')
    } catch (err) {
      setAccountError(err.message || 'Failed to load Deepcoin account')
    } finally {
      setLoading((prev) => ({ ...prev, account: false }))
    }
  }, [selectedInstId])

  const loadOverview = useCallback(async () => {
    setLoading((prev) => ({ ...prev, overview: true }))
    try {
      const payload = await fetchTerminalOverview({ limit: 42, quoteAsset: 'USDT', minQuoteVolume: 15000000 })
      setOverview(payload)
      setMarketError('')
    } catch (err) {
      setMarketError(err.message || 'Failed to load terminal overview')
    } finally {
      setLoading((prev) => ({ ...prev, overview: false }))
    }
  }, [])

  const loadDepth = useCallback(async () => {
    setLoading((prev) => ({ ...prev, depth: true }))
    try {
      const payload = await fetchTerminalDepth({ symbol, limit: 50, tradesLimit: 80 })
      setDepth(payload)
      setMarketError('')
    } catch (err) {
      setMarketError(err.message || 'Failed to load depth feed')
    } finally {
      setLoading((prev) => ({ ...prev, depth: false }))
    }
  }, [symbol])

  const loadHistory = useCallback(async () => {
    setLoading((prev) => ({ ...prev, history: true }))
    try {
      const payload = await fetchTerminalHistory({ symbol, interval: timeframe, limit: 500 })
      setHistory(payload)
      setMarketError('')
    } catch (err) {
      setMarketError(err.message || 'Failed to load history feed')
    } finally {
      setLoading((prev) => ({ ...prev, history: false }))
    }
  }, [symbol, timeframe])

  const loadSymbols = useCallback(async () => {
    try {
      const payload = await fetchTerminalSymbols({ query: search, limit: 60, quoteAsset: 'USDT' })
      setSymbols(payload.rows || [])
    } catch {
      setSymbols([])
    }
  }, [search])

  useEffect(() => {
    loadAccount()
    const timer = setInterval(loadAccount, 8000)
    return () => clearInterval(timer)
  }, [loadAccount])

  useEffect(() => {
    const refreshOnReturn = () => {
      if (document.visibilityState === 'visible') {
        loadAccount()
      }
    }
    window.addEventListener('focus', refreshOnReturn)
    document.addEventListener('visibilitychange', refreshOnReturn)
    return () => {
      window.removeEventListener('focus', refreshOnReturn)
      document.removeEventListener('visibilitychange', refreshOnReturn)
    }
  }, [loadAccount])

  useEffect(() => {
    loadOverview()
    const timer = setInterval(loadOverview, 15000)
    return () => clearInterval(timer)
  }, [loadOverview])

  useEffect(() => {
    loadDepth()
    const timer = setInterval(loadDepth, 2200)
    return () => clearInterval(timer)
  }, [loadDepth])

  useEffect(() => {
    loadHistory()
    const timer = setInterval(loadHistory, 30000)
    return () => clearInterval(timer)
  }, [loadHistory])

  useEffect(() => {
    const timer = setTimeout(loadSymbols, 180)
    return () => clearTimeout(timer)
  }, [loadSymbols])

  useEffect(() => {
    updateSettings({
      symbol,
      timeframe
    })
  }, [symbol, timeframe, updateSettings])

  useEffect(() => {
    const handler = (evt) => {
      if (evt.key === '/' && !evt.ctrlKey && !evt.metaKey) {
        evt.preventDefault()
        searchRef.current?.focus()
      }
      if (evt.key === '[' || evt.key === ']') {
        evt.preventDefault()
        const idx = TIMEFRAMES.indexOf(timeframe)
        if (idx < 0) {
          return
        }
        const next = evt.key === '['
          ? TIMEFRAMES[(idx - 1 + TIMEFRAMES.length) % TIMEFRAMES.length]
          : TIMEFRAMES[(idx + 1) % TIMEFRAMES.length]
        setTimeframe(next)
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [timeframe])

  const activeRow = useMemo(
    () => overview?.rows?.find((row) => row.symbol === symbol) || null,
    [overview?.rows, symbol]
  )
  const movers = useMemo(
    () => ({
      gainers: overview?.breadth?.top_gainers || [],
      losers: overview?.breadth?.top_losers || []
    }),
    [overview]
  )
  const watchlistRows = search ? symbols : overview?.rows || []
  const positions = account?.positions || []
  const balances = account?.balances || []
  const recentOrders = account?.recent_orders || []
  const recentFills = account?.recent_fills || []
  const accountBannerTone = !account
    ? (accountError ? 'error' : 'neutral')
    : !account.configured
      ? 'info'
      : account.connected
        ? 'ok'
        : 'error'
  const accountBannerMessage = !account
    ? (accountError || 'Syncing Deepcoin account workspace...')
    : !account.configured
      ? 'Deepcoin account credentials must be configured on the backend. Set DEEPCOIN_API_KEY, DEEPCOIN_SECRET_KEY, and DEEPCOIN_PASSPHRASE, then restart the API.'
      : account.connected
        ? `Deepcoin account connected through the backend signer. Account ${account.account_label}${account.uid ? ` • UID ${account.uid}` : ''} • ${account.primary_currency} • ${account.selected_instrument_id || selectedInstId}`
        : `Deepcoin account sync failed${account.error ? `: ${account.error}` : '.'}`

  return (
    <div className="terminal-workspace">
      <header className="terminal-workspace__header">
        <div className="terminal-workspace__brand">
          <span className="terminal-workspace__title">CZ TERMINAL / DEEPCOIN</span>
          <span className="terminal-workspace__sub">Account-linked execution workspace with market context</span>
        </div>
        <div className="terminal-workspace__controls">
          <input
            ref={searchRef}
            className="terminal-workspace__search"
            value={search}
            onChange={(e) => setSearch(e.target.value.toUpperCase())}
            placeholder="Search symbol (press /)"
          />
          <div className="terminal-workspace__timeframes">
            {TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                type="button"
                className={`terminal-pill ${tf === timeframe ? 'terminal-pill--active' : ''}`}
                onClick={() => setTimeframe(tf)}
              >
                {tf}
              </button>
            ))}
          </div>
          <button type="button" className="terminal-pill" onClick={() => { loadAccount(); loadOverview(); loadDepth(); loadHistory() }}>
            Refresh
          </button>
          <Link className="terminal-pill" to="/journal">
            Journal
          </Link>
          <Link className="terminal-pill" to="/backtest">
            Backtest
          </Link>
          <Link className="terminal-pill" to="/info">
            Legacy Info
          </Link>
        </div>
      </header>

      <section className={`terminal-workspace__banner terminal-workspace__banner--${accountBannerTone}`}>
        <div>
          <strong>Deepcoin account</strong>
          <span>{loading.account ? ' syncing...' : ` ${accountBannerMessage}`}</span>
        </div>
      </section>

      {marketError ? <div className="terminal-workspace__error">{marketError}</div> : null}

      <section className="terminal-workspace__metrics">
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">Connection</div>
          <div className="terminal-kpi__value">{account?.status?.replace('_', ' ') || '--'}</div>
        </div>
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">Account</div>
          <div className="terminal-kpi__value">{account?.account_label || 'primary'}</div>
        </div>
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">UID</div>
          <div className="terminal-kpi__value">{account?.uid || '--'}</div>
        </div>
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">Equity</div>
          <div className="terminal-kpi__value">{fmtMoney(account?.primary_equity)}</div>
        </div>
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">Available</div>
          <div className="terminal-kpi__value">{fmtMoney(account?.primary_available)}</div>
        </div>
        <div className={`terminal-kpi ${((account?.primary_unrealized_pnl || 0) >= 0) ? 'is-up' : 'is-down'}`}>
          <div className="terminal-kpi__label">Unrealized</div>
          <div className="terminal-kpi__value">{fmtSignedMoney(account?.primary_unrealized_pnl)}</div>
        </div>
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">Open Positions</div>
          <div className="terminal-kpi__value">{positions.length || 0}</div>
        </div>
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">Recent Fills</div>
          <div className="terminal-kpi__value">{recentFills.length || 0}</div>
        </div>
        <div className="terminal-kpi">
          <div className="terminal-kpi__label">Selected Market</div>
          <div className="terminal-kpi__value">{symbol}</div>
        </div>
        <div className={`terminal-kpi ${((activeRow?.change_pct_24h || 0) >= 0) ? 'is-up' : 'is-down'}`}>
          <div className="terminal-kpi__label">24h</div>
          <div className="terminal-kpi__value">{fmtPct(activeRow?.change_pct_24h)}</div>
        </div>
      </section>

      <main className="terminal-workspace__grid">
        <div className="terminal-workspace__column">
          <section className="terminal-panel terminal-positions">
            <div className="terminal-panel__head">
              <span>Open Positions</span>
              <span>{loading.account ? 'syncing...' : `${positions.length} open`}</span>
            </div>
            <div className="terminal-positions__list">
              {positions.length ? (
                positions.map((row) => (
                  <div key={`${row.instrument_id}-${row.side}-${row.updated_at_ms || row.size}`} className="terminal-positions__row">
                    <div>
                      <strong>{row.instrument_id}</strong>
                      <span className={`terminal-positions__side ${row.side === 'long' ? 'is-up' : 'is-down'}`}>
                        {row.side}
                      </span>
                    </div>
                    <div>
                      <span>Size</span>
                      <strong>{fmtQty(row.size)}</strong>
                    </div>
                    <div>
                      <span>Entry</span>
                      <strong>{fmtPrice(row.entry_price)}</strong>
                    </div>
                    <div>
                      <span>Mark</span>
                      <strong>{fmtPrice(row.mark_price)}</strong>
                    </div>
                    <div>
                      <span>UPnL</span>
                      <strong className={row.unrealized_pnl >= 0 ? 'is-up' : 'is-down'}>
                        {fmtSignedMoney(row.unrealized_pnl)}
                      </strong>
                    </div>
                  </div>
                ))
              ) : (
                <div className="terminal-empty-state">
                  {account?.configured ? 'No open Deepcoin positions.' : 'Configure backend Deepcoin credentials to load positions.'}
                </div>
              )}
            </div>
          </section>

          <section className="terminal-panel terminal-watchlist">
            <div className="terminal-panel__head">
              <span>Market Watchlist</span>
              <span>{loading.overview ? 'syncing...' : `${watchlistRows.length || 0} symbols`}</span>
            </div>
            <div className="terminal-watchlist__table">
              {watchlistRows.map((row) => (
                <button
                  key={row.symbol}
                  type="button"
                  className={`terminal-watchlist__row ${row.symbol === symbol ? 'is-active' : ''}`}
                  onClick={() => {
                    setSymbol(row.symbol)
                    setSearch('')
                  }}
                >
                  <span className="terminal-watchlist__symbol">{row.symbol}</span>
                  {'last_price' in row ? (
                    <>
                      <span>{fmtPrice(row.last_price)}</span>
                      <span className={(row.change_pct_24h || 0) >= 0 ? 'is-up' : 'is-down'}>{fmtPct(row.change_pct_24h)}</span>
                      <span>{fmtCompact(row.volume_quote_24h)}</span>
                    </>
                  ) : (
                    <>
                      <span className="terminal-watchlist__hint">PERP</span>
                      <span className="terminal-watchlist__hint">USDT</span>
                      <span className="terminal-watchlist__hint">{row.base_asset}</span>
                    </>
                  )}
                </button>
              ))}
            </div>
          </section>
        </div>

        <section className="terminal-panel terminal-market">
          <div className="terminal-panel__head">
            <span>{symbol} {timeframe} Market Context</span>
            <span>{loading.history ? 'loading...' : history?.as_of_utc?.slice(11, 19) || ''} UTC</span>
          </div>
          <MarketChart bars={history?.bars || []} indicators={history?.indicators || {}} />
          <div className="terminal-market__analytics">
            <div>
              <span>Trend Score</span>
              <strong>{Number.isFinite(history?.analytics?.trend_score) ? history.analytics.trend_score.toFixed(5) : '-'}</strong>
            </div>
            <div>
              <span>Momentum 5</span>
              <strong className={(history?.analytics?.momentum_5 || 0) >= 0 ? 'is-up' : 'is-down'}>
                {fmtPct((history?.analytics?.momentum_5 || 0) * 100)}
              </strong>
            </div>
            <div>
              <span>Momentum 30</span>
              <strong className={(history?.analytics?.momentum_30 || 0) >= 0 ? 'is-up' : 'is-down'}>
                {fmtPct((history?.analytics?.momentum_30 || 0) * 100)}
              </strong>
            </div>
            <div>
              <span>VWAP Distance</span>
              <strong className={(history?.analytics?.vwap_distance || 0) >= 0 ? 'is-up' : 'is-down'}>
                {fmtPct((history?.analytics?.vwap_distance || 0) * 100)}
              </strong>
            </div>
          </div>
        </section>

        <div className="terminal-workspace__column">
          <section className="terminal-panel terminal-activity">
            <div className="terminal-panel__head">
              <span>Account Activity</span>
              <span>{account?.selected_instrument_id || selectedInstId || 'all instruments'}</span>
            </div>
            <div className="terminal-activity__section">
              <div className="terminal-panel__subhead">Recent fills</div>
              <div className="terminal-activity__rows">
                {recentFills.length ? (
                  recentFills.map((row) => (
                    <div key={`${row.trade_id}-${row.ts_ms || row.order_id}`} className="terminal-activity__row terminal-activity__row--fills">
                      <span>{fmtTimestamp(row.ts_ms)}</span>
                      <span>{row.instrument_id || '--'}</span>
                      <span className={row.side === 'buy' ? 'is-up' : 'is-down'}>{row.side || '--'}</span>
                      <span>{fmtPrice(row.price)}</span>
                      <span>{fmtQty(row.size)}</span>
                      <span>{row.fee ? `${row.fee.toFixed(4)} ${row.fee_currency || ''}`.trim() : '-'}</span>
                    </div>
                  ))
                ) : (
                  <div className="terminal-empty-state">No fills returned for this account view.</div>
                )}
              </div>
            </div>
            <div className="terminal-activity__section">
              <div className="terminal-panel__subhead">Recent orders</div>
              <div className="terminal-activity__rows">
                {recentOrders.length ? (
                  recentOrders.map((row) => (
                    <div key={`${row.order_id}-${row.updated_at_ms || row.created_at_ms}`} className="terminal-activity__row">
                      <span>{fmtTimestamp(row.updated_at_ms || row.created_at_ms)}</span>
                      <span>{row.instrument_id || '--'}</span>
                      <span className={row.side === 'buy' ? 'is-up' : 'is-down'}>{row.side || '--'}</span>
                      <span>{row.status || '--'}</span>
                      <span>{fmtQty(row.filled_size)}/{fmtQty(row.size)}</span>
                      <span>{fmtPrice(row.price || row.average_fill_price)}</span>
                    </div>
                  ))
                ) : (
                  <div className="terminal-empty-state">No recent orders returned for this account view.</div>
                )}
              </div>
            </div>
          </section>

          <section className="terminal-panel terminal-flow">
            <div className="terminal-panel__head">
              <span>Depth + Tape</span>
              <span>{loading.depth ? 'syncing...' : `${depth?.trades?.length || 0} prints`}</span>
            </div>
            <DepthLadder bids={depth?.bids || []} asks={depth?.asks || []} />
            <div className="terminal-flow__tape">
              {(depth?.trades || []).slice(0, 40).map((row) => (
                <div key={`${row.ts}-${row.price}-${row.qty}`} className="terminal-flow__trade">
                  <span>{new Date(row.ts).toLocaleTimeString()}</span>
                  <span className={row.side === 'buy' ? 'is-up' : 'is-down'}>{fmtPrice(row.price)}</span>
                  <span>{row.qty.toLocaleString(undefined, { maximumFractionDigits: 3 })}</span>
                  <span>{fmtCompact(row.notional)}</span>
                </div>
              ))}
            </div>
          </section>
        </div>
      </main>

      <section className="terminal-workspace__bottom">
        <div className="terminal-panel">
          <div className="terminal-panel__head">
            <span>Balances</span>
            <span>{account?.primary_currency || 'USDT'}</span>
          </div>
          <div className="terminal-balances">
            {balances.length ? (
              balances.slice(0, 6).map((row) => (
                <div key={row.currency} className="terminal-balance__row">
                  <span>{row.currency}</span>
                  <span>{fmtMoney(row.equity)}</span>
                  <span>{fmtMoney(row.available)}</span>
                  <span className={row.unrealized_pnl >= 0 ? 'is-up' : 'is-down'}>
                    {fmtSignedMoney(row.unrealized_pnl)}
                  </span>
                </div>
              ))
            ) : (
              <div className="terminal-empty-state">No balances loaded.</div>
            )}
          </div>
        </div>
        <div className="terminal-panel">
          <div className="terminal-panel__head">
            <span>Top Gainers</span>
            <span>{overview?.source || ''}</span>
          </div>
          <div className="terminal-movers">
            {movers.gainers.slice(0, 6).map((row) => (
              <div key={`g-${row.symbol}`} className="terminal-movers__row">
                <span>{row.symbol}</span>
                <span>{fmtPrice(row.last_price)}</span>
                <span className="is-up">{fmtPct(row.change_pct_24h)}</span>
                <span>{fmtCompact(row.volume_quote_24h)}</span>
              </div>
            ))}
          </div>
        </div>
        <div className="terminal-panel">
          <div className="terminal-panel__head">
            <span>Top Losers</span>
            <span>Liquidity Radar</span>
          </div>
          <div className="terminal-movers">
            {movers.losers.slice(0, 6).map((row) => (
              <div key={`l-${row.symbol}`} className="terminal-movers__row">
                <span>{row.symbol}</span>
                <span>{fmtPrice(row.last_price)}</span>
                <span className="is-down">{fmtPct(row.change_pct_24h)}</span>
                <span>{fmtCompact(row.volume_quote_24h)}</span>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  )
}
