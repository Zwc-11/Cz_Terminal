import { useEffect, useMemo, useRef } from 'react'
import { Chart, LineController, BarController, LineElement, BarElement, PointElement, LinearScale, CategoryScale, Tooltip, Filler, Legend } from 'chart.js'
import './AdvancedChart.css'

Chart.register(LineController, BarController, LineElement, BarElement, PointElement, LinearScale, CategoryScale, Tooltip, Filler, Legend)

export default function AdvancedChart({ trades }) {
    const chartRef = useRef(null)
    const chartInstance = useRef(null)

    useEffect(() => {
        if (!chartRef.current || trades.length === 0) return

        const ctx = chartRef.current.getContext('2d')

        if (chartInstance.current) {
            chartInstance.current.destroy()
        }

        const recentTrades = trades.slice(0, 60).reverse()
        const labels = recentTrades.map(t => t.time)
        const prices = recentTrades.map(t => t.price)
        const volumes = recentTrades.map(t => t.value)
        const volumeColors = recentTrades.map(t => t.isBuy ? 'rgba(0,255,136,0.5)' : 'rgba(255,51,102,0.5)')

        const maxVolume = Math.max(...volumes, 1)

        chartInstance.current = new Chart(ctx, {
            type: 'bar',
            data: {
                labels: labels,
                datasets: [{
                    label: 'BTC Price',
                    type: 'line',
                    data: prices,
                    borderColor: '#00d4ff',
                    backgroundColor: 'rgba(0,212,255,0.05)',
                    borderWidth: 2,
                    tension: 0.4,
                    fill: true,
                    pointRadius: 0,
                    yAxisID: 'y',
                    order: 1
                }, {
                    label: 'Volume',
                    type: 'bar',
                    data: volumes,
                    backgroundColor: volumeColors,
                    borderWidth: 0,
                    yAxisID: 'y1',
                    order: 2,
                    barPercentage: 0.8,
                    categoryPercentage: 0.9
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: {
                    mode: 'index',
                    intersect: false
                },
                plugins: {
                    legend: {
                        display: true,
                        position: 'top',
                        labels: {
                            color: '#8b92b6',
                            usePointStyle: true,
                            font: { size: 11 }
                        }
                    },
                    tooltip: {
                        mode: 'index',
                        intersect: false,
                        backgroundColor: 'rgba(26,31,58,0.95)',
                        titleColor: '#fff',
                        bodyColor: '#8b92b6',
                        borderColor: '#00d4ff',
                        borderWidth: 1,
                        padding: 12,
                        callbacks: {
                            label: function (context) {
                                let label = context.dataset.label || ''
                                if (label) label += ': '
                                if (context.parsed.y !== null) {
                                    if (context.datasetIndex === 0) {
                                        label += '$' + context.parsed.y.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
                                    } else {
                                        label += '$' + context.parsed.y.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 })
                                    }
                                }
                                return label
                            }
                        }
                    }
                },
                scales: {
                    y: {
                        type: 'linear',
                        position: 'left',
                        grid: { color: 'rgba(139,146,182,0.08)' },
                        ticks: {
                            color: '#8b92b6',
                            callback: v => '$' + v.toLocaleString(),
                            font: { size: 11 }
                        },
                        title: {
                            display: true,
                            text: 'Price',
                            color: '#00d4ff',
                            font: { size: 12, weight: 'bold' }
                        }
                    },
                    y1: {
                        type: 'linear',
                        position: 'right',
                        grid: { display: false },
                        max: maxVolume * 10,
                        min: 0,
                        ticks: {
                            color: '#8b92b6',
                            callback: v => '$' + v.toFixed(0),
                            font: { size: 11 }
                        },
                        title: {
                            display: true,
                            text: 'Volume',
                            color: '#b24cff',
                            font: { size: 12, weight: 'bold' }
                        }
                    },
                    x: {
                        grid: { color: 'rgba(139,146,182,0.05)' },
                        ticks: {
                            color: '#8b92b6',
                            maxTicksLimit: 10,
                            font: { size: 10 }
                        }
                    }
                }
            }
        })

        return () => {
            if (chartInstance.current) chartInstance.current.destroy()
        }
    }, [trades])

    const volumeData = useMemo(() => {
        if (trades.length === 0) {
            return { buyPercent: 50, sellPercent: 50 }
        }
        const recent = trades.slice(0, 20)
        const buyVolume = recent.filter(t => t.isBuy).reduce((sum, t) => sum + t.value, 0)
        const sellVolume = recent.filter(t => !t.isBuy).reduce((sum, t) => sum + t.value, 0)
        const totalVolume = buyVolume + sellVolume

        return {
            buyVolume,
            sellVolume,
            totalVolume,
            buyPercent: totalVolume > 0 ? (buyVolume / totalVolume) * 100 : 50,
            sellPercent: totalVolume > 0 ? (sellVolume / totalVolume) * 100 : 50
        }
    }, [trades])

    return (
        <div className="card advanced-chart-card">
            <div className="card-header">
                <span>PRICE + VOLUME ANALYSIS</span>
                <div className="volume-indicators">
                    <div className="volume-stat">
                        <span className="buy-indicator">BUY {volumeData.buyPercent?.toFixed(1)}%</span>
                    </div>
                    <div className="volume-stat">
                        <span className="sell-indicator">SELL {volumeData.sellPercent?.toFixed(1)}%</span>
                    </div>
                    <span className="status-dot"></span>
                </div>
            </div>
            <div className="advanced-chart-container">
                <canvas ref={chartRef}></canvas>
            </div>
        </div>
    )
}
