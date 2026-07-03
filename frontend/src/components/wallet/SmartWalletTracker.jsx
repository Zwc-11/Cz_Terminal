import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  deleteWalletWatchlist,
  fetchWalletFeed,
  fetchWalletMetrics,
  fetchWalletProviders,
  fetchWalletSignals,
  fetchWalletWatchlist,
  postWalletDiscovery,
  postWalletWatchlist
} from '../../api/client'
import './SmartWalletTracker.css'

const fmtUsd = (v) =>
  Number.isFinite(v)
    ? Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 2 }).format(v)
    : '-'

const fmtPct = (v) =>
  Number.isFinite(v)
    ? `${(v * 100).toLocaleString(undefined, { maximumFractionDigits: 2 })}%`
    : '-'

export default function SmartWalletTracker({ activeSymbol = 'BTCUSDT' }) {
  const [providers, setProviders] = useState([])
  const [watchlist, setWatchlist] = useState([])
  const [metrics, setMetrics] = useState([])
  const [feed, setFeed] = useState([])
  const [signals, setSignals] = useState([])
  const [discovery, setDiscovery] = useState([])
  const [discoverProvider, setDiscoverProvider] = useState('nansen')
  const [discoverToken, setDiscoverToken] = useState('BTC')
  const [newWallet, setNewWallet] = useState({
    name: '',
    address: '',
    provider: 'hyperliquid',
    chain: 'hyperliquid',
    tags: ''
  })
  const [loading, setLoading] = useState({
    providers: false,
    watchlist: false,
    metrics: false,
    feed: false,
    signals: false,
    discovery: false
  })
  const [error, setError] = useState('')
  const [warnings, setWarnings] = useState([])

  const walletMap = useMemo(() => {
    const map = new Map()
    watchlist.forEach((row) => {
      map.set(row.id, row)
    })
    return map
  }, [watchlist])

  const loadProviders = useCallback(async () => {
    setLoading((prev) => ({ ...prev, providers: true }))
    try {
      const data = await fetchWalletProviders()
      setProviders(data.providers || [])
    } catch (err) {
      setError(err.message || 'Failed to load wallet providers')
    } finally {
      setLoading((prev) => ({ ...prev, providers: false }))
    }
  }, [])

  const loadWatchlist = useCallback(async () => {
    setLoading((prev) => ({ ...prev, watchlist: true }))
    try {
      const data = await fetchWalletWatchlist()
      setWatchlist(data.rows || [])
    } catch (err) {
      setError(err.message || 'Failed to load wallet watchlist')
    } finally {
      setLoading((prev) => ({ ...prev, watchlist: false }))
    }
  }, [])

  const loadMetrics = useCallback(async () => {
    setLoading((prev) => ({ ...prev, metrics: true }))
    try {
      const data = await fetchWalletMetrics({ hours: 72 })
      setMetrics(data.rows || [])
    } catch (err) {
      setError(err.message || 'Failed to load wallet metrics')
    } finally {
      setLoading((prev) => ({ ...prev, metrics: false }))
    }
  }, [])

  const loadFeed = useCallback(async () => {
    setLoading((prev) => ({ ...prev, feed: true }))
    try {
      const data = await fetchWalletFeed({ hours: 72, limit: 120 })
      setFeed(data.rows || [])
    } catch (err) {
      setError(err.message || 'Failed to load wallet feed')
    } finally {
      setLoading((prev) => ({ ...prev, feed: false }))
    }
  }, [])

  const loadSignals = useCallback(async () => {
    setLoading((prev) => ({ ...prev, signals: true }))
    try {
      const data = await fetchWalletSignals({ hours: 72, limit: 20 })
      setSignals(data.rows || [])
    } catch (err) {
      setError(err.message || 'Failed to load follow signals')
    } finally {
      setLoading((prev) => ({ ...prev, signals: false }))
    }
  }, [])

  const loadAll = useCallback(async () => {
    setError('')
    await Promise.all([loadWatchlist(), loadMetrics(), loadFeed(), loadSignals()])
  }, [loadFeed, loadMetrics, loadSignals, loadWatchlist])

  useEffect(() => {
    loadProviders()
    loadAll()
    const fast = setInterval(() => {
      loadMetrics()
      loadSignals()
    }, 20000)
    const medium = setInterval(() => {
      loadFeed()
    }, 9000)
    return () => {
      clearInterval(fast)
      clearInterval(medium)
    }
  }, [loadAll, loadFeed, loadMetrics, loadProviders, loadSignals])

  useEffect(() => {
    if (!activeSymbol) {
      return
    }
    const base = activeSymbol.replace(/USDT$/i, '').replace(/USD$/i, '').trim()
    if (base) {
      setDiscoverToken(base)
    }
  }, [activeSymbol])

  const runDiscovery = async () => {
    setLoading((prev) => ({ ...prev, discovery: true }))
    setWarnings([])
    try {
      const data = await postWalletDiscovery({
        provider: discoverProvider,
        token_symbol: discoverToken,
        limit: 40,
        only_new_positions: true
      })
      setDiscovery(data.rows || [])
      setWarnings([])
    } catch (err) {
      setError(err.message || 'Discovery failed')
    } finally {
      setLoading((prev) => ({ ...prev, discovery: false }))
    }
  }

  const addWallet = async (payload) => {
    try {
      await postWalletWatchlist(payload)
      await loadAll()
    } catch (err) {
      setError(err.message || 'Failed to add wallet')
    }
  }

  const handleManualAdd = async (evt) => {
    evt.preventDefault()
    const tags = newWallet.tags
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean)
    await addWallet({
      name: newWallet.name,
      address: newWallet.address,
      provider: newWallet.provider,
      chain: newWallet.chain,
      tags
    })
    setNewWallet((prev) => ({ ...prev, address: '', name: '', tags: '' }))
  }

  const removeWallet = async (walletId) => {
    try {
      await deleteWalletWatchlist(walletId)
      await loadAll()
    } catch (err) {
      setError(err.message || 'Failed to remove wallet')
    }
  }

  return (
    <section className="wallet-tracker">
      <header className="wallet-tracker__head">
        <div>
          <h3>Smart Wallet Radar</h3>
          <p>Discovery, performance ranking, live feed, and copy-style signals.</p>
        </div>
        <div className="wallet-tracker__actions">
          <button type="button" onClick={loadAll}>Refresh</button>
        </div>
      </header>

      {error ? <div className="wallet-tracker__error">{error}</div> : null}
      {warnings.length > 0 ? (
        <div className="wallet-tracker__warning">
          {warnings.map((w) => <div key={w}>{w}</div>)}
        </div>
      ) : null}

      <div className="wallet-tracker__providers">
        {(providers || []).map((row) => (
          <div key={row.id} className={`wallet-provider wallet-provider--${row.status}`}>
            <span>{row.name}</span>
            <strong>{row.status}</strong>
          </div>
        ))}
        {loading.providers ? <div className="wallet-provider">Loading providers...</div> : null}
      </div>

      <div className="wallet-tracker__grid">
        <div className="wallet-panel">
          <div className="wallet-panel__title">Discover Smart Wallets</div>
          <div className="wallet-panel__controls">
            <select value={discoverProvider} onChange={(e) => setDiscoverProvider(e.target.value)}>
              <option value="nansen">Nansen (API key)</option>
              <option value="static">Static fallback</option>
            </select>
            <input
              value={discoverToken}
              onChange={(e) => setDiscoverToken(e.target.value.toUpperCase())}
              placeholder="Token symbol"
            />
            <button type="button" onClick={runDiscovery}>
              {loading.discovery ? 'Scanning...' : 'Scan'}
            </button>
          </div>
          <div className="wallet-discovery">
            {discovery.map((row) => (
              <div key={`${row.provider}-${row.address}`} className="wallet-discovery__row">
                <div>
                  <strong>{row.name || row.address}</strong>
                  <span>{row.address}</span>
                </div>
                <div>{fmtUsd(row.notional_usd)}</div>
                <div>{row.trade_count}</div>
                <div>{row.score.toFixed(2)}</div>
                <button
                  type="button"
                  disabled={walletMap.has(`${row.provider}:${row.address.toLowerCase()}`)}
                  onClick={() =>
                    addWallet({
                      name: row.name || row.address,
                      address: row.address,
                      provider: row.provider || 'hyperliquid',
                      chain: row.chain || 'hyperliquid',
                      tags: ['smart']
                    })
                  }
                >
                  Add
                </button>
              </div>
            ))}
            {!loading.discovery && discovery.length === 0 ? (
              <div className="wallet-discovery__empty">No discovery rows yet. Run scan.</div>
            ) : null}
          </div>
        </div>

        <div className="wallet-panel">
          <div className="wallet-panel__title">Watchlist & Performance</div>
          <form className="wallet-add" onSubmit={handleManualAdd}>
            <input
              value={newWallet.name}
              onChange={(e) => setNewWallet((prev) => ({ ...prev, name: e.target.value }))}
              placeholder="Name"
            />
            <input
              value={newWallet.address}
              onChange={(e) => setNewWallet((prev) => ({ ...prev, address: e.target.value }))}
              placeholder="0x wallet address"
              required
            />
            <select
              value={newWallet.provider}
              onChange={(e) => setNewWallet((prev) => ({ ...prev, provider: e.target.value }))}
            >
              <option value="hyperliquid">hyperliquid</option>
              <option value="nansen">nansen</option>
              <option value="ethplorer">ethplorer</option>
              <option value="etherscan">etherscan</option>
              <option value="debank">debank</option>
            </select>
            <input
              value={newWallet.tags}
              onChange={(e) => setNewWallet((prev) => ({ ...prev, tags: e.target.value }))}
              placeholder="tags comma separated"
            />
            <button type="submit">Add Wallet</button>
          </form>
          <div className="wallet-metrics">
            {(metrics || []).map((row) => (
              <div key={row.wallet_id} className="wallet-metrics__row">
                <div className="wallet-metrics__main">
                  <strong>{row.wallet_name}</strong>
                  <span>{row.address}</span>
                  <small>{row.provider}</small>
                </div>
                <div>{row.score.toFixed(1)}</div>
                <div className={row.realized_pnl_usd >= 0 ? 'is-up' : 'is-down'}>
                  {fmtUsd(row.realized_pnl_usd)}
                </div>
                <div>{fmtPct(row.win_rate)}</div>
                <div>{row.trade_count}</div>
                <button type="button" onClick={() => removeWallet(row.wallet_id)}>Remove</button>
              </div>
            ))}
            {loading.metrics ? <div className="wallet-metrics__empty">Calculating metrics...</div> : null}
          </div>
        </div>

        <div className="wallet-panel">
          <div className="wallet-panel__title">Follow Signals & Live Feed</div>
          <div className="wallet-signals">
            {(signals || []).slice(0, 8).map((row) => (
              <div key={`${row.symbol}-${row.direction}`} className="wallet-signals__row">
                <strong>{row.symbol}</strong>
                <span className={row.direction === 'long' ? 'is-up' : 'is-down'}>{row.direction.toUpperCase()}</span>
                <span>{(row.confidence * 100).toFixed(1)}%</span>
                <span>{row.buy_wallet_count}/{row.sell_wallet_count}</span>
              </div>
            ))}
          </div>
          <div className="wallet-feed">
            {(feed || []).slice(0, 40).map((row) => (
              <div key={`${row.wallet_id}-${row.ts}-${row.tx_hash}`} className="wallet-feed__row">
                <span>{new Date(row.ts).toLocaleTimeString()}</span>
                <span>{row.wallet_name}</span>
                <span>{row.symbol}</span>
                <span className={row.side === 'long' || row.side === 'buy' ? 'is-up' : 'is-down'}>
                  {row.side}
                </span>
                <span>{fmtUsd(row.value_usd)}</span>
                <span className={row.pnl_usd >= 0 ? 'is-up' : 'is-down'}>{fmtUsd(row.pnl_usd)}</span>
              </div>
            ))}
            {loading.feed ? <div className="wallet-feed__empty">Streaming wallet flow...</div> : null}
          </div>
        </div>
      </div>
    </section>
  )
}
