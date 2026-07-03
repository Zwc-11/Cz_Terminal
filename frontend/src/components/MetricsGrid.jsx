import './MetricsGrid.css'

export default function MetricsGrid({ metrics }) {
    const { ofi, vwap, spread, volume, mlConfidence, mlDirection } = metrics

    return (
        <div className="metrics-grid">
            {/* OFI */}
            <div className="metric-card">
                <div className="metric-label">ORDER FLOW IMBALANCE</div>
                <div className={`metric-value ${parseFloat(ofi) > 0 ? 'text-green' : 'text-red'}`}>
                    {ofi || '--'}
                </div>
                <div className="metric-subtitle">Order Pressure</div>
            </div>

            {/* VWAP */}
            <div className="metric-card">
                <div className="metric-label">VWAP DEVIATION</div>
                <div className="metric-value text-blue">
                    {vwap ? vwap + '%' : '--'}
                </div>
                <div className="metric-subtitle">Volume Weighted</div>
            </div>

            {/* Spread */}
            <div className="metric-card">
                <div className="metric-label">SPREAD (BPS)</div>
                <div className="metric-value text-gold">
                    {spread || '--'}
                </div>
                <div className="metric-subtitle">Bid-Ask Spread</div>
            </div>

            {/* Volume */}
            <div className="metric-card">
                <div className="metric-label">VOLUME INTENSITY</div>
                <div className="metric-value text-purple">
                    {volume ? volume + 'x' : '--'}
                </div>
                <div className="metric-subtitle">Volume Spike</div>
            </div>

            {/* ML Signal */}
            <div className="ml-signal-card">
                <div className="metric-label">ML PREDICTION SIGNAL</div>
                <div className="signal-direction">
                    {mlDirection > 0 ? '📈' : mlDirection < 0 ? '📉' : '⚡'}
                </div>
                <div className={`signal-label ${mlDirection > 0 ? 'signal-buy' : 'signal-sell'}`}>
                    {mlDirection > 0 ? 'STRONG BUY' : mlDirection < 0 ? 'STRONG SELL' : 'NEUTRAL'}
                </div>
                <div className="confidence-text">
                    Confidence: <span>{mlConfidence || '--'}%</span>
                </div>
                <div className="confidence-bar">
                    <div className="confidence-fill" style={{ width: (mlConfidence || 0) + '%' }}></div>
                </div>
            </div>
        </div>
    )
}
