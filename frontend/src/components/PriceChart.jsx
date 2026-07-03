import { useEffect, useRef } from 'react'
import { Chart, BarController, LineController, LineElement, BarElement, PointElement, LinearScale, CategoryScale, Tooltip } from 'chart.js'
import './PriceChart.css'

Chart.register(BarController, LineController, LineElement, BarElement, PointElement, LinearScale, CategoryScale, Tooltip)

export default function PriceChart({ trades }) {
    const chartRef = useRef(null)
    const chartInstance = useRef(null)

    useEffect(() => {
        if (!chartRef.current || trades.length < 10) return

        const ctx = chartRef.current.getContext('2d')
        if (chartInstance.current) chartInstance.current.destroy()

        const displayTrades = trades.slice(0, 100).reverse()
        const prices = displayTrades.map(t => t.price)
        const volumes = displayTrades.map(t => t.value)

        // Use wider lookback for stable Y-axis (prevents bouncing)
        const allRecentPrices = trades.slice(0, 200).map(t => t.price)
        const minPrice = Math.min(...allRecentPrices)
        const maxPrice = Math.max(...allRecentPrices)
        const priceRange = maxPrice - minPrice
        const padding = priceRange * 0.10 // 10% padding for stability
        const maxVolume = Math.max(...volumes, 1)

        chartInstance.current = new Chart(ctx, {
            type: 'bar',
            data: {
                labels: displayTrades.map(t => t.time),
                datasets: [{
                    label: 'Price',
                    type: 'line',
                    data: prices,
                    borderColor: '#00d4ff',
                    backgroundColor: 'rgba(0,212,255,0.05)',
                    borderWidth: 2,
                    tension: 0.2,
                    fill: true,
                    pointRadius: 0,
                    yAxisID: 'y',
                    order: 1
                }, {
                    label: 'Volume',
                    type: 'bar',
                    data: volumes,
                    backgroundColor: displayTrades.map(t => t.isBuy ? 'rgba(0,255,136,0.1)' : 'rgba(255,51,102,0.1)'),
                    yAxisID: 'y1',
                    order: 2
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false, // Disable animation to prevent bouncing
                plugins: {
                    legend: { display: true, position: 'top', labels: { color: '#8b92b6', font: { size: 11 }, usePointStyle: true } },
                    tooltip: {
                        mode: 'index',
                        backgroundColor: 'rgba(26,31,58,0.9)',
                        titleColor: '#fff',
                        bodyColor: '#8b92b6',
                        borderColor: '#00d4ff',
                        borderWidth: 1
                    }
                },
                scales: {
                    y: {
                        position: 'left',
                        min: minPrice - padding,
                        max: maxPrice + padding,
                        grid: { color: 'rgba(139,146,182,0.1)' },
                        ticks: { color: '#8b92b6', callback: v => '$' + v.toLocaleString() },
                        title: { display: true, text: 'Price', color: '#00d4ff', font: { size: 12, weight: 'bold' } }
                    },
                    y1: {
                        position: 'right',
                        grid: { display: false },
                        max: maxVolume * 25,
                        min: 0,
                        ticks: { color: '#8b92b6', callback: v => v >= 1000 ? '$' + (v / 1000).toFixed(1) + 'K' : '$' + v.toFixed(0) },
                        title: { display: true, text: 'Volume', color: '#b24cff', font: { size: 12, weight: 'bold' } }
                    },
                    x: {
                        grid: { color: 'rgba(139,146,182,0.1)' },
                        ticks: { color: '#8b92b6', maxTicksLimit: 12 }
                    }
                }
            }
        })

        return () => { if (chartInstance.current) chartInstance.current.destroy() }
    }, [trades])

    return (
        <div className="card">
            <div className="card-header">
                <span>TICK-LEVEL PRICE + VOLUME (LIVE)</span>
                <span className="chart-info-badge">{Math.min(trades.length, 100)} ticks • ~3-5min</span>
                <span className="status-dot"></span>
            </div>
            <div className="chart-container">
                <canvas ref={chartRef}></canvas>
            </div>
        </div>
    )
}
