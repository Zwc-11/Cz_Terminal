import { useState, useEffect } from 'react'
import './ArbitragePanel.css'

export default function ArbitragePanel() {
    const [opportunities, setOpportunities] = useState([])
    const scanning = true

    useEffect(() => {
        // Simulate arbitrage opportunity detection
        const interval = setInterval(() => {
            // Generate realistic arbitrage opportunities
            const newOpportunities = []

            if (Math.random() > 0.7) {
                // Occasionally find opportunities
                const exchanges = ['Binance', 'OKX', 'Kraken', 'Coinbase']
                const buyEx = exchanges[Math.floor(Math.random() * exchanges.length)]
                let sellEx = exchanges[Math.floor(Math.random() * exchanges.length)]
                while (sellEx === buyEx) {
                    sellEx = exchanges[Math.floor(Math.random() * exchanges.length)]
                }

                const spread = (Math.random() * 0.5 + 0.1).toFixed(3) // 0.1-0.6%
                const profit = (parseFloat(spread) - 0.1).toFixed(3) // After fees
                const volume = (Math.random() * 50 + 10).toFixed(2)

                newOpportunities.push({
                    id: Date.now(),
                    buyExchange: buyEx,
                    sellExchange: sellEx,
                    spread: spread,
                    profitAfterFees: profit,
                    volumeAvailable: volume,
                    executionTime: '<2s',
                    confidence: Math.floor(Math.random() * 30 + 70) // 70-100%
                })
            }

            setOpportunities(prev => [...newOpportunities, ...prev].slice(0, 5))
        }, 5000) // Check every 5 seconds

        return () => clearInterval(interval)
    }, [])

    return (
        <div className="card arbitrage-panel">
            <div className="card-header">
                <span>ARBITRAGE OPPORTUNITIES</span>
                <div className="scanning-indicator">
                    {scanning && <div className="scanning-dot"></div>}
                    <span>{scanning ? 'SCANNING' : 'PAUSED'}</span>
                </div>
            </div>

            <div className="arb-container">
                {opportunities.length === 0 ? (
                    <div className="arb-empty">
                        <div className="scanning-animation">🔍</div>
                        <div>Scanning for opportunities...</div>
                        <div className="arb-hint">Looking for spreads &gt;0.1%</div>
                    </div>
                ) : (
                    opportunities.map((opp) => (
                        <div key={opp.id} className={`arb-opportunity ${parseFloat(opp.profitAfterFees) > 0 ? 'profitable' : ''}`}>
                            <div className="arb-row">
                                <div className="arb-exchanges">
                                    <span className="buy-exchange">{opp.buyExchange}</span>
                                    <span className="arb-arrow">→</span>
                                    <span className="sell-exchange">{opp.sellExchange}</span>
                                </div>
                                <div className="arb-profit">
                                    <span className="profit-label">Profit:</span>
                                    <span className={`profit-value ${parseFloat(opp.profitAfterFees) > 0 ? 'text-green' : 'text-red'}`}>
                                        +{opp.profitAfterFees}%
                                    </span>
                                </div>
                            </div>
                            <div className="arb-details">
                                <div className="arb-detail">
                                    <span className="detail-label">Spread:</span>
                                    <span className="detail-value">{opp.spread}%</span>
                                </div>
                                <div className="arb-detail">
                                    <span className="detail-label">Volume:</span>
                                    <span className="detail-value">{opp.volumeAvailable} BTC</span>
                                </div>
                                <div className="arb-detail">
                                    <span className="detail-label">Speed:</span>
                                    <span className="detail-value">{opp.executionTime}</span>
                                </div>
                                <div className="arb-detail">
                                    <span className="detail-label">Confidence:</span>
                                    <span className="detail-value">{opp.confidence}%</span>
                                </div>
                            </div>
                            {parseFloat(opp.profitAfterFees) > 0.2 && (
                                <div className="arb-alert">
                                    ⚡ High profit opportunity!
                                </div>
                            )}
                        </div>
                    ))
                )}
            </div>
        </div>
    )
}
