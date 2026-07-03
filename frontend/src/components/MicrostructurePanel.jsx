import './MicrostructurePanel.css'

export default function MicrostructurePanel({ metrics }) {
    const { bookPressure, effectiveSpread, quoteIntensity, depthImbalance, tradeIntensity } = metrics

    const microMetrics = [
        { label: 'Book Pressure', value: bookPressure || '--', color: parseFloat(bookPressure) > 0 ? 'green' : 'red' },
        { label: 'Effective Spread', value: effectiveSpread ? effectiveSpread + ' bps' : '--', color: 'blue' },
        { label: 'Quote Intensity', value: quoteIntensity ? quoteIntensity + '/s' : '--', color: 'purple' },
        { label: 'Depth Imbalance', value: depthImbalance || '--', color: 'gold' },
        { label: 'Trade Intensity', value: tradeIntensity ? tradeIntensity + '/s' : '--', color: 'blue' }
    ]

    return (
        <div className="card">
            <div className="card-header">
                <span>MARKET MICROSTRUCTURE</span>
            </div>
            <div className="microstructure-content">
                {microMetrics.map((metric, i) => (
                    <div key={i} className="micro-row">
                        <span className="micro-label">{metric.label}:</span>
                        <span className={`micro-value text-${metric.color}`}>{metric.value}</span>
                    </div>
                ))}
            </div>
        </div>
    )
}
