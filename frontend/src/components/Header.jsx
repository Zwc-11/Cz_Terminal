import './Header.css'

export default function Header({ price, priceChange, connected }) {
    const priceClass = priceChange > 0 ? 'price-up' : priceChange < 0 ? 'price-down' : ''

    return (
        <div className="header">
            <div>
                <div className="header-title">⚡ QUANTUM HFT TERMINAL</div>
                <div className="header-subtitle">
                    BTC/USDT • Account Workspace • Real-Time
                </div>
            </div>
            <div>
                <div className="price-label">CURRENT PRICE</div>
                <div className={`header-price ${priceClass}`}>
                    ${price.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </div>
                <div className="price-change">
                    {priceChange >= 0 ? '+' : ''}{priceChange.toFixed(2)}%
                </div>
            </div>
            <div className={`connection-status ${connected ? 'connected' : 'disconnected'}`}>
                <div className="status-dot"></div>
                <span>{connected ? 'LIVE' : 'CONNECTING...'}</span>
            </div>
        </div>
    )
}
