import './TradeFeed.css'

export default function TradeFeed({ trades }) {
    return (
        <div className="card">
            <div className="card-header">
                <span>LIVE TRADE FEED</span>
                <span className="status-dot"></span>
            </div>
            <div className="trade-feed">
                {trades.length === 0 ? (
                    <div className="loading">
                        <div className="spinner"></div>
                        Waiting for trades...
                    </div>
                ) : (
                    trades.slice(0, 20).map((trade, i) => (
                        <div
                            key={i}
                            className={`trade-row ${trade.value > 50000 ? 'trade-large' : ''} ${trade.isBuy ? 'trade-buy' : 'trade-sell'}`}
                        >
                            <span className="trade-time">{trade.time}</span>
                            <span className="trade-price">${trade.price.toFixed(2)}</span>
                            <span className="trade-qty">{trade.quantity.toFixed(4)}</span>
                            <span className="trade-side">{trade.isBuy ? 'BUY' : 'SELL'}</span>
                            <span className="trade-value">${trade.value.toFixed(0)}</span>
                        </div>
                    ))
                )}
            </div>
        </div>
    )
}
