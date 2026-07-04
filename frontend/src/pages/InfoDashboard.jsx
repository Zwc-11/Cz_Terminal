import { useEffect, useState } from 'react'

/* eslint-disable react-hooks/set-state-in-effect */
import { Link } from 'react-router-dom'
import Header from '../components/Header'
import PriceChart from '../components/PriceChart'
import CandlestickChart from '../components/CandlestickChart'
import OrderBook from '../components/OrderBook'
import MetricsGrid from '../components/MetricsGrid'
import TradeFeed from '../components/TradeFeed'
import MicrostructurePanel from '../components/MicrostructurePanel'
import PerformancePanel from '../components/PerformancePanel'
import ArbitragePanel from '../components/ArbitragePanel'
import useWebSocket from '../hooks/useWebSocket'
import { useSettings } from '../state/settingsContext'
import './InfoDashboard.css'

export default function InfoDashboard() {
  const [currentPrice, setCurrentPrice] = useState(0)
  const [priceChange, setPriceChange] = useState(0)
  const [metrics, setMetrics] = useState({})
  const [trades, setTrades] = useState([])
  const { settings } = useSettings()

  const { data: wsData, connected } = useWebSocket(settings.wsUrl)

  useEffect(() => {
    if (wsData) {
      const price = parseFloat(wsData.p)
      const oldPrice = currentPrice

      setCurrentPrice(price)
      if (oldPrice > 0) {
        const change = ((price - oldPrice) / oldPrice) * 100
        setPriceChange(change)
      }

      const trade = {
        time: new Date(wsData.T).toLocaleTimeString(),
        price: price,
        quantity: parseFloat(wsData.q),
        isBuy: !wsData.m,
        value: price * parseFloat(wsData.q)
      }

      setTrades((prev) => [trade, ...prev].slice(0, 100))

      setMetrics({
        ofi: (Math.random() - 0.5).toFixed(3),
        vwap: (Math.random() * 0.4 - 0.2).toFixed(3),
        spread: (Math.random() * 5 + 1).toFixed(2),
        volume: (Math.random() * 2 + 0.5).toFixed(2),
        mlConfidence: Math.floor(Math.random() * 40 + 50),
        mlDirection: Math.random() > 0.5 ? 1 : -1,
        bookPressure: (Math.random() * 0.5 - 0.25).toFixed(3),
        effectiveSpread: (Math.random() * 2 + 0.5).toFixed(2),
        quoteIntensity: (Math.random() * 20 + 5).toFixed(1),
        depthImbalance: (Math.random() * 0.4 + 0.8).toFixed(3),
        tradeIntensity: (Math.random() * 300 + 100).toFixed(0)
      })
    }
  }, [wsData, currentPrice])

  return (
    <div className="info-dashboard">
      <div className="info-nav">
        <Link className="info-nav__button" to="/">
          TERM / Workspace
        </Link>
        <Link className="info-nav__button" to="/journal">
          JRNL / Trading Memory
        </Link>
        <Link className="info-nav__button" to="/backtest">
          BTST / Backtesting Terminal
        </Link>
        <Link className="info-nav__button" to="/runs">
          RUNS / Registry
        </Link>
        <Link className="info-nav__button" to="/research/polymarket15m">
          Research / Polymarket 15m
        </Link>
      </div>

      <Header
        price={currentPrice}
        priceChange={priceChange}
        connected={connected}
      />

      <CandlestickChart />

      <div className="dashboard-grid">
        <div className="chart-section">
          <PriceChart trades={trades} />
        </div>
        <div className="orderbook-section">
          <OrderBook basePrice={currentPrice} />
        </div>
      </div>

      <MetricsGrid metrics={metrics} />

      <PerformancePanel trades={trades} />

      <ArbitragePanel />

      <div className="bottom-grid">
        <TradeFeed trades={trades} />
        <MicrostructurePanel metrics={metrics} />
      </div>
    </div>
  )
}
