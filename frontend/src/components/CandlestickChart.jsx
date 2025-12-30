import { useEffect, useRef, useState } from 'react'
import {
  Chart,
  BarController,
  LineController,
  LineElement,
  BarElement,
  PointElement,
  LinearScale,
  CategoryScale,
  Tooltip,
  Legend
} from 'chart.js'
import { fetchMarketBars, getApiBaseUrl } from '../api/client'
import { useSettings } from '../state/settingsContext'
import './CandlestickChart.css'

Chart.register(BarController, LineController, LineElement, BarElement, PointElement, LinearScale, CategoryScale, Tooltip, Legend)

const toLabel = (value) => {
  const ts = Number(value)
  if (!Number.isFinite(ts)) return '--'
  const tsMs = ts < 1e12 ? ts * 1000 : ts
  return new Date(tsMs).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

export default function CandlestickChart() {
  const chartRef = useRef(null)
  const chartInstance = useRef(null)
  const { settings } = useSettings()
  const [timeframe, setTimeframe] = useState(settings.timeframe || '5m')
  const [candleData, setCandleData] = useState([])
  const [loading, setLoading] = useState(true)
  const [status, setStatus] = useState('')
  const [sourceLabel, setSourceLabel] = useState('Local')
  const [sourceNote, setSourceNote] = useState('')

  const fetchBinanceCandles = async (symbol, tf) => {
    const interval = tf
    const response = await fetch(
      `https://api.binance.com/api/v3/klines?symbol=${symbol}&interval=${interval}&limit=120`
    )
    if (!response.ok) {
      throw new Error('Failed to load Binance candles')
    }
    const data = await response.json()
    return data.map((k) => ({
      time: toLabel(k[0]),
      open: parseFloat(k[1]),
      high: parseFloat(k[2]),
      low: parseFloat(k[3]),
      close: parseFloat(k[4]),
      volume: parseFloat(k[5]) * parseFloat(k[4]),
      isGreen: parseFloat(k[4]) >= parseFloat(k[1])
    }))
  }

  useEffect(() => {
    if (settings.timeframe) {
      setTimeframe(settings.timeframe)
    }
  }, [settings.timeframe])

  useEffect(() => {
    const fetchCandles = async () => {
      setLoading(true)
      setStatus('')
      setSourceNote('')
      try {
        const symbol = settings.symbol || 'BTCUSDT'
        const backendUrl = getApiBaseUrl()
        if (backendUrl) {
          try {
            const response = await fetchMarketBars({
              symbol,
              tf: timeframe
            })
            const rows = response.rows || []
            if (rows.length === 0) {
              throw new Error('No local bars available')
            }
            const sliced = rows.slice(-120)
            const candles = sliced.map((bar) => {
              const ts = Number(bar.ts)
              const tsMs = Number.isFinite(ts) ? (ts < 1e12 ? ts * 1000 : ts) : 0
              return {
                time: toLabel(tsMs),
                open: Number(bar.open),
                high: Number(bar.high),
                low: Number(bar.low),
                close: Number(bar.close),
                volume: Number(bar.volume ?? 0),
                isGreen: Number(bar.close) >= Number(bar.open)
              }
            })
            setCandleData(candles)
            setSourceLabel('Local')
            setLoading(false)
            return
          } catch (error) {
            setSourceNote('Backend unavailable, using Binance API')
          }
        }
        const candles = await fetchBinanceCandles(symbol, timeframe)
        setCandleData(candles)
        setSourceLabel('Binance')
      } catch (error) {
        setStatus(error.message || 'Failed to load candles')
      }
      setLoading(false)
    }

    fetchCandles()
  }, [settings.symbol, timeframe])

  useEffect(() => {
    if (!chartRef.current || candleData.length === 0) return
    const ctx = chartRef.current.getContext('2d')
    if (chartInstance.current) chartInstance.current.destroy()

    const minPrice = Math.min(...candleData.map((c) => c.low))
    const maxPrice = Math.max(...candleData.map((c) => c.high))
    const priceRange = maxPrice - minPrice
    const padding = priceRange * 0.05

    chartInstance.current = new Chart(ctx, {
      type: 'line',
      data: {
        labels: candleData.map((c) => c.time),
        datasets: [
          {
            label: 'Price',
            data: candleData.map((c) => c.close),
            borderColor: '#38bdf8',
            borderWidth: 2,
            pointRadius: 0
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        layout: {
          padding: {
            right: 30,
            left: 10,
            top: 10,
            bottom: 10
          }
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            mode: 'index',
            backgroundColor: 'rgba(15, 23, 42, 0.95)',
            titleColor: '#fff',
            bodyColor: '#cbd5f5',
            borderColor: '#38bdf8',
            borderWidth: 1,
            callbacks: {
              afterTitle: (ctx) => {
                const c = candleData[ctx[0].dataIndex]
                return [
                  `O: $${c.open.toFixed(2)}`,
                  `H: $${c.high.toFixed(2)}`,
                  `L: $${c.low.toFixed(2)}`,
                  `C: $${c.close.toFixed(2)}`
                ]
              }
            }
          }
        },
        scales: {
          y: {
            position: 'left',
            min: minPrice - padding,
            max: maxPrice + padding,
            grid: { color: 'rgba(148, 163, 184, 0.12)' },
            ticks: { color: '#94a3b8', callback: (v) => '$' + v.toLocaleString() },
            title: { display: true, text: 'Price', color: '#38bdf8', font: { size: 12, weight: 'bold' } }
          },
          x: {
            grid: { color: 'rgba(148, 163, 184, 0.05)' },
            ticks: { color: '#94a3b8', maxTicksLimit: 12 }
          }
        }
      },
      plugins: [
        {
          id: 'candlestickAndVolumeProfile',
          afterDatasetsDraw: (chart) => {
            const ctx = chart.ctx
            const xAxis = chart.scales.x
            const yAxis = chart.scales.y

            candleData.forEach((c, i) => {
              const x = xAxis.getPixelForValue(i)
              const yH = yAxis.getPixelForValue(c.high)
              const yL = yAxis.getPixelForValue(c.low)
              const yO = yAxis.getPixelForValue(c.open)
              const yC = yAxis.getPixelForValue(c.close)
              const color = c.isGreen ? '#22c55e' : '#ef4444'

              ctx.strokeStyle = color
              ctx.lineWidth = 1.5
              ctx.beginPath()
              ctx.moveTo(x, yH)
              ctx.lineTo(x, yL)
              ctx.stroke()

              ctx.fillStyle = color
              ctx.fillRect(x - 4, Math.min(yO, yC), 8, Math.abs(yO - yC) || 1)
            })

            const priceStep = (maxPrice - minPrice) / 30
            const volumeProfile = {}

            candleData.forEach((c) => {
              const priceLevels = [c.open, c.high, c.low, c.close]
              priceLevels.forEach((price) => {
                const bucket = Math.floor((price - minPrice) / priceStep)
                if (!volumeProfile[bucket]) {
                  volumeProfile[bucket] = { total: 0, buy: 0, sell: 0 }
                }
                const vol = c.volume / 4
                volumeProfile[bucket].total += vol
                if (c.isGreen) {
                  volumeProfile[bucket].buy += vol
                } else {
                  volumeProfile[bucket].sell += vol
                }
              })
            })

            const maxVol = Math.max(...Object.values(volumeProfile).map((v) => v.total))
            const chartWidth = chart.width
            const maxBarWidth = chartWidth * 0.15

            Object.keys(volumeProfile).forEach((bucket) => {
              const vol = volumeProfile[bucket]
              const price = minPrice + parseInt(bucket, 10) * priceStep
              const y = yAxis.getPixelForValue(price)
              const barWidth = (vol.total / maxVol) * maxBarWidth
              const x = chartWidth - barWidth - 30

              const buyWidth = (vol.buy / vol.total) * barWidth
              ctx.fillStyle = 'rgba(34, 197, 94, 0.4)'
              ctx.fillRect(x, y - 3, buyWidth, 6)

              ctx.fillStyle = 'rgba(239, 68, 68, 0.4)'
              ctx.fillRect(x + buyWidth, y - 3, barWidth - buyWidth, 6)
            })

            const pocBucket = Object.keys(volumeProfile).reduce((a, b) =>
              volumeProfile[a].total > volumeProfile[b].total ? a : b
            )
            const pocPrice = minPrice + parseInt(pocBucket, 10) * priceStep
            const pocY = yAxis.getPixelForValue(pocPrice)

            ctx.strokeStyle = '#fbbf24'
            ctx.lineWidth = 2
            ctx.setLineDash([5, 5])
            ctx.beginPath()
            ctx.moveTo(0, pocY)
            ctx.lineTo(chartWidth, pocY)
            ctx.stroke()
            ctx.setLineDash([])
          }
        }
      ]
    })

    return () => {
      if (chartInstance.current) chartInstance.current.destroy()
    }
  }, [candleData])

  const timeframes = [
    { key: '5m', label: '5M' },
    { key: '15m', label: '15M' },
    { key: '1h', label: '1H' },
    { key: '4h', label: '4H' },
    { key: '1d', label: '1D' }
  ]

  return (
    <div className="card candlestick-chart-card">
      <div className="card-header">
        <span>Candlestick + Volume Profile ({sourceLabel})</span>
        <div className="timeframe-selector">
          {timeframes.map((tf) => (
            <button
              key={tf.key}
              className={`tf-button ${timeframe === tf.key ? 'active' : ''}`}
              onClick={() => setTimeframe(tf.key)}
            >
              {tf.label}
            </button>
          ))}
        </div>
        <span className="status-dot"></span>
      </div>
      <div className="candlestick-container">
        {loading ? (
          <div className="loading">
            <div className="spinner"></div>
            Loading {timeframe} bars...
          </div>
        ) : status ? (
          <div className="loading">{status}</div>
        ) : (
          <canvas ref={chartRef}></canvas>
        )}
      </div>
      <div className="chart-info">
        <span>
          {candleData.length} candles | Volume profile | POC highlighted{sourceNote ? ` | ${sourceNote}` : ''}
        </span>
      </div>
    </div>
  )
}
